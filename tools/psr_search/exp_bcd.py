"""Combined deep evaluation for:
1. Section B final calibration check (psr_clip_K7 vs non-shrinking psr-boost at 0.49).
2. Section D false-accept & false-reject root cause analysis (live3 matchlog, coverage, bg, rotation, multi-finger margin).
3. Section C poisoning-resistant adaptive learning rules (live3 time-order + collect1) and enrollment LOO self-calibration.
Single-threaded, lightweight RAM.
"""
import os
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import sys, time, json
import numpy as np
import cv2
cv2.setNumThreads(1)

sys.path.insert(0, os.path.dirname(__file__))
import bench_b as B
import exp_b3 as E3

def score_p1_and_psr(p_prepped, gal_packed, geom):
    """Returns (p1, psr) per gallery sample in exact float64."""
    fa, p_rots = p_prepped
    H, W = geom['H'], geom['W']
    all_v = []
    for ri, r in enumerate(geom['rots']):
        FG, Sb, Vb = gal_packed[ri]
        sa, va = p_rots[ri]
        sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W))[:, r['ys'], r['xs']]
        cov = sab - sa[None, :] * Sb * r['inv_cnt'][None, :]
        v = cov / np.sqrt(va[None, :] * Vb + 1e-9)
        all_v.append(v)
    V = np.concatenate(all_v, axis=1)
    p1 = V.max(axis=1)
    mu = V.mean(axis=1)
    sd = V.std(axis=1) + 1e-9
    psr = np.maximum((p1 - mu) / sd, 0.0)
    return p1, psr

def gate_k7(p1, psr):
    return np.where(p1 > 0.0, p1 * np.minimum(1.0, psr / 7.0), p1)

def gate_k7_boost(p1, psr, ref=6.2, cap=1.18):
    # Test whether scaling around ref=6.2 can keep threshold=0.49 while lifting TAR
    return np.where(p1 > 0.0, np.minimum(1.0, p1 * np.minimum(cap, psr / ref)), p1)

def main():
    t0 = time.time()
    gal_raw, st7, probes = B.load_live3_raw()
    c1 = B.load_collect1_raw()
    g_imgs = {
        6: [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[6]],
        7: st7,
        8: [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[8]],
    }
    h, w = g_imgs[6][0].shape
    geom = B.build_geom(h, w, angles=(-15, -10, -5, 0, 5, 10, 15))
    G = {f: B.pack_gallery(g_imgs[f], geom) for f in (6, 7, 8)}

    # Precompute per-probe per-finger per-frame (p1, psr) arrays ONCE!
    # cache[ts] = (kind, lab, {fid: [(p1_vec, psr_vec) for 5 frames]})
    probe_cache = []
    for kind, lab, ts, fr in probes:
        P = [B.prep_probe(B.pre_cur(*fr[k]), geom) for k in B.VF]
        by_f = {}
        for f in (6, 7, 8):
            by_f[f] = [score_p1_and_psr(p, G[f], geom) for p in P]
        # Raw signal & background stats
        bgs = [float(fr[k][1][20:37, :].mean()) for k in B.VF]
        fgs = [float(np.maximum(fr[k][0][20:37, :] - fr[k][1][20:37, :], 0).mean()) for k in B.VF]
        covs = [float(((fr[k][0] - fr[k][1])[3:-3, 3:-3] > 20).mean()) for k in B.VF]
        probe_cache.append((kind, lab, ts, by_f, dict(bg=max(bgs), fg=max(fgs), cov=max(covs))))
    print(f"Precomputed live3 (p1, psr) cache in {time.time()-t0:.1f}s")

    # Collect1 precompute
    c1_g = [B.pre_cur(*frs[-1]) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    c1_b = [B.pre_cur(*frs[-1]) for _, frs in c1['B_other']]
    Gc1 = B.pack_gallery(c1_g, geom)
    c1_g_ps = [score_p1_and_psr(B.prep_probe(im, geom), Gc1, geom) for im in c1_g]
    c1_b_ps = [score_p1_and_psr(B.prep_probe(im, geom), Gc1, geom) for im in c1_b]

    # ========== 1. SECTION B: Calibration Check (K=7 vs 0.49-compatible) ==========
    print("\n================ 1. SECTION B: CALIBRATION CHECK ================")
    for name, fn in [
        ('cur (raw p1)',         lambda p1, psr: p1),
        ('psr_clip_K7',          gate_k7),
        ('psr_ref60_cap115',     lambda p1, psr: gate_k7_boost(p1, psr, 6.0, 1.15)),
        ('psr_ref65_cap115',     lambda p1, psr: gate_k7_boost(p1, psr, 6.5, 1.15)),
        ('psr_ref65_cap120',     lambda p1, psr: gate_k7_boost(p1, psr, 6.5, 1.20)),
    ]:
        res = []
        for kind, lab, ts, by_f, _ in probe_cache:
            best = max(float(fn(p1, psr).max()) for f in (6, 7, 8) for p1, psr in by_f[f])
            res.append((kind, lab, ts, best))
        cg = []
        for i, (p1, psr) in enumerate(c1_g_ps):
            sc = fn(p1, psr).copy(); sc[i] = -1e9; cg.append(float(sc.max()))
        ci = [float(fn(p1, psr).max()) for p1, psr in c1_b_ps]
        E3.detailed_audit(name, res, np.array(cg), np.array(ci))
        imp42 = np.array([s for k, _, t, s in res if k == 'imp' or t in B.SLIPS])
        acc37 = np.array([s for k, w, t, s in res if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
        print(f"    @fixed 0.49: imp42_FA={(imp42>=0.49).sum()}/42 | acc37={(acc37>=0.49).sum()}/37 ({(acc37>=0.49).mean():.1%})")

    # ========== 2. SECTION D: FALSE ACCEPT & FALSE REJECT ANALYSIS ==========
    print("\n================ 2. SECTION D: FALSE ACCEPT & FALSE REJECT ANALYSIS ================")
    # 2a. Multi-finger open-set margin (best finger - second best finger) when 3 fingers enrolled!
    print("\n--- D1: Multi-finger IDENTIFY margin (best_f - 2nd_best_f) ---")
    for base_name, fn in [('cur', lambda p1, psr: p1), ('psr_clip_K7', gate_k7)]:
        rows_d = []
        for kind, lab, ts, by_f, st in probe_cache:
            fsc = sorted([max(float(fn(p1, psr).max()) for p1, psr in by_f[f]) for f in (6, 7, 8)], reverse=True)
            rows_d.append((kind, lab, ts, fsc[0], fsc[0] - fsc[1], fsc[1]))
        imp42 = [(s1, gap) for k, _, t, s1, gap, _ in rows_d if k == 'imp' or t in B.SLIPS]
        acc37 = [(s1, gap) for k, w, t, s1, gap, _ in rows_d if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS]
        i_s1 = np.array([x[0] for x in imp42]); i_g = np.array([x[1] for x in imp42])
        a_s1 = np.array([x[0] for x in acc37]); a_g = np.array([x[1] for x in acc37])
        for alpha in (0.0, 0.25, 0.5, 1.0):
            # Combined score: s1 + alpha * (s1 - s2)
            ic = i_s1 + alpha * i_g
            ac = a_s1 + alpha * a_g
            tm = ic.max() + 0.02
            print(f"  {base_name:12s} s1 + {alpha:.2f}*margin | imp_max={ic.max():.3f} @+0.02({tm:.3f}): acc37={(ac>=tm).sum()}/37 ({(ac>=tm).mean():.1%}) [>max:{(ac>ic.max()).mean():.1%}]")
        # Pure margin gate: accept if s1 >= t1 AND (s1 - s2) >= g_min
        print(f"  {base_name:12s} margin stats: imp42 gap med={np.median(i_g):.3f} max={i_g.max():.3f} | acc37 gap med={np.median(a_g):.3f} min={a_g.min():.3f}")
        for g_min in (0.05, 0.08, 0.10, 0.12):
            # What is the lowest t1 that gives 0 FA when margin >= g_min?
            imp_pass_g = i_s1[i_g >= g_min]
            t1 = (float(imp_pass_g.max()) + 0.02) if len(imp_pass_g) else 0.02
            ok = ((a_s1 >= t1) & (a_g >= g_min)).sum()
            print(f"    gate gap>={g_min:.2f} -> imp_max_passing={imp_pass_g.max() if len(imp_pass_g) else 0:.3f} t1={t1:.3f} -> acc37={ok}/37 ({ok/37:.1%})")

    # 2b. Inspect matchlog.txt and categorize ALL 30 rejected probes + 8 failed acc37 probes!
    print("\n--- D2: Systematic False-Reject Categorization (live3) ---")
    # Parse matchlog for timestamps and scores
    mlines = open(f"{B.L3}/matchlog.txt").readlines()
    print(f"  matchlog.txt has {len(mlines)} lines")
    # Background mean distribution of acc37 vs rej30
    acc_rows = [(ts, lab, max(float(p1.max()) for f in (6,7,8) for p1, _ in by_f[f]),
                 max(float(gate_k7(p1, psr).max()) for f in (6,7,8) for p1, psr in by_f[f]), st)
                for k, lab, ts, by_f, st in probe_cache if k == 'gen' and lab is not None and lab >= 0 and ts not in B.SLIPS]
    rej_rows = [(ts, lab, max(float(p1.max()) for f in (6,7,8) for p1, _ in by_f[f]),
                 max(float(gate_k7(p1, psr).max()) for f in (6,7,8) for p1, psr in by_f[f]), st)
                for k, lab, ts, by_f, st in probe_cache if k == 'gen' and lab == -1]
    print(f"  acc37 bg_mean: min={min(r[4]['bg'] for r in acc_rows):.1f} med={np.median([r[4]['bg'] for r in acc_rows]):.1f} max={max(r[4]['bg'] for r in acc_rows):.1f}")
    print(f"  rej30 bg_mean: min={min(r[4]['bg'] for r in rej_rows):.1f} med={np.median([r[4]['bg'] for r in rej_rows]):.1f} max={max(r[4]['bg'] for r in rej_rows):.1f}")
    # Categorize rej30:
    cat_bad_bg = [r for r in rej_rows if r[4]['bg'] > 120]
    cat_low_cov = [r for r in rej_rows if r[4]['bg'] <= 120 and (r[4]['cov'] < 0.60 or r[4]['fg'] < 35)]
    cat_high_ncc = [r for r in rej_rows if r[4]['bg'] <= 120 and r[4]['cov'] >= 0.60 and r[2] >= 0.49]
    cat_other_rej = [r for r in rej_rows if r[4]['bg'] <= 120 and r[4]['cov'] >= 0.60 and r[4]['fg'] >= 35 and r[2] < 0.49]
    print(f"  rej30 (n=30) breakdown:")
    print(f"    (a) bad background reference (bg_mean > 120, finger down at open): {len(cat_bad_bg)}/30")
    print(f"    (b) light/partial touch (cov < 60% or fg_mean < 35):               {len(cat_low_cov)}/30")
    print(f"    (c) actually high NCC >= 0.49 offline (rejected live?):            {len(cat_high_ncc)}/30 -> {[(r[0], round(r[2],3)) for r in cat_high_ncc]}")
    print(f"    (d) full contact but low NCC < 0.49 (rotation/shift/unenrolled?):  {len(cat_other_rej)}/30")
    # Print ALL 30 rej rows concisely so we know every single one!
    for r in sorted(rej_rows, key=lambda x: x[0]):
        print(f"    REJ {r[0]} cur={r[2]:.3f} k7={r[3]:.3f} bg={r[4]['bg']:5.1f} fg={r[4]['fg']:5.1f} cov={r[4]['cov']:.0%}")

    # Check the 8 acc37 presses that failed cur@0.49: why did they fail?
    print("  acc37 failed @0.49 (n=8) breakdown:")
    # Also check score at +-25 deg rotation for those 8!
    geom25 = B.build_geom(h, w, angles=tuple(range(-30, 31, 5)))
    G25 = {f: B.pack_gallery(g_imgs[f], geom25) for f in (6, 7, 8)}
    for r in sorted([x for x in acc_rows if x[2] < 0.49], key=lambda x: x[2]):
        ts = r[0]
        fr = [x[3] for x in probes if x[2] == ts][0]
        P25 = [B.prep_probe(B.pre_cur(*fr[k]), geom25) for k in B.VF]
        best25, best_ang = -1.0, 0
        for p in P25:
            fa, prots = p
            for f in (6, 7, 8):
                for ri, rot in enumerate(geom25['rots']):
                    FG, Sb, Vb = G25[f][ri]; sa, va = prots[ri]
                    sab = np.fft.irfft2(fa[None, :, :] * FG, (geom25['H'], geom25['W']))[:, rot['ys'], rot['xs']]
                    v = (sab - sa[None, :] * Sb * rot['inv_cnt'][None, :]) / np.sqrt(va[None, :] * Vb + 1e-9)
                    m = float(v.max())
                    if m > best25: best25, best_ang = m, rot['angle']
        print(f"    ACC-MISS f{r[1]} {ts} cur={r[2]:.3f} k7={r[3]:.3f} best@+-30={best25:.3f}(ang={best_ang:+d}deg) bg={r[4]['bg']:5.1f} fg={r[4]['fg']:5.1f} cov={r[4]['cov']:.0%}")

    # ========== 3. SECTION C: ADAPTIVE LEARNING & SELF-CALIBRATION ==========
    print("\n================ 3. SECTION C: ADAPTIVE LEARNING & SELF-CALIBRATION ================")
    # Build live3_adapt dataset (fingers 6 & 8, chronological owner presses excluding winner==1, imp=41)
    gen_stream = []
    imp_set = []
    L = json.load(open(f"{B.L3}/labels.json"))
    pmap = {ts: fr for kind, lab, ts, fr in probes}
    for p in sorted(L['probes'], key=lambda x: x['ts']):
        if p['winner'] == 1:
            continue
        ts = p['ts']
        if ts not in pmap:
            continue
        Pimgs = [B.pre_cur(*pmap[ts][k]) for k in B.VF]
        if ts in B.SLIPS:
            imp_set.append((ts, Pimgs))
        else:
            gen_stream.append((ts, p['winner'], Pimgs))
    for lab, tss in L['impostor'].items():
        for ts in tss:
            if ts in pmap:
                imp_set.append((ts, [B.pre_cur(*pmap[ts][k]) for k in B.VF]))
    print(f"  live3_adapt stream: gen={len(gen_stream)} (acc={sum(1 for _,w,_ in gen_stream if w>=0)}, rej={sum(1 for _,w,_ in gen_stream if w==-1)}), imp={len(imp_set)}")

    # Precompute probe_prepped & gallery_packed for all probes and galleries (6, 8)
    G68 = {f: B.pack_gallery(g_imgs[f], geom) for f in (6, 8)}
    # Also precompute gallery_spec for each candidate frame in gen_stream? Only learned ones need packing!
    # Cache probe prepped for gen_stream and imp_set
    gen_P = [(ts, w, imgs, [B.prep_probe(im, geom) for im in imgs]) for ts, w, imgs in gen_stream]
    imp_P = [(ts, [B.prep_probe(im, geom) for im in imgs]) for ts, imgs in imp_set]

    def eval_adapt_rule(name, score_fn, thr, tl, rule='driver0012',
                        anchor=0.55, learn=0.60, dup=0.85, cap=20,
                        anchor2=0.0, two_press=False, pending_thr=0.60, max_drift=0.0):
        """Simulate online adaptive learning on live3 time-ordered stream."""
        Lrn_imgs = {6: [], 8: []}
        Lrn_pack = {6: None, 8: None}
        Pending = {6: [], 8: []}  # list of (img, packed_1)
        acc_all, acc_known = 0, 0
        n_known = sum(1 for _, w, _, _ in gen_P if w >= 0)
        for ts, w, imgs, P in gen_P:
            so_best = {}   # f -> (best_sc, best_frame_idx, 2nd_best_orig_sample_sc)
            sl_best = {}   # f -> (best_sc, best_frame_idx)
            for f in (6, 8):
                b1, bf, b2_at_bf = -1.0, 0, -1.0
                for fi, p in enumerate(P):
                    p1, psr = score_p1_and_psr(p, G68[f], geom)
                    sc = np.sort(score_fn(p1, psr))[::-1]
                    if sc[0] > b1:
                        b1, bf, b2_at_bf = float(sc[0]), fi, float(sc[1])
                so_best[f] = (b1, bf, b2_at_bf)
                if Lrn_pack[f] is not None:
                    bl, blf = -1.0, 0
                    for fi, p in enumerate(P):
                        p1, psr = score_p1_and_psr(p, Lrn_pack[f], geom)
                        sc = score_fn(p1, psr)
                        m = float(sc.max())
                        if m > bl: bl, blf = m, fi
                    sl_best[f] = (bl, blf)
                else:
                    sl_best[f] = (-1.0, 0)
            ok = any(so_best[f][0] >= thr or sl_best[f][0] >= tl for f in (6, 8))
            acc_all += int(ok)
            if w >= 0: acc_known += int(ok)
            # Pick winner finger (highest effective score)
            eff = {f: max(so_best[f][0], sl_best[f][0] - (tl - thr)) for f in (6, 8)}
            wf = max((6, 8), key=lambda f: eff[f])
            s_o, fi_o, s_o2 = so_best[wf]
            s_l, _ = sl_best[wf]
            b_raw = max(s_o, s_l)
            cand_ok = (s_o >= anchor and b_raw >= learn and b_raw < dup and s_o2 >= anchor2)
            if cand_ok:
                cand_img = imgs[fi_o]
                if not two_press:
                    Lrn_imgs[wf].append(cand_img)
                    Lrn_imgs[wf] = Lrn_imgs[wf][-cap:]
                    Lrn_pack[wf] = B.pack_gallery(Lrn_imgs[wf], geom)
                else:
                    # Check if this press corroborates a previous pending capture!
                    promoted = False
                    for pi, (p_img, p_pack) in enumerate(Pending[wf]):
                        p1, psr = score_p1_and_psr(P[fi_o], p_pack, geom)
                        s_pend = float(score_fn(p1, psr).max())
                        if s_pend >= pending_thr and s_pend < dup:
                            # Corroborated by 2nd independent press! Promote the current capture
                            Lrn_imgs[wf].append(cand_img)
                            Lrn_imgs[wf] = Lrn_imgs[wf][-cap:]
                            Lrn_pack[wf] = B.pack_gallery(Lrn_imgs[wf], geom)
                            Pending[wf].pop(pi)
                            promoted = True
                            break
                    if not promoted:
                        Pending[wf].append((cand_img, B.pack_gallery([cand_img], geom)))
                        Pending[wf] = Pending[wf][-10:]
        # Evaluate impostors against ORIGINAL and GROWN LEARNED galleries
        imp_o, imp_l = [], []
        for ts, P in imp_P:
            bo = max(float(score_fn(*score_p1_and_psr(p, G68[f], geom)).max()) for f in (6, 8) for p in P)
            bl = max((float(score_fn(*score_p1_and_psr(p, Lrn_pack[f], geom)).max())
                      for f in (6, 8) if Lrn_pack[f] is not None for p in P), default=-1.0)
            imp_o.append(bo); imp_l.append(bl)
        imp_o, imp_l = np.array(imp_o), np.array(imp_l)
        fa_o = int((imp_o >= thr).sum())
        fa_l = int((imp_l >= tl).sum())
        fa_any = int(((imp_o >= thr) | (imp_l >= tl)).sum())
        # Also check poisoning stress test: inject 1 synthetic near-threshold impostor? No, report real data + drift!
        print(f"  {name:26s} | acc_all={acc_all}/{len(gen_P)}({acc_all/len(gen_P):.1%}) acc_gen={acc_known}/{n_known}({acc_known/n_known:.1%}) | learned={ {f:len(Lrn_imgs[f]) for f in (6,8)} } | imp41 orig={imp_o.max():.3f}(FA={fa_o}) lrn={imp_l.max():.3f}(FA={fa_l}) totFA={fa_any}/41 (margin_lrn={tl-imp_l.max():+.3f})")

    print("\n--- C1: Adaptive learning rules on live3 time-order (cur vs psr_clip_K7) ---")
    raw_fn = lambda p1, psr: p1
    eval_adapt_rule('cur: no_adapt (0.49)',      raw_fn,  thr=0.49, tl=2.0,  anchor=2.0, learn=2.0)
    eval_adapt_rule('cur: driver_0012 (tl=0.60)',raw_fn,  thr=0.49, tl=0.60, anchor=0.55, learn=0.60, cap=20)
    eval_adapt_rule('cur: 2-press + cap10',      raw_fn,  thr=0.49, tl=0.60, anchor=0.55, learn=0.60, cap=10, two_press=True, pending_thr=0.58)
    eval_adapt_rule('cur: 2-orig-anchor(0.50)',  raw_fn,  thr=0.49, tl=0.60, anchor=0.60, learn=0.60, cap=10, anchor2=0.50)
    eval_adapt_rule('cur: 2-press+2-orig+cap10', raw_fn,  thr=0.49, tl=0.60, anchor=0.58, learn=0.60, cap=10, anchor2=0.50, two_press=True, pending_thr=0.58)
    eval_adapt_rule('K7:  no_adapt (thr=0.41)',  gate_k7, thr=0.41, tl=2.0,  anchor=2.0, learn=2.0)
    eval_adapt_rule('K7:  driver_0012 (tl=0.52)',gate_k7, thr=0.41, tl=0.52, anchor=0.47, learn=0.52, cap=20)
    eval_adapt_rule('K7:  2-press + cap10',      gate_k7, thr=0.41, tl=0.52, anchor=0.47, learn=0.52, cap=10, two_press=True, pending_thr=0.48)
    eval_adapt_rule('K7:  2-orig-anchor(0.42)',  gate_k7, thr=0.41, tl=0.52, anchor=0.50, learn=0.52, cap=10, anchor2=0.42)
    eval_adapt_rule('K7:  2-press+2-orig+cap10', gate_k7, thr=0.41, tl=0.52, anchor=0.48, learn=0.52, cap=10, anchor2=0.42, two_press=True, pending_thr=0.48)

    # C2: Cross-check adaptive on collect1 (A_same 10 as enrollment, A_move 10 as time-order stream, B_other[2..10] as impostors)
    print("\n--- C2: Adaptive cross-check on collect1 (enroll=A_same[10], stream=A_move[10], imp=B_other[2..10]) ---")
    c1_enr = c1_g[:10]
    c1_mov = c1_g[10:]
    c1_imp9 = c1_b[1:]
    G_enr = B.pack_gallery(c1_enr, geom)
    for name, fn, thr, tl, anc, lrn, cap, a2, tp, pthr in [
        ('cur: no_adapt',           raw_fn,  0.49, 2.00, 2.00, 2.00, 10, 0.0,  False, 0.0),
        ('cur: driver_0012',        raw_fn,  0.49, 0.60, 0.55, 0.60, 20, 0.0,  False, 0.0),
        ('cur: 2-press+2-orig',     raw_fn,  0.49, 0.60, 0.58, 0.60, 10, 0.50, True,  0.58),
        ('K7:  no_adapt (0.41)',    gate_k7, 0.41, 2.00, 2.00, 2.00, 10, 0.0,  False, 0.0),
        ('K7:  driver_0012 (0.52)', gate_k7, 0.41, 0.52, 0.47, 0.52, 20, 0.0,  False, 0.0),
        ('K7:  2-press+2-orig',     gate_k7, 0.41, 0.52, 0.48, 0.52, 10, 0.42, True,  0.48),
    ]:
        Lrn_im = []; Lrn_pk = None; Pend = []
        acc = 0
        for im in c1_mov:
            p = B.prep_probe(im, geom)
            sc_o = np.sort(fn(*score_p1_and_psr(p, G_enr, geom)))[::-1]
            s_o, s_o2 = float(sc_o[0]), float(sc_o[1])
            s_l = float(fn(*score_p1_and_psr(p, Lrn_pk, geom)).max()) if Lrn_pk is not None else -1.0
            if s_o >= thr or s_l >= tl: acc += 1
            b = max(s_o, s_l)
            if s_o >= anc and b >= lrn and b < 0.85 and s_o2 >= a2:
                if not tp:
                    Lrn_im.append(im); Lrn_im = Lrn_im[-cap:]; Lrn_pk = B.pack_gallery(Lrn_im, geom)
                else:
                    prom = False
                    for pi, (_, pp) in enumerate(Pend):
                        sp = float(fn(*score_p1_and_psr(p, pp, geom)).max())
                        if sp >= pthr and sp < 0.85:
                            Lrn_im.append(im); Lrn_im = Lrn_im[-cap:]; Lrn_pk = B.pack_gallery(Lrn_im, geom)
                            Pend.pop(pi); prom = True; break
                    if not prom:
                        Pend.append((im, B.pack_gallery([im], geom)))
        io = max(float(fn(*score_p1_and_psr(B.prep_probe(im, geom), G_enr, geom)).max()) for im in c1_imp9)
        il = max((float(fn(*score_p1_and_psr(B.prep_probe(im, geom), Lrn_pk, geom)).max()) for im in c1_imp9), default=-1.0) if Lrn_pk else -1.0
        print(f"  {name:24s} | A_move acc={acc}/10 learned={len(Lrn_im):2d} | B_other[2..10] orig={io:.3f} lrn={il:.3f}")

    # C3: Enrollment Self-Calibration (20x19 LOO score distribution per enrolled gallery)
    print("\n--- C3: Enrollment 20x19 LOO Self-Calibration Analysis ---")
    for gname, imgs in [('print 6 (enrB)', g_imgs[6]), ('print 7 (stored)', g_imgs[7]),
                        ('print 8 (enrA)', g_imgs[8]), ('collect1 (A_same+A_move)', c1_g)]:
        Gp = B.pack_gallery(imgs, geom)
        for mname, fn in [('cur', raw_fn), ('K7', gate_k7)]:
            loo = []
            for i, im in enumerate(imgs):
                sc = fn(*score_p1_and_psr(B.prep_probe(im, geom), Gp, geom)).copy()
                sc[i] = -1e9
                loo.append(float(sc.max()))
            a = np.array(loo)
            q10, q25, med, q75 = np.percentile(a, [10, 25, 50, 75])
            print(f"  {gname:24s} [{mname:3s}] n={len(a)} min={a.min():.3f} p10={q10:.3f} q25={q25:.3f} med={med:.3f} q75={q75:.3f} max={a.max():.3f}")

if __name__ == '__main__':
    main()
