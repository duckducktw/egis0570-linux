"""Section B Round 4: Bounded [0, 1] PSR-gated NCC + combined check + per-press failure diagnosis (for B & D)."""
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
import exp_b3 as E3

def score_bounded_psr(p_prepped, gal_packed, geom, c=3.0, mode='mul'):
    fa, p_rots = p_prepped
    H, W = geom['H'], geom['W']
    n_gal = gal_packed[0][0].shape[0]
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
    if mode == 'mul':
        # Bounded in [-1, 1]: if p1 <= 0 -> p1; else p1 * psr / (psr + c)
        return np.where(p1 > 0.0, p1 * (psr / (psr + c)), p1)
    elif mode == 'sqrt_mul':
        return np.where(p1 > 0.0, p1 * np.sqrt(psr / (psr + c)), p1)
    elif mode == 'p1_minus_sd':
        # Subtract c * std(V): washboard surfaces have higher std(V)!
        return p1 - c * sd
    elif mode == 'p1_div_sd_soft':
        # p1 / (1 + c * sd): bounded in [-1, 1]!
        return p1 / (1.0 + c * sd)
    raise ValueError(mode)

def run_bounded(name, g_imgs, probes, c1_g, c1_b, geom, whiten_cfg=None, c=3.0, mode='mul'):
    def xf(im):
        return E1.spectral_whiten(im, **whiten_cfg) if whiten_cfg else im
    G = {f: B.pack_gallery([xf(im) for im in g_imgs[f]], geom) for f in (6, 7, 8)}
    res = []
    for kind, lab, ts, fr in probes:
        P = [B.prep_probe(xf(B.pre_cur(*fr[k])), geom) for k in B.VF]
        best = -1e9
        for p in P:
            for f in (6, 7, 8):
                m = float(score_bounded_psr(p, G[f], geom, c=c, mode=mode).max())
                if m > best: best = m
        res.append((kind, lab, ts, best))
    g1 = [xf(im) for im in c1_g]
    b1 = [xf(im) for im in c1_b]
    Gc1 = B.pack_gallery(g1, geom)
    cg, ci = [], []
    for i, im in enumerate(g1):
        sc = score_bounded_psr(B.prep_probe(im, geom), Gc1, geom, c=c, mode=mode)
        sc[i] = -1e9
        cg.append(float(sc.max()))
    for im in b1:
        ci.append(float(score_bounded_psr(B.prep_probe(im, geom), Gc1, geom, c=c, mode=mode).max()))
    E3.detailed_audit(name, res, np.array(cg), np.array(ci))
    return res, np.array(cg), np.array(ci)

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

    res_cur, cg_cur, ci_cur = run_bounded('cur (c=0, baseline)', g_imgs, probes, c1_g, c1_b, geom7, c=0.0, mode='mul')
    res_p2, _, _  = run_bounded('psr_mul_c2 (rot7)',   g_imgs, probes, c1_g, c1_b, geom7,  c=2.0, mode='mul')
    res_p3, _, _  = run_bounded('psr_mul_c3 (rot7)',   g_imgs, probes, c1_g, c1_b, geom7,  c=3.0, mode='mul')
    res_p4, _, _  = run_bounded('psr_mul_c4 (rot7)',   g_imgs, probes, c1_g, c1_b, geom7,  c=4.0, mode='mul')
    res_p6, _, _  = run_bounded('psr_mul_c6 (rot7)',   g_imgs, probes, c1_g, c1_b, geom7,  c=6.0, mode='mul')
    res_p4r, _, _ = run_bounded('psr_mul_c4 (rot13)',  g_imgs, probes, c1_g, c1_b, geom13, c=4.0, mode='mul')
    res_sd, _, _  = run_bounded('p1_minus_2sd (rot7)', g_imgs, probes, c1_g, c1_b, geom7,  c=2.0, mode='p1_minus_sd')
    res_ds, _, _  = run_bounded('p1_div_1+8sd (rot7)', g_imgs, probes, c1_g, c1_b, geom7,  c=8.0, mode='p1_div_sd_soft')
    res_wp, _, _  = run_bounded('w07+psr_c3 (rot7)',   g_imgs, probes, c1_g, c1_b, geom7,  whiten_cfg=dict(alpha=0.7, eps_rel=0.05), c=3.0, mode='mul')
    res_wpr, _, _ = run_bounded('w07+psr_c3 (rot13)',  g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), c=3.0, mode='mul')

    # Print diagnostic of missed genuine presses & top impostors (for Section D!)
    print("\n=== DIAGNOSTIC: Weakest acc37 & Top imp42 (cur vs psr_mul_c4 vs w07+psr_c3) ===")
    m_cur = {t: (k, l, s) for k, l, t, s in res_cur}
    m_p4  = {t: s for _, _, t, s in res_p4}
    m_wp  = {t: s for _, _, t, s in res_wp}
    m_p4r = {t: s for _, _, t, s in res_p4r}
    # Frame strength & diff stats for each probe
    fr_stats = {}
    for kind, lab, ts, fr in probes:
        sts = [B.strength(*fr[k]) for k in B.VF]
        means = [float(np.maximum((fr[k][0] - fr[k][1])[B.B:-B.B, B.B:-B.B], 0).mean()) for k in B.VF]
        # Coverage fraction: pixels where frame - bg > 20
        covs = [float(((fr[k][0] - fr[k][1])[B.B:-B.B, B.B:-B.B] > 20).mean()) for k in B.VF]
        fr_stats[ts] = (max(means), max(covs), min(covs))
    print("Top 10 impostors (by cur):")
    imps = [(t, l, s) for t, (k, l, s) in m_cur.items() if k == 'imp' or t in B.SLIPS]
    for t, l, s in sorted(imps, key=lambda x: -x[2])[:10]:
        mm, mc, _ = fr_stats[t]
        print(f"  IMP {str(l):8s} {t} cur={s:.3f} psr4={m_p4[t]:.3f} psr4r13={m_p4r[t]:.3f} w07p3={m_wp[t]:.3f} | fg_mean={mm:5.1f} cov={mc:.0%}")
    print("Weakest 12 genuine acc37 (by cur):")
    gens = [(t, l, s) for t, (k, l, s) in m_cur.items() if k == 'gen' and l is not None and l >= 0 and t not in B.SLIPS]
    for t, l, s in sorted(gens, key=lambda x: x[2])[:12]:
        mm, mc, _ = fr_stats[t]
        print(f"  GEN f{l}       {t} cur={s:.3f} psr4={m_p4[t]:.3f} psr4r13={m_p4r[t]:.3f} w07p3={m_wp[t]:.3f} | fg_mean={mm:5.1f} cov={mc:.0%}")
    print("Summary of 30 rejected live probes (winner=-1):")
    rejs = [(t, l, s) for t, (k, l, s) in m_cur.items() if k == 'gen' and l == -1]
    rm = [fr_stats[t][0] for t, _, _ in rejs]
    rc = [fr_stats[t][1] for t, _, _ in rejs]
    gm = [fr_stats[t][0] for t, _, _ in gens]
    gc = [fr_stats[t][1] for t, _, _ in gens]
    print(f"  acc37 fg_mean med={np.median(gm):.1f} (min={min(gm):.1f}) cov med={np.median(gc):.0%} (min={min(gc):.0%})")
    print(f"  rej30 fg_mean med={np.median(rm):.1f} (min={min(rm):.1f}) cov med={np.median(rc):.0%} (min={min(rc):.0%})")
    for t, l, s in sorted(rejs, key=lambda x: -x[2])[:10]:
        mm, mc, _ = fr_stats[t]
        print(f"  REJ          {t} cur={s:.3f} psr4={m_p4[t]:.3f} psr4r13={m_p4r[t]:.3f} w07p3={m_wp[t]:.3f} | fg_mean={mm:5.1f} cov={mc:.0%}")

if __name__ == '__main__':
    main()
