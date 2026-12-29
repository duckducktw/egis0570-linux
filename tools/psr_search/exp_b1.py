"""Section B Round 1: v3-compatible matching & multi-frame candidates.
Evaluates on live3 (3-finger all: acc39, acc37_noslip, rej30, imp40, imp42)
AND collect1 (held-out confirmation: 20 gen LOO, 9 imp excl B1).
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

# Fast float32/complex64 batched NCC for rapid screening; exact float64 for winners
def build_geom32(h, w, angles=(-15, -10, -5, 0, 5, 10, 15), min_overlap=0.5):
    g = B.build_geom(h, w, angles=angles, min_overlap=min_overlap)
    for r in g['rots']:
        r['FM32'] = r['FM'].astype(np.complex64)
        r['inv_cnt32'] = r['inv_cnt'].astype(np.float32)
    return g

def pack_gallery32(imgs, geom):
    n = len(imgs)
    h, w, H, W = geom['h'], geom['w'], geom['H'], geom['W']
    W2 = W // 2 + 1
    F1 = np.fft.rfft2(np.ones((h, w), np.float32), (H, W)).astype(np.complex64)
    per_rot = []
    for r in geom['rots']:
        M = cv2.getRotationMatrix2D((w / 2, h / 2), r['angle'], 1.0)
        FG = np.empty((n, H, W2), np.complex64)
        Sbs = np.empty((n, len(r['ys'])), np.float32)
        Vbs = np.empty((n, len(r['ys'])), np.float32)
        for i, img in enumerate(imgs):
            br = cv2.warpAffine(img.astype(np.float32), M, (w, h),
                                flags=cv2.INTER_LINEAR, borderValue=np.nan)
            bz = np.where(np.isnan(br), 0.0, br).astype(np.float32)
            fb = np.fft.rfft2(bz, (H, W)).astype(np.complex64)
            fb2 = np.fft.rfft2(bz * bz, (H, W)).astype(np.complex64)
            FG[i] = np.conj(fb)
            sb = np.fft.irfft2(F1 * np.conj(fb), (H, W)).astype(np.float32)[r['ys'], r['xs']]
            sbb = np.fft.irfft2(F1 * np.conj(fb2), (H, W)).astype(np.float32)[r['ys'], r['xs']]
            Sbs[i] = sb
            Vbs[i] = np.maximum(sbb - sb * sb * r['inv_cnt32'], 0.0)
        per_rot.append((FG, Sbs, Vbs))
    return per_rot

def prep_probe32(img, geom):
    H, W = geom['H'], geom['W']
    a = img.astype(np.float32)
    fa = np.fft.rfft2(a, (H, W)).astype(np.complex64)
    fa2 = np.fft.rfft2(a * a, (H, W)).astype(np.complex64)
    per_rot = []
    for r in geom['rots']:
        sa = np.fft.irfft2(fa * np.conj(r['FM32']), (H, W)).astype(np.float32)[r['ys'], r['xs']]
        saa = np.fft.irfft2(fa2 * np.conj(r['FM32']), (H, W)).astype(np.float32)[r['ys'], r['xs']]
        va = np.maximum(saa - sa * sa * r['inv_cnt32'], 0.0)
        per_rot.append((sa, va))
    return fa, per_rot

def score_surface_stats(p_prepped, gal_packed, geom):
    """Returns dict of candidate scores (per gallery sample) computed from ONE NCC surface pass."""
    fa, p_rots = p_prepped
    H, W = geom['H'], geom['W']
    n_gal = gal_packed[0][0].shape[0]
    n_rot = len(geom['rots'])
    all_v = []
    rot_max = np.empty((n_gal, n_rot), np.float32)
    for ri, r in enumerate(geom['rots']):
        FG, Sb, Vb = gal_packed[ri]
        sa, va = p_rots[ri]
        sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W)).astype(np.float32)[:, r['ys'], r['xs']]
        cov = sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]
        v = cov / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
        all_v.append(v)
        rot_max[:, ri] = v.max(axis=1)
    V = np.concatenate(all_v, axis=1)  # (n_gal, M)
    p1 = V.max(axis=1)
    mu = V.mean(axis=1)
    sd = V.std(axis=1) + np.float32(1e-9)
    psr = (p1 - mu) / sd
    # 98th percentile (robust sidelobe level across whole surface)
    q98 = np.percentile(V, 98, axis=1).astype(np.float32)
    q99 = np.percentile(V, 99, axis=1).astype(np.float32)
    # Rotation contrast: best rotation minus median of all rotations' maxima
    rmed = np.median(rot_max, axis=1)
    # Sidelobe in same rotation outside r>=2.0..8.0 px around peak
    sl_same = np.empty(n_gal, np.float32)
    best_ri = np.argmax(rot_max, axis=1)
    for i in range(n_gal):
        ri = int(best_ri[i])
        r = geom['rots'][ri]
        vi = all_v[ri][i]
        j = int(np.argmax(vi))
        d2 = (r['dys'] - r['dys'][j])**2 + (r['dxs'] - r['dxs'][j])**2
        ann = (d2 >= 4) & (d2 <= 64)  # radius 2..8 px (half-res: ridge period ~3.5px)
        sl_same[i] = vi[ann].max() if ann.any() else 0.0
    return {
        'cur': p1,
        'psr_only': psr,
        'p1_plus_003psr': p1 + 0.03 * psr,
        'p1_minus_05sl': p1 - 0.5 * sl_same,
        'p1_minus_08sl': p1 - 0.8 * sl_same,
        'p1_minus_10sl': p1 - 1.0 * sl_same,
        'p1_minus_q99': p1 - q99,
        'p1_minus_q98': p1 - q98,
        'p1_minus_05rmed': p1 - 0.5 * rmed,
        'p1_minus_rmed': p1 - rmed,
        'p1_div_q99': p1 / (np.maximum(q99, 0.1)),
    }

def spectral_whiten(img, alpha=0.5, eps_rel=0.05, rmin=0.0, rmax=1.0):
    """Spectrally whiten a preprocessed image in Fourier domain."""
    h, w = img.shape
    F = np.fft.rfft2(img)
    mag = np.abs(F)
    eps = eps_rel * float(mag.max() + 1e-9)
    W = 1.0 / (np.power(mag, alpha) + eps)
    # Optional radial frequency band mask (normalized freq 0..0.5)
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.rfftfreq(w)[None, :]
    rad = np.sqrt(fy * fy + fx * fx)
    if rmin > 0:
        W = W * (rad >= rmin)
    if rmax < 1.0:
        W = W * (rad <= rmax)
    W[0, 0] = 0.0
    out = np.fft.irfft2(F * W, (h, w))
    out = (out - out.mean()) / (out.std() + 1e-9)
    return out.astype(np.float64)

def align_and_average_frames(fr_list, pre_fn):
    """Align preprocessed frames to the strongest frame (pure translation) and average."""
    imgs = [pre_fn(f, b) for f, b in fr_list]
    if len(imgs) == 1:
        return imgs[0]
    ref_idx = max(range(len(fr_list)), key=lambda i: B.strength(*fr_list[i]))
    ref = imgs[ref_idx].astype(np.float32)
    h, w = ref.shape
    H, W = 1 << (2 * h - 1).bit_length(), 1 << (2 * w - 1).bit_length()
    Fref = np.fft.rfft2(ref, (H, W))
    acc = ref.copy()
    cnt = np.ones((h, w), np.float32)
    for i, im in enumerate(imgs):
        if i == ref_idx:
            continue
        im32 = im.astype(np.float32)
        cc = np.fft.irfft2(Fref * np.conj(np.fft.rfft2(im32, (H, W))), (H, W))
        # Restrict shift to +-6 px half-res (a held press moves at most a few pixels)
        best_v, bdy, bdx = -1e9, 0, 0
        for dy in range(-6, 7):
            for dx in range(-6, 7):
                v = cc[dy % H, dx % W]
                if v > best_v:
                    best_v, bdy, bdx = v, dy, dx
        # Shift im32 by (bdy, bdx) to match ref
        M = np.float32([[1, 0, bdx], [0, 1, bdy]])
        shifted = cv2.warpAffine(im32, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=np.nan)
        m = ~np.isnan(shifted)
        acc[m] += shifted[m]
        cnt[m] += 1.0
    avg = acc / cnt
    avg = (avg - avg.mean()) / (avg.std() + 1e-9)
    return avg.astype(np.float64)

def report_metrics(name, l3_res, c1_gen, c1_imp, scale_for_margin=True):
    """l3_res: list of (kind, lab, ts, score)."""
    imp40 = np.array([s for k, _, _, s in l3_res if k == 'imp'])
    imp42 = np.array([s for k, _, t, s in l3_res if k == 'imp' or t in B.SLIPS])
    acc39 = np.array([s for k, w, _, s in l3_res if k == 'gen' and w is not None and w >= 0])
    acc37 = np.array([s for k, w, t, s in l3_res if k == 'gen' and w is not None and w >= 0 and t not in B.SLIPS])
    rej30 = np.array([s for k, w, _, s in l3_res if k == 'gen' and w == -1])
    # 0-FAR threshold = imp42.max() + 0.02 (or +2% of dynamic range if score is not in [0,1]!)
    # To make non-[0,1] scores (like PSR) 100% fair and comparable, report BOTH:
    # (a) exact 0-FAR threshold (imp_max + eps, i.e., TAR strictly > imp_max)
    # (b) margin threshold: imp_max + 0.02 (for [0,1]-scaled scores) or imp_max + 0.02*(acc_med - imp_med)/0.30
    rng = max(float(np.median(acc37) - np.median(imp42)), 1e-6)
    margin = 0.02 if (not scale_for_margin or imp42.max() <= 1.0) else 0.02 * (rng / 0.30)
    t_strict = float(imp42.max()) + 1e-9
    t_m = float(imp42.max()) + margin
    tar37_m = (acc37 >= t_m).mean()
    tar39_m = (acc39 >= t_m).mean()
    tar37_s = (acc37 > t_strict).mean()
    rej_m = (rej30 >= t_m).mean()
    # Equal-TAR impostor max: threshold where acc37 achieves 78.4% (29/37 -> 9th lowest acc37)
    s_acc37 = np.sort(acc37)
    thr_eq = s_acc37[len(s_acc37) - 29]  # 29/37 = 78.4%
    # Separation (imp_max relative to thr_eq)
    gap_eq = thr_eq - imp42.max()
    # collect1
    c1_imp_nb = c1_imp[1:]
    c1_tm = float(c1_imp_nb.max()) + margin
    c1_tar = (c1_gen >= c1_tm).mean()
    c1_gap = float(np.median(c1_gen) - c1_imp_nb.max())
    print(f"{name:18s} | L3 imp42={imp42.max():6.3f} (40:{imp40.max():6.3f}) thr={t_m:6.3f} acc37={tar37_m:5.1%}({int((acc37>=t_m).sum()):2d}/37) [>max:{tar37_s:5.1%}] acc39={tar39_m:5.1%} rej={rej_m:4.1%} gap@78%={gap_eq:+6.3f} | C1 imp={c1_imp_nb.max():6.3f} tar={c1_tar:5.1%}({int((c1_gen>=c1_tm).sum()):2d}/20) gap={c1_gap:+6.3f}")

def main():
    gal_raw, st7, probes = B.load_live3_raw()
    c1 = B.load_collect1_raw()
    g6 = [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[6]]
    g8 = [B.pre_cur(*max(fr, key=lambda x: B.strength(*x))) for fr in gal_raw[8]]
    g7 = st7
    geom = build_geom32(*g6[0].shape)

    # --- Experiment 1: Surface statistics (PSR, sidelobe suppression, rot contrast) ---
    print("\n=== EXP 1: Surface statistics on existing v3 NCC surface ===")
    t0 = time.time()
    G32 = {6: pack_gallery32(g6, geom), 7: pack_gallery32(g7, geom), 8: pack_gallery32(g8, geom)}
    keys = ['cur', 'psr_only', 'p1_plus_003psr', 'p1_minus_05sl', 'p1_minus_08sl',
            'p1_minus_10sl', 'p1_minus_q99', 'p1_minus_q98', 'p1_minus_05rmed', 'p1_minus_rmed', 'p1_div_q99']
    l3_by = {k: [] for k in keys}
    for kind, lab, ts, fr in probes:
        P = [prep_probe32(B.pre_cur(*fr[k]), geom) for k in B.VF]
        best_k = {k: -1e9 for k in keys}
        for p in P:
            for f in (6, 7, 8):
                st = score_surface_stats(p, G32[f], geom)
                for k in keys:
                    v = float(st[k].max())
                    if v > best_k[k]:
                        best_k[k] = v
        for k in keys:
            l3_by[k].append((kind, lab, ts, best_k[k]))
    # collect1
    g_c1 = [B.pre_cur(*frs[-1]) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    b_c1 = [B.pre_cur(*frs[-1]) for _, frs in c1['B_other']]
    Gc1 = pack_gallery32(g_c1, geom)
    c1_gen = {k: [] for k in keys}
    c1_imp = {k: [] for k in keys}
    for i, img in enumerate(g_c1):
        st = score_surface_stats(prep_probe32(img, geom), Gc1, geom)
        for k in keys:
            arr = st[k].copy(); arr[i] = -1e9
            c1_gen[k].append(float(arr.max()))
    for img in b_c1:
        st = score_surface_stats(prep_probe32(img, geom), Gc1, geom)
        for k in keys:
            c1_imp[k].append(float(st[k].max()))
    print(f"(computed in {time.time()-t0:.1f}s)")
    for k in keys:
        report_metrics(k, l3_by[k], np.array(c1_gen[k]), np.array(c1_imp[k]), scale_for_margin=(k in ('psr_only', 'p1_div_q99')))

    # --- Experiment 2: Spectral whitening (BLPOC-style) directly on v3 images ---
    print("\n=== EXP 2: Spectral whitening on v3 images + masked FFT NCC ===")
    w_cfgs = [
        ('whiten_a03', dict(alpha=0.3, eps_rel=0.05, rmin=0.0, rmax=1.0)),
        ('whiten_a05', dict(alpha=0.5, eps_rel=0.05, rmin=0.0, rmax=1.0)),
        ('whiten_a07', dict(alpha=0.7, eps_rel=0.05, rmin=0.0, rmax=1.0)),
        ('whiten_a10', dict(alpha=1.0, eps_rel=0.05, rmin=0.0, rmax=1.0)),
        ('whiten_a05_bp', dict(alpha=0.5, eps_rel=0.05, rmin=0.06, rmax=0.40)),
        ('whiten_a08_bp', dict(alpha=0.8, eps_rel=0.05, rmin=0.06, rmax=0.40)),
        ('whiten_a10_bp', dict(alpha=1.0, eps_rel=0.05, rmin=0.06, rmax=0.38)),
    ]
    for name, cfg in w_cfgs:
        t0 = time.time()
        Gw = {
            6: pack_gallery32([spectral_whiten(x, **cfg) for x in g6], geom),
            7: pack_gallery32([spectral_whiten(x, **cfg) for x in g7], geom),
            8: pack_gallery32([spectral_whiten(x, **cfg) for x in g8], geom),
        }
        res = []
        for kind, lab, ts, fr in probes:
            P = [prep_probe32(spectral_whiten(B.pre_cur(*fr[k]), **cfg), geom) for k in B.VF]
            best = -1e9
            for p in P:
                for f in (6, 7, 8):
                    # fast plain max
                    fa, p_rots = p
                    for ri, r in enumerate(geom['rots']):
                        FG, Sb, Vb = Gw[f][ri]
                        sa, va = p_rots[ri]
                        sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                        v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                        m = float(v.max())
                        if m > best: best = m
            res.append((kind, lab, ts, best))
        # collect1
        gw_c1 = [spectral_whiten(x, **cfg) for x in g_c1]
        bw_c1 = [spectral_whiten(x, **cfg) for x in b_c1]
        Gwc1 = pack_gallery32(gw_c1, geom)
        cg, ci = [], []
        for i, img in enumerate(gw_c1):
            p = prep_probe32(img, geom)
            fa, p_rots = p
            sc = np.full(len(gw_c1), -1e9, np.float32)
            for ri, r in enumerate(geom['rots']):
                FG, Sb, Vb = Gwc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                sc = np.maximum(sc, v.max(axis=1))
            sc[i] = -1e9
            cg.append(float(sc.max()))
        for img in bw_c1:
            p = prep_probe32(img, geom)
            fa, p_rots = p
            best = -1e9
            for ri, r in enumerate(geom['rots']):
                FG, Sb, Vb = Gwc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                best = max(best, float(v.max()))
            ci.append(best)
        report_metrics(name, res, np.array(cg), np.array(ci), scale_for_margin=False)

    # --- Experiment 3: Multi-frame probe fusion (align+average, all 10 frames) ---
    print("\n=== EXP 3: Multi-frame probe fusion (against v3 gallery) ===")
    mf_modes = ['mf_align_avg5', 'mf_align_avg10', 'mf_top5_avg', 'mf_avg10_or_best', 'mf_all10_max']
    mf_res = {m: [] for m in mf_modes}
    def fast_max(p_img, Gdict):
        p = prep_probe32(p_img, geom)
        fa, p_rots = p
        best = -1e9
        for f in (6, 7, 8):
            for ri, r in enumerate(geom['rots']):
                FG, Sb, Vb = Gdict[f][ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                m = float(v.max())
                if m > best: best = m
        return best

    for kind, lab, ts, fr in probes:
        fr5 = [fr[k] for k in B.VF]
        fr_top5 = sorted(fr, key=lambda x: B.strength(*x), reverse=True)[:5]
        avg5 = align_and_average_frames(fr5, B.pre_cur)
        avg10 = align_and_average_frames(fr, B.pre_cur)
        avg_top5 = align_and_average_frames(fr_top5, B.pre_cur)
        best_fr = max(fr, key=lambda x: B.strength(*x))
        s_avg5 = fast_max(avg5, G32)
        s_avg10 = fast_max(avg10, G32)
        s_top5 = fast_max(avg_top5, G32)
        s_best1 = fast_max(B.pre_cur(*best_fr), G32)
        s_all10 = max(fast_max(B.pre_cur(*x), G32) for x in fr)
        mf_res['mf_align_avg5'].append((kind, lab, ts, s_avg5))
        mf_res['mf_align_avg10'].append((kind, lab, ts, s_avg10))
        mf_res['mf_top5_avg'].append((kind, lab, ts, s_top5))
        mf_res['mf_avg10_or_best'].append((kind, lab, ts, max(s_avg10, s_best1)))
        mf_res['mf_all10_max'].append((kind, lab, ts, s_all10))
    # For collect1, multi-frame avg across available frames of each press!
    g_c1_avg = [align_and_average_frames(frs, B.pre_cur) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    b_c1_avg = [align_and_average_frames(frs, B.pre_cur) for _, frs in c1['B_other']]
    cg_avg, ci_avg = [], []
    for i, img in enumerate(g_c1_avg):
        p = prep_probe32(img, geom); fa, p_rots = p
        sc = np.full(len(g_c1), -1e9, np.float32)
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
            v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
            sc = np.maximum(sc, v.max(axis=1))
        sc[i] = -1e9; cg_avg.append(float(sc.max()))
    for img in b_c1_avg:
        p = prep_probe32(img, geom); fa, p_rots = p
        best = -1e9
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = Gc1[ri]; sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (geom['H'], geom['W'])).astype(np.float32)[:, r['ys'], r['xs']]
            v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
            best = max(best, float(v.max()))
        ci_avg.append(best)
    for m in mf_modes:
        report_metrics(m, mf_res[m], np.array(cg_avg), np.array(ci_avg), scale_for_margin=False)

    # --- Experiment 4: Finer / Wider Rotation Grid ---
    print("\n=== EXP 4: Finer & wider rotation grids ===")
    rot_cfgs = [
        ('rot_step25_15', tuple(np.arange(-15, 15.1, 2.5))),
        ('rot_step3_21',  tuple(np.arange(-21, 21.1, 3.0))),
        ('rot_step5_25',  tuple(np.arange(-25, 25.1, 5.0))),
    ]
    for name, angs in rot_cfgs:
        gr = build_geom32(*g6[0].shape, angles=angs)
        Gr = {6: pack_gallery32(g6, gr), 7: pack_gallery32(g7, gr), 8: pack_gallery32(g8, gr)}
        res = []
        for kind, lab, ts, fr in probes:
            P = [prep_probe32(B.pre_cur(*fr[k]), gr) for k in B.VF]
            best = -1e9
            for p in P:
                fa, p_rots = p
                for f in (6, 7, 8):
                    for ri, r in enumerate(gr['rots']):
                        FG, Sb, Vb = Gr[f][ri]; sa, va = p_rots[ri]
                        sab = np.fft.irfft2(fa[None, :, :] * FG, (gr['H'], gr['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                        v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                        m = float(v.max())
                        if m > best: best = m
            res.append((kind, lab, ts, best))
        Grc1 = pack_gallery32(g_c1, gr)
        cg, ci = [], []
        for i, img in enumerate(g_c1):
            fa, p_rots = prep_probe32(img, gr)
            sc = np.full(len(g_c1), -1e9, np.float32)
            for ri, r in enumerate(gr['rots']):
                FG, Sb, Vb = Grc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (gr['H'], gr['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                sc = np.maximum(sc, v.max(axis=1))
            sc[i] = -1e9; cg.append(float(sc.max()))
        for img in b_c1:
            fa, p_rots = prep_probe32(img, gr)
            best = -1e9
            for ri, r in enumerate(gr['rots']):
                FG, Sb, Vb = Grc1[ri]; sa, va = p_rots[ri]
                sab = np.fft.irfft2(fa[None, :, :] * FG, (gr['H'], gr['W'])).astype(np.float32)[:, r['ys'], r['xs']]
                v = (sab - sa[None, :] * Sb * r['inv_cnt32'][None, :]) / np.sqrt(va[None, :] * Vb + np.float32(1e-9))
                best = max(best, float(v.max()))
            ci.append(best)
        report_metrics(name, res, np.array(cg), np.array(ci), scale_for_margin=False)

if __name__ == '__main__':
    main()
