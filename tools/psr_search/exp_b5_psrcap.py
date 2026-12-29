"""Section B Round 5: Scale-preserving PSR-capped NCC (p1 * min(1, psr/K) and p1 * tanh(psr/K))
vs cur, sl05, w07 — exact float64 on live3 + collect1 + synthetic unit-test parity check!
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
import exp_b3 as E3

def score_psrcap(p_prepped, gal_packed, geom, K=8.0, kind='clip'):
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
    if kind == 'clip':
        g = np.minimum(1.0, psr / K)
    elif kind == 'tanh':
        g = np.tanh(psr / K)
    elif kind == 'hill':
        # Smooth saturating: (psr/(psr+c)) / (ref/(ref+c)) clamped to 1
        c = K
        g = np.minimum(1.0, (psr / (psr + c)) * ((12.0 + c) / 12.0))
    else:
        raise ValueError(kind)
    return np.where(p1 > 0.0, p1 * g, p1)

def run_one(name, g_imgs, probes, c1_g, c1_b, geom, K, kind):
    G = {f: B.pack_gallery(g_imgs[f], geom) for f in (6, 7, 8)}
    res = []
    for k_, lab, ts, fr in probes:
        P = [B.prep_probe(B.pre_cur(*fr[k]), geom) for k in B.VF]
        best = -1e9
        for p in P:
            for f in (6, 7, 8):
                m = float(score_psrcap(p, G[f], geom, K=K, kind=kind).max())
                if m > best: best = m
        res.append((k_, lab, ts, best))
    Gc1 = B.pack_gallery(c1_g, geom)
    cg, ci = [], []
    for i, im in enumerate(c1_g):
        sc = score_psrcap(B.prep_probe(im, geom), Gc1, geom, K=K, kind=kind)
        sc[i] = -1e9
        cg.append(float(sc.max()))
    for im in c1_b:
        ci.append(float(score_psrcap(B.prep_probe(im, geom), Gc1, geom, K=K, kind=kind).max()))
    E3.detailed_audit(name, res, np.array(cg), np.array(ci))
    # Also check exact equal-TAR (78.4%) threshold & impostor max (raw, unscaled)
    imp42 = np.array([s for k_, _, t, s in res if k_ == 'imp' or t in B.SLIPS])
    acc37 = np.array([s for k_, w, t, s in res if k_ == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
    s_acc = np.sort(acc37)
    thr78 = float(s_acc[len(s_acc) - 29])
    print(f"    [Scale check] acc37 median={np.median(acc37):.3f} thr@78.4%={thr78:.3f} imp42_max={imp42.max():.3f} (diff={thr78-imp42.max():+.3f})")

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

    # Baseline
    run_one('cur (baseline, K=0)', g_imgs, probes, c1_g, c1_b, geom7, K=1e-9, kind='clip')
    for K in (7.0, 8.0, 9.0, 10.0):
        run_one(f'psr_clip_K{int(K)} (rot7)', g_imgs, probes, c1_g, c1_b, geom7, K=K, kind='clip')
    for K in (5.0, 6.0, 7.0, 8.0):
        run_one(f'psr_tanh_K{int(K)} (rot7)', g_imgs, probes, c1_g, c1_b, geom7, K=K, kind='tanh')
    run_one('psr_clip_K8 (rot13)', g_imgs, probes, c1_g, c1_b, geom13, K=8.0, kind='clip')
    run_one('psr_tanh_K6 (rot13)', g_imgs, probes, c1_g, c1_b, geom13, K=6.0, kind='tanh')

    # Synthetic unit-test parity check (self-match and shifted smooth noise)
    print("\n=== Synthetic unit-test parity check ===")
    st = np.uint32(99)
    raw = np.empty(57 * 114, np.uint16)
    for i in range(raw.size):
        st ^= (st << np.uint32(13)); st ^= (st >> np.uint32(17)); st ^= (st << np.uint32(5))
        raw[i] = int(st) % 256
    big = raw.reshape(57, 114).astype(np.float32)
    a = cv2.blur(big, (5, 5), borderType=cv2.BORDER_REPLICATE)
    b = np.zeros_like(a)
    for y in range(57):
        for x in range(114):
            b[y, x] = a[min(y + 4, 56), min(x + 8, 113)]
    bg = np.zeros_like(a)
    pa = B.pre_cur(a, bg)
    pb = B.pre_cur(b, bg)
    Ga = B.pack_gallery([pa], geom7)
    Gb = B.pack_gallery([pb], geom7)
    for name, K, kind in [('cur', 1e-9, 'clip'), ('clip_K8', 8.0, 'clip'), ('clip_K9', 9.0, 'clip'), ('tanh_K6', 6.0, 'tanh'), ('tanh_K7', 7.0, 'tanh')]:
        s_self = float(score_psrcap(B.prep_probe(pa, geom7), Ga, geom7, K=K, kind=kind)[0])
        s_shft = float(score_psrcap(B.prep_probe(pa, geom7), Gb, geom7, K=K, kind=kind)[0])
        print(f"  {name:10s}: self={s_self:.4f} (need >0.99), shifted={s_shft:.4f} (need >0.90)")

if __name__ == '__main__':
    main()
