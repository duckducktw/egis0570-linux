"""Section B Round 3:
1. Exact float64 deep audit of top v3-compatible candidates:
   - Per-finger breakdown (finger 6, 7, 8) and per-impostor-finger max (L-index, L-thumb, R-pinky, R-ring, slips)
   - Scale-invariant metrics: d', ROC-AUC, exact >imp_max TAR, @imp+0.02 TAR, scale-normalized imp_max @78.4% TAR
   - Leave-One-Impostor-Finger-Out (LOIFO) generalization check
   - Held-out collect1 exact float64 confirmation
2. Two remaining orthogonal ideas:
   - Sub-patch / Tile-consistency (2x2 and 3x2 blocks at best alignment)
   - Probe inter-frame temporal stability pixel weighting (10 frames)
Single-threaded, lightweight RAM.
"""
import os
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import sys, time
import numpy as np
import cv2
cv2.setNumThreads(1)

sys.path.insert(0, os.path.dirname(__file__))
import bench_b as B
import exp_b1 as E1

def roc_auc(pos, neg):
    # Exact Mann-Whitney U
    u = 0.0
    for p in pos:
        u += (p > neg).sum() + 0.5 * (p == neg).sum()
    return u / (len(pos) * len(neg))

def score_pair_exact64(p_prepped, gal_packed, geom, mode='cur', **kw):
    """Exact float64 scoring of one probe against packed gallery (n_gal samples)."""
    fa, p_rots = p_prepped
    H, W = geom['H'], geom['W']
    n_gal = gal_packed[0][0].shape[0]
    n_rot = len(geom['rots'])
    all_v = []
    rot_max = np.empty((n_gal, n_rot), np.float64)
    for ri, r in enumerate(geom['rots']):
        FG, Sb, Vb = gal_packed[ri]
        sa, va = p_rots[ri]
        sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W))[:, r['ys'], r['xs']]
        cov = sab - sa[None, :] * Sb * r['inv_cnt'][None, :]
        v = cov / np.sqrt(va[None, :] * Vb + 1e-9)
        all_v.append(v)
        rot_max[:, ri] = v.max(axis=1)
    if mode == 'cur':
        return rot_max.max(axis=1)
    V = np.concatenate(all_v, axis=1)
    p1 = V.max(axis=1)
    if mode == 'psr_add':
        lam = kw.get('lam', 0.03)
        mu = V.mean(axis=1)
        sd = V.std(axis=1) + 1e-9
        return p1 + lam * ((p1 - mu) / sd)
    elif mode == 'psr_mul':
        # Scale-preserving: p1 * clip(psr / ref, ...) or p1 * (1 + lam * (psr - 5))
        lam = kw.get('lam', 0.05)
        mu = V.mean(axis=1)
        sd = V.std(axis=1) + 1e-9
        psr = (p1 - mu) / sd
        return p1 * np.clip(psr / 6.0, 0.5, 1.5)
    elif mode == 'sl':
        lam = kw.get('lam', 0.5)
        best_ri = np.argmax(rot_max, axis=1)
        sl = np.empty(n_gal, np.float64)
        for i in range(n_gal):
            ri = int(best_ri[i])
            r = geom['rots'][ri]
            vi = all_v[ri][i]
            j = int(np.argmax(vi))
            d2 = (r['dys'] - r['dys'][j])**2 + (r['dxs'] - r['dxs'][j])**2
            ann = (d2 >= 4) & (d2 <= 64)
            sl[i] = vi[ann].max() if ann.any() else 0.0
        return p1 - lam * sl
    elif mode == 'sl_norm':
        # Scale-preserving peak sharpness: p1 * (1 - lam * max(0, sl / max(p1, 0.1)))
        # Wait: if sl == 0 -> score == p1 (self-match ~1.0 stays ~1.0!). If sl ~ p1 (washboard!) -> drops heavily!
        lam = kw.get('lam', 0.5)
        best_ri = np.argmax(rot_max, axis=1)
        sl = np.empty(n_gal, np.float64)
        for i in range(n_gal):
            ri = int(best_ri[i])
            r = geom['rots'][ri]
            vi = all_v[ri][i]
            j = int(np.argmax(vi))
            d2 = (r['dys'] - r['dys'][j])**2 + (r['dxs'] - r['dxs'][j])**2
            ann = (d2 >= 4) & (d2 <= 64)
            sl[i] = vi[ann].max() if ann.any() else 0.0
        ratio = np.clip(sl / np.maximum(p1, 0.1), 0.0, 1.0)
        return p1 * (1.0 - lam * ratio)
    elif mode == 'q98_sub':
        q98 = np.percentile(V, 98, axis=1)
        return p1 - kw.get('lam', 1.0) * q98
    raise ValueError(mode)

def tile_consistency_rerank(p_img, g_imgs, gal_packed, geom, n_tiles=(2, 3), lam=0.3):
    """At best NCC alignment per gallery sample, compute NCC on 2x3 tiles of the overlap
    and combine global NCC with the 2nd-worst tile NCC (penalizes localized coincidences)."""
    p_prepped = B.prep_probe(p_img, geom)
    fa, p_rots = p_prepped
    H, W = geom['H'], geom['W']
    h, w = geom['h'], geom['w']
    n_gal = len(g_imgs)
    best_sc = np.full(n_gal, -1.0)
    best_arg = [(0, 0, 0)] * n_gal
    for ri, r in enumerate(geom['rots']):
        FG, Sb, Vb = gal_packed[ri]
        sa, va = p_rots[ri]
        sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W))[:, r['ys'], r['xs']]
        cov = sab - sa[None, :] * Sb * r['inv_cnt'][None, :]
        v = cov / np.sqrt(va[None, :] * Vb + 1e-9)
        idx = np.argmax(v, axis=1)
        mx = v[np.arange(n_gal), idx]
        for i in range(n_gal):
            if mx[i] > best_sc[i]:
                best_sc[i] = mx[i]
                best_arg[i] = (ri, int(r['dys'][idx[i]]), int(r['dxs'][idx[i]]))
    out = np.empty(n_gal, np.float64)
    ny, nx = n_tiles
    for i in range(n_gal):
        s0 = best_sc[i]
        if s0 < 0.25:
            out[i] = s0
            continue
        ri, dy, dx = best_arg[i]
        ang = geom['rots'][ri]['angle']
        M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
        br = cv2.warpAffine(g_imgs[i].astype(np.float32), M, (w, h),
                            flags=cv2.INTER_LINEAR, borderValue=np.nan).astype(np.float64)
        ya, yb = max(0, dy), max(0, -dy)
        xa, xb = max(0, dx), max(0, -dx)
        hh, ww = h - abs(dy), w - abs(dx)
        A = p_img[ya:ya+hh, xa:xa+ww]
        G = br[yb:yb+hh, xb:xb+ww]
        m = ~np.isnan(G)
        tile_scores = []
        for ty in range(ny):
            y0, y1 = (ty * hh) // ny, ((ty + 1) * hh) // ny
            for tx in range(nx):
                x0, x1 = (tx * ww) // nx, ((tx + 1) * ww) // nx
                mt = m[y0:y1, x0:x1]
                if mt.sum() < 16:
                    continue
                at = A[y0:y1, x0:x1][mt]
                gt = G[y0:y1, x0:x1][mt]
                at = at - at.mean(); gt = gt - gt.mean()
                denom = np.sqrt((at * at).sum() * (gt * gt).sum() + 1e-9)
                tile_scores.append(float((at * gt).sum() / denom))
        if len(tile_scores) >= 2:
            tile_scores.sort()
            # 2nd-worst tile (robust to 1 dry corner, catches partial impostor matches)
            t_low = tile_scores[1]
            out[i] = (1.0 - lam) * s0 + lam * t_low
        else:
            out[i] = s0
    return out

def temporal_weighted_probe(fr_list, pre_fn):
    """Align 10 probe frames, compute per-pixel temporal std, down-weight unstable pixels."""
    imgs = [pre_fn(f, b) for f, b in fr_list]
    ref_idx = max(range(len(fr_list)), key=lambda i: B.strength(*fr_list[i]))
    ref = imgs[ref_idx].astype(np.float32)
    h, w = ref.shape
    H, W = 1 << (2 * h - 1).bit_length(), 1 << (2 * w - 1).bit_length()
    Fref = np.fft.rfft2(ref, (H, W))
    stack = [ref]
    for i, im in enumerate(imgs):
        if i == ref_idx: continue
        im32 = im.astype(np.float32)
        cc = np.fft.irfft2(Fref * np.conj(np.fft.rfft2(im32, (H, W))), (H, W))
        best_v, bdy, bdx = -1e9, 0, 0
        for dy in range(-6, 7):
            for dx in range(-6, 7):
                v = cc[dy % H, dx % W]
                if v > best_v: best_v, bdy, bdx = v, dy, dx
        M = np.float32([[1, 0, bdx], [0, 1, bdy]])
        sh = cv2.warpAffine(im32, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=np.nan)
        stack.append(sh)
    S = np.stack(stack, axis=0)
    mu = np.nanmean(S, axis=0)
    sd = np.nanstd(S, axis=0)
    # Inverse-variance soft weight: pixels stable across frames get weight ~1, noisy pixels downweighted
    wt = 1.0 / (1.0 + sd * sd)
    out = mu * wt
    out = (out - out.mean()) / (out.std() + 1e-9)
    return out.astype(np.float64)

def detailed_audit(name, res, c1_gen, c1_imp):
    """Comprehensive scale-fair + per-finger + LOIFO audit."""
    imp40 = np.array([s for k, _, _, s in res if k == 'imp'])
    imp42 = np.array([s for k, _, t, s in res if k == 'imp' or t in B.SLIPS])
    acc37 = np.array([s for k, w, t, s in res if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
    acc39 = np.array([s for k, w, _, s in res if k == 'gen' and w is not None and w >= 0])
    rej30 = np.array([s for k, w, _, s in res if k == 'gen' and w == -1])
    # Per genuine finger (0->print6, 1->print7, 2->print8)
    by_f = {}
    for fi in (0, 1, 2):
        by_f[fi] = np.array([s for k, w, t, s in res if k == 'gen' and w == fi and t not in B.SLIPS])
    # Per impostor finger
    imp_f = {}
    for k, lab, t, s in res:
        if k == 'imp':
            imp_f.setdefault(lab, []).append(s)
    # Dynamic range for fair margin
    dp = (acc37.mean() - imp42.mean()) / np.sqrt((acc37.var() + imp42.var()) / 2 + 1e-9)
    auc = roc_auc(acc37, imp42)
    t_m = float(imp42.max()) + 0.02
    # Scale-normalized margin: 0.02 * (med_acc - med_imp) / 0.305  (baseline cur med_acc - med_imp)
    rng = float(np.median(acc37) - np.median(imp42))
    t_sn = float(imp42.max()) + 0.02 * (rng / 0.305)
    # Equal-TAR (78.4% = 29/37) threshold minus imp_max, normalized by rng
    s_acc = np.sort(acc37)
    thr_78 = float(s_acc[len(s_acc) - 29])
    gap_norm = (thr_78 - float(imp42.max())) / max(rng, 1e-6)
    # Impostor max normalized onto baseline [0, 1] where med_imp=0.312, med_acc=0.617:
    # Or directly report thr_78 - imp_max!
    # LOIFO: for each of 4 impostor fingers, set thr = max(other 3 fingers) + 0.02, check FA on held-out finger!
    loifo_fa = 0
    loifo_n = 0
    for hold in sorted(imp_f):
        other_max = max(max(v) for fn, v in imp_f.items() if fn != hold)
        thr_h = other_max + 0.02
        loifo_fa += sum(1 for x in imp_f[hold] if x >= thr_h)
        loifo_n += len(imp_f[hold])
    # collect1
    ci_nb = c1_imp[1:]
    c1_dp = (c1_gen.mean() - ci_nb.mean()) / np.sqrt((c1_gen.var() + ci_nb.var()) / 2 + 1e-9)
    c1_auc = roc_auc(c1_gen, ci_nb)
    c1_tm = float(ci_nb.max()) + 0.02
    c1_tsn = float(ci_nb.max()) + 0.02 * (float(np.median(c1_gen) - np.median(ci_nb)) / 0.44)
    print(f"\n--- {name} ---")
    print(f"  L3 ALL (n=37 acc, 42 imp, 30 rej): d'={dp:.2f} AUC={auc:.4f} | imp42_max={imp42.max():.4f} (imp40={imp40.max():.4f}) | rng={rng:.3f}")
    print(f"    @imp+0.02 ({t_m:.3f}): acc37={(acc37>=t_m).sum()}/37 ({(acc37>=t_m).mean():.1%}) | acc39={(acc39>=t_m).sum()}/39 ({(acc39>=t_m).mean():.1%}) | rej={(rej30>=t_m).sum()}/30")
    print(f"    @scale-norm ({t_sn:.3f}): acc37={(acc37>=t_sn).sum()}/37 ({(acc37>=t_sn).mean():.1%}) | >imp_max: {(acc37>imp42.max()).sum()}/37 ({(acc37>imp42.max()).mean():.1%})")
    print(f"    gap@78.4%={thr_78 - imp42.max():+.4f} (norm={gap_norm:+.3f}) | LOIFO FA={loifo_fa}/{loifo_n}")
    print(f"    Per genuine finger @+0.02: f0(p6)={(by_f[0]>=t_m).sum()}/{len(by_f[0])}, f1(p7)={(by_f[1]>=t_m).sum()}/{len(by_f[1])}, f2(p8)={(by_f[2]>=t_m).sum()}/{len(by_f[2])}")
    print(f"    Per impostor finger max: " + ", ".join(f"{fn}={max(v):.3f}" for fn, v in sorted(imp_f.items())))
    print(f"  C1 HELD-OUT (n=20 gen, 9 imp excl B1): d'={c1_dp:.2f} AUC={c1_auc:.4f} | imp_max={ci_nb.max():.4f} | gen med={np.median(c1_gen):.3f} min={c1_gen.min():.3f}")
    print(f"    @imp+0.02 ({c1_tm:.3f}): {(c1_gen>=c1_tm).sum()}/20 ({(c1_gen>=c1_tm).mean():.1%}) | @scale-norm ({c1_tsn:.3f}): {(c1_gen>=c1_tsn).sum()}/20")

def run_exact64(name, g_imgs, probes, c1_g, c1_b, geom, whiten_cfg=None, mode='cur', kw=None, probe_mode='vf5'):
    kw = kw or {}
    def xf(im):
        return E1.spectral_whiten(im, **whiten_cfg) if whiten_cfg else im
    G = {f: B.pack_gallery([xf(im) for im in g_imgs[f]], geom) for f in (6, 7, 8)}
    G_raw_imgs = {f: [xf(im) for im in g_imgs[f]] for f in (6, 7, 8)}
    res = []
    for kind, lab, ts, fr in probes:
        if probe_mode == 'vf5':
            p_imgs = [xf(B.pre_cur(*fr[k])) for k in B.VF]
        elif probe_mode == 'temp_wt':
            p_imgs = [xf(temporal_weighted_probe(fr, B.pre_cur))]
        elif probe_mode == 'temp_wt+best':
            p_imgs = [xf(temporal_weighted_probe(fr, B.pre_cur)),
                      xf(B.pre_cur(*max(fr, key=lambda x: B.strength(*x))))]
        best = -1e9
        for im in p_imgs:
            if mode == 'tile':
                for f in (6, 7, 8):
                    m = float(tile_consistency_rerank(im, G_raw_imgs[f], G[f], geom, **kw).max())
                    if m > best: best = m
            else:
                p = B.prep_probe(im, geom)
                for f in (6, 7, 8):
                    m = float(score_pair_exact64(p, G[f], geom, mode=mode, **kw).max())
                    if m > best: best = m
        res.append((kind, lab, ts, best))
    # collect1
    g1 = [xf(im) for im in c1_g]
    b1 = [xf(im) for im in c1_b]
    Gc1 = B.pack_gallery(g1, geom)
    cg, ci = [], []
    for i, im in enumerate(g1):
        if mode == 'tile':
            sc = tile_consistency_rerank(im, g1, Gc1, geom, **kw)
        else:
            sc = score_pair_exact64(B.prep_probe(im, geom), Gc1, geom, mode=mode, **kw)
        sc[i] = -1e9
        cg.append(float(sc.max()))
    for im in b1:
        if mode == 'tile':
            ci.append(float(tile_consistency_rerank(im, g1, Gc1, geom, **kw).max()))
        else:
            ci.append(float(score_pair_exact64(B.prep_probe(im, geom), Gc1, geom, mode=mode, **kw).max()))
    detailed_audit(name, res, np.array(cg), np.array(ci))

def main():
    gal_raw, st7, probes = B.load_live3_raw()
    c1 = B.load_collect1_raw()
    g_imgs = {
        6: [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[6]],
        7: st7,
        8: [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[8]],
    }
    c1_g = [B.pre_cur(*frs[-1]) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    c1_b = [B.pre_cur(*frs[-1]) for _, frs in c1['B_other']]
    h, w = g_imgs[6][0].shape
    geom7 = B.build_geom(h, w, angles=(-15, -10, -5, 0, 5, 10, 15))
    geom13 = B.build_geom(h, w, angles=tuple(np.arange(-15, 15.1, 2.5)))

    run_exact64('1. cur (baseline, 7 rot)',       g_imgs, probes, c1_g, c1_b, geom7,  mode='cur')
    run_exact64('2. rot13 (2.5deg, +-15)',        g_imgs, probes, c1_g, c1_b, geom13, mode='cur')
    run_exact64('3. w07_rot7 (whiten 0.7, 7r)',   g_imgs, probes, c1_g, c1_b, geom7,  whiten_cfg=dict(alpha=0.7, eps_rel=0.05), mode='cur')
    run_exact64('4. w07_rot13 (whiten 0.7, 13r)', g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), mode='cur')
    run_exact64('5. sl05_rot7 (p1-0.5*sl, 7r)',   g_imgs, probes, c1_g, c1_b, geom7,  mode='sl', kw=dict(lam=0.5))
    run_exact64('6. sl_norm05_rot7 (scale-pres)', g_imgs, probes, c1_g, c1_b, geom7,  mode='sl_norm', kw=dict(lam=0.5))
    run_exact64('7. sl_norm05_rot13 (scale-pr)',  g_imgs, probes, c1_g, c1_b, geom13, mode='sl_norm', kw=dict(lam=0.5))
    run_exact64('8. psr003_rot7 (p1+0.03*psr)',   g_imgs, probes, c1_g, c1_b, geom7,  mode='psr_add', kw=dict(lam=0.03))
    run_exact64('9. psr003_rot13 (p1+0.03*psr)',  g_imgs, probes, c1_g, c1_b, geom13, mode='psr_add', kw=dict(lam=0.03))
    run_exact64('10. tile_2x3_l03 (rot7)',        g_imgs, probes, c1_g, c1_b, geom7,  mode='tile', kw=dict(n_tiles=(2, 3), lam=0.3))
    run_exact64('11. temp_wt_probe (rot7)',       g_imgs, probes, c1_g, c1_b, geom7,  mode='cur', probe_mode='temp_wt+best')

if __name__ == '__main__':
    main()
