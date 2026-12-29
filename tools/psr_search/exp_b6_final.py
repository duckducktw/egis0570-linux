"""Final side-by-side verification of PSR gating variants (K7, ref65_cap115, ref70_cap115)
across live3, collect1, live3_adapt (at fixed 0.49/0.60), and synthetic unit tests."""
import os
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import sys, json
import numpy as np
import cv2
cv2.setNumThreads(1)

sys.path.insert(0, os.path.dirname(__file__))
import bench_b as B
import exp_b3 as E3
import exp_bcd as BCD

def main():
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

    probe_cache = []
    for kind, lab, ts, fr in probes:
        P = [B.prep_probe(B.pre_cur(*fr[k]), geom) for k in B.VF]
        by_f = {f: [BCD.score_p1_and_psr(p, G[f], geom) for p in P] for f in (6, 7, 8)}
        probe_cache.append((kind, lab, ts, by_f))

    c1_g = [B.pre_cur(*frs[-1]) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    c1_b = [B.pre_cur(*frs[-1]) for _, frs in c1['B_other']]
    Gc1 = B.pack_gallery(c1_g, geom)
    c1_g_ps = [BCD.score_p1_and_psr(B.prep_probe(im, geom), Gc1, geom) for im in c1_g]
    c1_b_ps = [BCD.score_p1_and_psr(B.prep_probe(im, geom), Gc1, geom) for im in c1_b]

    # Check impostor PSR distribution
    imp_psrs = []
    for kind, lab, ts, by_f in probe_cache:
        if kind == 'imp' or ts in B.SLIPS:
            best_p1, best_psr = -1.0, 0.0
            for f in (6, 7, 8):
                for p1, psr in by_f[f]:
                    i = int(np.argmax(p1))
                    if p1[i] > best_p1:
                        best_p1, best_psr = float(p1[i]), float(psr[i])
            imp_psrs.append((best_p1, best_psr, lab))
    print("Top 8 impostor (p1, psr) at best p1:")
    for p1, psr, lab in sorted(imp_psrs, key=lambda x: -x[0])[:8]:
        print(f"  {str(lab):8s} p1={p1:.4f} psr={psr:.2f}")

    cands = [
        ('cur',              lambda p1, psr: p1),
        ('psr_clip_K7',      lambda p1, psr: np.where(p1 > 0, p1 * np.minimum(1.0, psr / 7.0), p1)),
        ('psr_ref70_cap115', lambda p1, psr: np.where(p1 > 0, np.minimum(1.0, p1 * np.minimum(1.15, psr / 7.0)), p1)),
        ('psr_ref68_cap115', lambda p1, psr: np.where(p1 > 0, np.minimum(1.0, p1 * np.minimum(1.15, psr / 6.8)), p1)),
        ('psr_ref65_cap115', lambda p1, psr: np.where(p1 > 0, np.minimum(1.0, p1 * np.minimum(1.15, psr / 6.5)), p1)),
    ]

    for name, fn in cands:
        res = [(k, l, t, max(float(fn(p1, psr).max()) for f in (6,7,8) for p1, psr in by_f[f]))
               for k, l, t, by_f in probe_cache]
        cg = []
        for i, (p1, psr) in enumerate(c1_g_ps):
            sc = fn(p1, psr).copy(); sc[i] = -1e9; cg.append(float(sc.max()))
        ci = [float(fn(p1, psr).max()) for p1, psr in c1_b_ps]
        E3.detailed_audit(name, res, np.array(cg), np.array(ci))
        imp42 = np.array([s for k, _, t, s in res if k == 'imp' or t in B.SLIPS])
        acc37 = np.array([s for k, w, t, s in res if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
        acc39 = np.array([s for k, w, _, s in res if k == 'gen' and w is not None and w >= 0])
        cg_a = np.array(cg)
        print(f"    @0.49: L3 imp42_FA={(imp42>=0.49).sum()}/42 acc37={(acc37>=0.49).sum()}/37({(acc37>=0.49).mean():.1%}) acc39={(acc39>=0.49).sum()}/39({(acc39>=0.49).mean():.1%}) | C1 @0.49={(cg_a>=0.49).sum()}/20({(cg_a>=0.49).mean():.0%})")

    # Check live3_adapt at fixed thr=0.49, tl=0.60 for psr_ref70_cap115 and psr_ref65_cap115!
    print("\n=== live3_adapt (fixed thr=0.49, tl=0.60, anchor=0.55, learn=0.60) ===")
    L = json.load(open(f"{B.L3}/labels.json"))
    pmap = {ts: fr for kind, lab, ts, fr in probes}
    gen_stream, imp_set = [], []
    for p in sorted(L['probes'], key=lambda x: x['ts']):
        if p['winner'] == 1: continue
        ts = p['ts']
        if ts not in pmap: continue
        Pimgs = [B.pre_cur(*pmap[ts][k]) for k in B.VF]
        (imp_set if ts in B.SLIPS else gen_stream).append((ts, p['winner'], Pimgs) if ts not in B.SLIPS else (ts, Pimgs))
    for lab, tss in L['impostor'].items():
        for ts in tss:
            if ts in pmap: imp_set.append((ts, [B.pre_cur(*pmap[ts][k]) for k in B.VF]))
    G68 = {f: B.pack_gallery(g_imgs[f], geom) for f in (6, 8)}
    gen_P = [(ts, w, imgs, [B.prep_probe(im, geom) for im in imgs]) for ts, w, imgs in gen_stream]
    imp_P = [(ts, [B.prep_probe(im, geom) for im in imgs]) for ts, imgs in imp_set]

    for name, fn in cands:
        for rname, two_press, cap in [('driver_0012', False, 20), ('2press+cap10', True, 10)]:
            Lrn_imgs = {6: [], 8: []}; Lrn_pack = {6: None, 8: None}; Pend = {6: [], 8: []}
            acc_all, acc_gen = 0, 0
            for ts, w, imgs, P in gen_P:
                so = {}; sl = {}
                for f in (6, 8):
                    b1, bf = -1.0, 0
                    for fi, p in enumerate(P):
                        m = float(fn(*BCD.score_p1_and_psr(p, G68[f], geom)).max())
                        if m > b1: b1, bf = m, fi
                    so[f] = (b1, bf)
                    sl[f] = max((float(fn(*BCD.score_p1_and_psr(p, Lrn_pack[f], geom)).max()) for p in P), default=-1.0) if Lrn_pack[f] else -1.0
                ok = any(so[f][0] >= 0.49 or sl[f] >= 0.60 for f in (6, 8))
                acc_all += int(ok)
                if w >= 0: acc_gen += int(ok)
                wf = max((6, 8), key=lambda f: max(so[f][0], sl[f] - 0.11))
                s_o, fi_o = so[wf]; b = max(s_o, sl[wf])
                if s_o >= 0.55 and b >= 0.60 and b < 0.85:
                    ci_img = imgs[fi_o]
                    if not two_press:
                        Lrn_imgs[wf].append(ci_img); Lrn_imgs[wf] = Lrn_imgs[wf][-cap:]
                        Lrn_pack[wf] = B.pack_gallery(Lrn_imgs[wf], geom)
                    else:
                        prom = False
                        for pi, (_, pp) in enumerate(Pend[wf]):
                            sp = float(fn(*BCD.score_p1_and_psr(P[fi_o], pp, geom)).max())
                            if sp >= 0.58 and sp < 0.85:
                                Lrn_imgs[wf].append(ci_img); Lrn_imgs[wf] = Lrn_imgs[wf][-cap:]
                                Lrn_pack[wf] = B.pack_gallery(Lrn_imgs[wf], geom)
                                Pend[wf].pop(pi); prom = True; break
                        if not prom:
                            Pend[wf].append((ci_img, B.pack_gallery([ci_img], geom)))
                            Pend[wf] = Pend[wf][-10:]
            io = np.array([max(float(fn(*BCD.score_p1_and_psr(p, G68[f], geom)).max()) for f in (6,8) for p in P) for _, P in imp_P])
            il = np.array([max((float(fn(*BCD.score_p1_and_psr(p, Lrn_pack[f], geom)).max()) for f in (6,8) if Lrn_pack[f] for p in P), default=-1.0) for _, P in imp_P])
            fa = int(((io >= 0.49) | (il >= 0.60)).sum())
            print(f"  {name:16s} {rname:12s} | gen={acc_gen}/27({acc_gen/27:.1%}) all={acc_all}/57 | lrn={ {f:len(Lrn_imgs[f]) for f in (6,8)} } | imp41 orig={io.max():.3f} lrn={il.max():.3f} FA={fa}/41")

if __name__ == '__main__':
    main()
