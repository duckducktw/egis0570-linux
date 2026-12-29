"""Section B Round 2:
Part A (v3-compatible, all 3 fingers {6,7,8} + collect1):
  Synergy of spectral whitening + 2.5 deg rotation grid + multi-frame denoising + sidelobe/PSR.
Part B (preprocessing changes, fingers {6,8} vs cur on {6,8} + collect1):
  ln_eps noise floor, foreground contact mask, coherence weighting, tanh, rank norm, DoG,
  and full-res spectral whitening.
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

def fast_eval_v3(name, g_imgs, probes, c1_g, c1_b, geom,
                 whiten_cfg=None, mf_mode='vf5', surface_mode='max',
                 sl_lam=0.5, psr_lam=0.03):
    t0 = time.time()
    def xf(im):
        return E1.spectral_whiten(im, **whiten_cfg) if whiten_cfg else im

    G = {f: E1.pack_gallery32([xf(im) for im in g_imgs[f]], geom) for f in (6, 7, 8)}

    def eval_one_probe_imgs(p_imgs, Gdict, fids):
        best = -1e9
        for im in p_imgs:
            p = E1.prep_probe32(xf(im), geom)
            for f in fids:
                if surface_mode == 'max':
                    fa, p_rots = p
                    for ri, r in enumerate(geom['rots']):
                        FG, Sb, Vb = Gdict[f][ri]; sa, va = p_rots[ri]
                        sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                        v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                        m = float(v.max())
                        if m > best: best = m
                else:
                    st = E1.score_surface_stats(p, Gdict[f], geom)
                    m = float(st[surface_mode].max())
                    if m > best: best = m
        return best

    res = []
    for kind, lab, ts, fr in probes:
        if mf_mode == 'vf5':
            p_imgs = [B.pre_cur(*fr[k]) for k in B.VF]
        elif mf_mode == 'avg5':
            p_imgs = [E1.align_and_average_frames([fr[k] for k in B.VF], B.pre_cur)]
        elif mf_mode == 'avg10':
            p_imgs = [E1.align_and_average_frames(fr, B.pre_cur)]
        elif mf_mode == 'avg10+best':
            avg = E1.align_and_average_frames(fr, B.pre_cur)
            best1 = B.pre_cur(*max(fr, key=lambda x: B.strength(*x)))
            p_imgs = [avg, best1]
        elif mf_mode == 'avg5+vf5':
            avg = E1.align_and_average_frames([fr[k] for k in B.VF], B.pre_cur)
            p_imgs = [avg] + [B.pre_cur(*fr[k]) for k in B.VF]
        else:
            raise ValueError(mf_mode)
        res.append((kind, lab, ts, eval_one_probe_imgs(p_imgs, G, (6, 7, 8))))

    # collect1 (held-out)
    Gc1 = E1.pack_gallery32([xf(im) for im in c1_g], geom)
    cg, ci = [], []
    for i, im in enumerate(c1_g):
        p = E1.prep_probe32(xf(im), geom)
        if surface_mode == 'max':
            fa, p_rots = p
            sc = np.full(len(c1_g), -1e9, np.float32)
            for ri, r in enumerate(geom['rots']):
                FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                sc = np.maximum(sc, v.max(axis=1))
        else:
            sc = E1.score_surface_stats(p, Gc1, geom)[surface_mode].copy()
        sc[i] = -1e9
        cg.append(float(sc.max()))
    for im in c1_b:
        p = E1.prep_probe32(xf(im), geom)
        if surface_mode == 'max':
            fa, p_rots = p
            best = -1e9
            for ri, r in enumerate(geom['rots']):
                FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                best = max(best, float(v.max()))
            ci.append(best)
        else:
            ci.append(float(E1.score_surface_stats(p, Gc1, geom)[surface_mode].max()))

    # Print rich scale-fair report (incl. d' and equal-TAR imp max)
    imp42 = np.array([s for k, _, t, s in res if k == 'imp' or t in B.SLIPS])
    imp40 = np.array([s for k, _, _, s in res if k == 'imp'])
    acc37 = np.array([s for k, w, t, s in res if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
    acc39 = np.array([s for k, w, _, s in res if k == 'gen' and w is not None and w >= 0])
    rej30 = np.array([s for k, w, _, s in res if k == 'gen' and w == -1])
    dp = (acc37.mean() - imp42.mean()) / np.sqrt((acc37.var() + imp42.var()) / 2 + 1e-9)
    t_m = float(imp42.max()) + 0.02
    t_s = float(imp42.max()) + 1e-9
    cg_a, ci_a = np.array(cg), np.array(ci[1:])
    c1_tm = float(ci_a.max()) + 0.02
    c1_dp = (cg_a.mean() - ci_a.mean()) / np.sqrt((cg_a.var() + ci_a.var()) / 2 + 1e-9)
    print(f"{name:22s} ({time.time()-t0:4.1f}s) | L3 d'={dp:4.2f} imp42={imp42.max():.3f}(40:{imp40.max():.3f}) @+02({t_m:.3f}): acc37={((acc37>=t_m).mean()):5.1%}({int((acc37>=t_m).sum()):2d}/37) [>max:{(acc37>t_s).mean():5.1%}] acc39={(acc39>=t_m).mean():5.1%} rej={(rej30>=t_m).mean():4.1%} | C1 d'={c1_dp:4.2f} imp={ci_a.max():.3f} tar={(cg_a>=c1_tm).mean():5.1%}({int((cg_a>=c1_tm).sum()):2d}/20) med={np.median(cg_a):.3f}")

# Track 2 preprocessing variants (evaluated on fingers {6, 8} + collect1)
def pre_ln_eps(f, b, eps=0.15):
    return B.pre_cur(f, b, ln_eps=eps)

def pre_fg_weight(f, b):
    diff = (f - b)[B.B:-B.B, B.B:-B.B]
    fg = cv2.GaussianBlur(np.maximum(diff, 0.0), (0, 0), 4.0)
    fg = fg / (fg.max() + 1e-6)
    x = diff - cv2.GaussianBlur(diff, (0, 0), 3.0)
    x = cv2.GaussianBlur(x, (0, 0), 0.8)
    x = x / (np.sqrt(cv2.GaussianBlur(x * x, (0, 0), 4.0)) + 0.1 * x.std())
    x = x * np.sqrt(fg + 0.05)
    x = (x - x.mean()) / (x.std() + 1e-9)
    return cv2.resize(x, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_LINEAR).astype(np.float64)

def pre_coh_weight(f, b, p=0.5):
    x = (f - b)[B.B:-B.B, B.B:-B.B]
    x = x - cv2.GaussianBlur(x, (0, 0), 3.0)
    x = cv2.GaussianBlur(x, (0, 0), 0.8)
    x = x / (np.sqrt(cv2.GaussianBlur(x * x, (0, 0), 4.0)) + 1e-3 * x.std())
    gx = cv2.Sobel(x, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(x, cv2.CV_64F, 0, 1, ksize=3)
    gxx = cv2.GaussianBlur(gx * gx, (0, 0), 2.5)
    gyy = cv2.GaussianBlur(gy * gy, (0, 0), 2.5)
    gxy = cv2.GaussianBlur(gx * gy, (0, 0), 2.5)
    coh = np.sqrt((gxx - gyy)**2 + 4 * gxy**2) / (gxx + gyy + 1e-9)
    x = x * np.power(np.clip(coh, 0, 1), p)
    x = (x - x.mean()) / (x.std() + 1e-9)
    return cv2.resize(x, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_LINEAR).astype(np.float64)

def pre_tanh(f, b, k=1.5):
    x = (f - b)[B.B:-B.B, B.B:-B.B]
    x = x - cv2.GaussianBlur(x, (0, 0), 3.0)
    x = cv2.GaussianBlur(x, (0, 0), 0.8)
    x = x / (np.sqrt(cv2.GaussianBlur(x * x, (0, 0), 4.0)) + 1e-3 * x.std())
    x = (x - x.mean()) / (x.std() + 1e-9)
    x = np.tanh(k * x)
    x = (x - x.mean()) / (x.std() + 1e-9)
    return cv2.resize(x, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_LINEAR).astype(np.float64)

def pre_rank(f, b):
    x = (f - b)[B.B:-B.B, B.B:-B.B]
    x = x - cv2.GaussianBlur(x, (0, 0), 3.0)
    x = cv2.GaussianBlur(x, (0, 0), 0.8)
    x = x / (np.sqrt(cv2.GaussianBlur(x * x, (0, 0), 4.0)) + 1e-3 * x.std())
    # Rank normalization to [-1, 1]
    order = np.argsort(x.ravel())
    ranks = np.empty_like(order, dtype=np.float64)
    ranks[order] = np.linspace(-1.0, 1.0, order.size)
    x = ranks.reshape(x.shape)
    return cv2.resize(x, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_LINEAR).astype(np.float64)

def pre_full_whiten(f, b, alpha=0.8):
    x = B.pre_cur(f, b, scale=1.0)
    return E1.spectral_whiten(x, alpha=alpha, eps_rel=0.05)

def eval_track2(name, pre_fn, gal_raw, probes, c1, geom, whiten_cfg=None, mf_enroll=False):
    t0 = time.time()
    def xf(im):
        return E1.spectral_whiten(im, **whiten_cfg) if whiten_cfg else im
    G = {}
    for f in (6, 8):
        if mf_enroll:
            imgs = [xf(E1.align_and_average_frames(fr, pre_fn)) for fr in gal_raw[f]]
        else:
            imgs = [xf(pre_fn(*max(fr, key=lambda x: B.strength(*x)))) for fr in gal_raw[f]]
        G[f] = E1.pack_gallery32(imgs, geom)
    imp41, acc27, rej30 = [], [], []
    for kind, lab, ts, fr in probes:
        if kind == 'gen' and lab == 1:
            continue
        P = [E1.prep_probe32(xf(pre_fn(*fr[k])), geom) for k in B.VF]
        best = -1e9
        for p in P:
            fa, p_rots = p
            for f in (6, 8):
                for ri, r in enumerate(geom['rots']):
                    FG, Sb, Vb = G[f][ri]; sa, va = p_rots[ri]
                    sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                    v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                    m = float(v.max())
                    if m > best: best = m
        if kind == 'imp' or ts in B.SLIPS:
            imp41.append(best)
        elif lab is not None and lab >= 0:
            acc27.append(best)
        elif lab == -1:
            rej30.append(best)
    imp41, acc27, rej30 = map(np.array, (imp41, acc27, rej30))
    # collect1
    c1_g = [xf(pre_fn(*frs[-1])) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    c1_b = [xf(pre_fn(*frs[-1])) for _, frs in c1['B_other']]
    Gc1 = E1.pack_gallery32(c1_g, geom)
    cg, ci = [], []
    for i, im in enumerate(c1_g):
        fa, p_rots = E1.prep_probe32(im, geom)
        sc = np.full(len(c1_g), -1e9, np.float32)
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
            v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
            sc = np.maximum(sc, v.max(axis=1))
        sc[i] = -1e9; cg.append(float(sc.max()))
    for im in c1_b:
        fa, p_rots = E1.prep_probe32(im, geom)
        best = -1e9
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
            v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
            best = max(best, float(v.max()))
        ci.append(best)
    cg, ci = np.array(cg), np.array(ci[1:])
    dp = (acc27.mean() - imp41.mean()) / np.sqrt((acc27.var() + imp41.var()) / 2 + 1e-9)
    tm = float(imp41.max()) + 0.02
    c1_tm = float(ci.max()) + 0.02
    print(f"{name:22s} ({time.time()-t0:4.1f}s) | L3(6,8) d'={dp:4.2f} imp41={imp41.max():.3f} @+02({tm:.3f}): acc27={(acc27>=tm).mean():5.1%}({int((acc27>=tm).sum()):2d}/27) [>max:{(acc27>imp41.max()).mean():5.1%}] rej={(rej30>=tm).mean():4.1%} | C1 imp={ci.max():.3f} tar={(cg>=c1_tm).mean():5.1%}({int((cg>=c1_tm).sum()):2d}/20) med={np.median(cg):.3f}")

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
    geom7 = E1.build_geom32(h, w, angles=(-15, -10, -5, 0, 5, 10, 15))
    geom13 = E1.build_geom32(h, w, angles=tuple(np.arange(-15, 15.1, 2.5)))

    print("=== PART A: Synergy of v3-compatible mechanisms (3 fingers {6,7,8} + collect1) ===")
    fast_eval_v3('cur (baseline)',      g_imgs, probes, c1_g, c1_b, geom7)
    fast_eval_v3('w07_rot7',            g_imgs, probes, c1_g, c1_b, geom7,  whiten_cfg=dict(alpha=0.7, eps_rel=0.05))
    fast_eval_v3('w06_rot13',           g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.6, eps_rel=0.05))
    fast_eval_v3('w07_rot13',           g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05))
    fast_eval_v3('w08_rot13',           g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.8, eps_rel=0.05))
    fast_eval_v3('w09_rot13',           g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.9, eps_rel=0.05))
    fast_eval_v3('w10_rot13',           g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=1.0, eps_rel=0.05))
    fast_eval_v3('w07_avg5_rot13',      g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), mf_mode='avg5')
    fast_eval_v3('w08_avg10_rot13',     g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.8, eps_rel=0.05), mf_mode='avg10')
    fast_eval_v3('w08_avg10+b_rot13',   g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.8, eps_rel=0.05), mf_mode='avg10+best')
    fast_eval_v3('w07_rot7_sl05',       g_imgs, probes, c1_g, c1_b, geom7,  whiten_cfg=dict(alpha=0.7, eps_rel=0.05), surface_mode='p1_minus_05sl')
    fast_eval_v3('w07_rot13_sl05',      g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), surface_mode='p1_minus_05sl')
    fast_eval_v3('w07_rot13_psr003',    g_imgs, probes, c1_g, c1_b, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), surface_mode='p1_plus_003psr')
    fast_eval_v3('cur_rot13_sl05',      g_imgs, probes, c1_g, c1_b, geom13, surface_mode='p1_minus_05sl')
    fast_eval_v3('cur_rot13_psr003',    g_imgs, probes, c1_g, c1_b, geom13, surface_mode='p1_plus_003psr')

    print("\n=== PART B: Preprocessing & Representation candidates (2 fingers {6,8} + collect1) ===")
    eval_track2('cur (6,8 baseline)',   B.pre_cur,                                gal_raw, probes, c1, geom7)
    eval_track2('ln_eps=0.10',          lambda f, b: pre_ln_eps(f, b, 0.10),      gal_raw, probes, c1, geom7)
    eval_track2('ln_eps=0.25',          lambda f, b: pre_ln_eps(f, b, 0.25),      gal_raw, probes, c1, geom7)
    eval_track2('ln_eps=0.50',          lambda f, b: pre_ln_eps(f, b, 0.50),      gal_raw, probes, c1, geom7)
    eval_track2('fg_weight',            pre_fg_weight,                            gal_raw, probes, c1, geom7)
    eval_track2('coh_weight_p05',       lambda f, b: pre_coh_weight(f, b, 0.5),   gal_raw, probes, c1, geom7)
    eval_track2('coh_weight_p10',       lambda f, b: pre_coh_weight(f, b, 1.0),   gal_raw, probes, c1, geom7)
    eval_track2('tanh_k15',             lambda f, b: pre_tanh(f, b, 1.5),         gal_raw, probes, c1, geom7)
    eval_track2('tanh_k20',             lambda f, b: pre_tanh(f, b, 2.0),         gal_raw, probes, c1, geom7)
    eval_track2('rank_norm',            pre_rank,                                 gal_raw, probes, c1, geom7)
    eval_track2('mf_enroll_cur',        B.pre_cur,                                gal_raw, probes, c1, geom7, mf_enroll=True)
    eval_track2('mf_enroll_w07_r13',    B.pre_cur,                                gal_raw, probes, c1, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05), mf_enroll=True)
    eval_track2('tanh15_w07_r13',       lambda f, b: pre_tanh(f, b, 1.5),         gal_raw, probes, c1, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05))
    eval_track2('lneps15_w07_r13',      lambda f, b: pre_ln_eps(f, b, 0.15),      gal_raw, probes, c1, geom13, whiten_cfg=dict(alpha=0.7, eps_rel=0.05))

if __name__ == '__main__':
    main()
