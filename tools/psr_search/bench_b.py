"""Fast, single-threaded vectorized benchmark for Section B candidates.
Strict hygiene:
- OMP_NUM_THREADS=1, cv2.setNumThreads(1), no multiprocessing.
- Reproduces live3 ({6,7,8} and {6,8}) and collect1 baselines exactly.
- Separates live3 (dev) from collect1 (held-out confirmation) and 152 impostors.
"""
import os
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import sys, time, json, glob, struct, re
import numpy as np
import cv2
cv2.setNumThreads(1)

RES = "/home/user/Data/Dev/egis0570-linux"
L3 = f"{RES}/datasets/live3"
C1 = f"{RES}/datasets/collect1"
H_RAW, W_RAW, B = 57, 114, 3
VF = (1, 3, 5, 7, 9)
SLIPS = {'1793418362769957', '1793418484292533'}

def rd_pgm(p):
    with open(p, 'rb') as f:
        f.readline()
        w, h = map(int, f.readline().split())
        f.readline()
        d = f.read()
    a = np.frombuffer(d, dtype='>u2').reshape(h, w).astype(np.float32)
    return a[:H_RAW], a[H_RAW:]

def strength(f, b):
    return float(np.maximum((f - b)[B:-B, B:-B], 0).sum())

def pre_cur(f, b, hp=3.0, lp=0.8, ln=4.0, ln_eps=1e-3, scale=0.5):
    x = (f - b)[B:-B, B:-B]
    x = x - cv2.GaussianBlur(x, (0, 0), hp)
    if lp > 0:
        x = cv2.GaussianBlur(x, (0, 0), lp)
    if ln > 0:
        x = x / (np.sqrt(cv2.GaussianBlur(x * x, (0, 0), ln)) + ln_eps * x.std())
    x = (x - x.mean()) / (x.std() + 1e-9)
    if scale != 1.0:
        x = cv2.resize(x, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    return x.astype(np.float64)

def load_live3_raw():
    L = json.load(open(f"{L3}/labels.json"))
    D = f"{L3}/egisdump"
    def frames(t, kind, d=D):
        out = []
        for k in range(10):
            p = f"{d}/{t}_{kind}_f{k:02d}_raw.pgm"
            if os.path.exists(p):
                out.append(rd_pgm(p))
        return out
    # Stored templates for finger 7
    d7 = open(f"{L3}/prints/7", 'rb').read()
    st7 = []
    for m in re.finditer(re.escape(struct.pack('<I', 0x45543032)), d7):
        i = m.start()
        _, v, w, h, _, sc, q = struct.unpack('<IHHHHff', d7[i:i+20])
        st7.append(np.frombuffer(d7[i+20:i+20+w*h*2], '<i2').reshape(h, w).astype(np.float64) / q)
    gal_raw = {
        6: [frames(t, 'e') for t in L['gallery']['enrB']],
        8: [frames(t, 'e') for t in L['gallery']['enrA']],
    }
    probes = []
    for p in L['probes']:
        fr = frames(p['ts'], 'v', D)
        if len(fr) < 10:
            continue
        t, w = p['ts'], p['winner']
        probes.append(('gen', w, t, fr))
    for lab, tss in L['impostor'].items():
        for t in tss:
            fr = frames(t, 'v', f"{L3}/impostor/{lab}")
            if len(fr) < 10:
                continue
            probes.append(('imp', lab, t, fr))
    return gal_raw, st7, probes

def load_collect1_raw():
    # Each press has multiple *_raw.pgm; production replay uses sorted[-1],
    # and we also keep all frames for multi-frame tests!
    data = {}
    for lab in ('A_same', 'A_move', 'B_other'):
        items = []
        ldir = f"{C1}/{lab}"
        for p in sorted(os.listdir(ldir), key=lambda x: int(x)):
            pdir = f"{ldir}/{p}"
            if not os.path.isdir(pdir):
                continue
            pgms = sorted(glob.glob(f"{pdir}/*_raw.pgm"))
            frs = [rd_pgm(x) for x in pgms]
            items.append((int(p), frs))
        data[lab] = items
    return data

# Vectorized FFT masked NCC geometry
def build_geom(h, w, angles=(-15, -10, -5, 0, 5, 10, 15), min_overlap=0.5):
    H = 1 << (2 * h - 1).bit_length()
    W = 1 << (2 * w - 1).bit_length()
    need = min_overlap * h * w
    max_dy, max_dx = h // 2, w // 2
    ones = np.ones((h, w), np.float32)
    rots = []
    for ang in angles:
        M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
        mr = cv2.warpAffine(ones, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=np.nan)
        mask = (~np.isnan(mr)).astype(np.float64)
        FM = np.fft.rfft2(mask, (H, W))
        cnt_map = np.round(np.fft.irfft2(np.fft.rfft2(np.ones((h, w)), (H, W)) * np.conj(FM), (H, W)))
        # valid shifts
        ys, xs, inv_cnts, dys, dxs = [], [], [], [], []
        for dy in range(-max_dy, max_dy + 1):
            iy = dy % H
            hh = h - abs(dy)
            for dx in range(-max_dx, max_dx + 1):
                if hh * (w - abs(dx)) < need:
                    continue
                ix = dx % W
                c = cnt_map[iy, ix]
                if c < need:
                    continue
                ys.append(iy); xs.append(ix); inv_cnts.append(1.0 / c)
                dys.append(dy); dxs.append(dx)
        rots.append(dict(
            angle=ang, mask=mask, FM=FM,
            ys=np.array(ys, np.int32), xs=np.array(xs, np.int32),
            inv_cnt=np.array(inv_cnts, np.float64),
            dys=np.array(dys, np.int32), dxs=np.array(dxs, np.int32),
        ))
    return dict(h=h, w=w, H=H, W=W, angles=angles, rots=rots)

def pack_gallery(imgs, geom):
    """Precompute batched gallery spectra for a list of (h, w) images."""
    n = len(imgs)
    h, w, H, W = geom['h'], geom['w'], geom['H'], geom['W']
    W2 = W // 2 + 1
    per_rot = []
    F1 = np.fft.rfft2(np.ones((h, w), np.float64), (H, W))
    for r in geom['rots']:
        M = cv2.getRotationMatrix2D((w / 2, h / 2), r['angle'], 1.0)
        FG = np.empty((n, H, W2), np.complex128)
        Sbs = np.empty((n, len(r['ys'])), np.float64)
        Vbs = np.empty((n, len(r['ys'])), np.float64)
        for i, img in enumerate(imgs):
            br = cv2.warpAffine(img.astype(np.float32), M, (w, h),
                                flags=cv2.INTER_LINEAR, borderValue=np.nan).astype(np.float64)
            bz = np.where(np.isnan(br), 0.0, br)
            fb = np.fft.rfft2(bz, (H, W))
            fb2 = np.fft.rfft2(bz * bz, (H, W))
            FG[i] = np.conj(fb)
            sb = np.fft.irfft2(F1 * np.conj(fb), (H, W))[r['ys'], r['xs']]
            sbb = np.fft.irfft2(F1 * np.conj(fb2), (H, W))[r['ys'], r['xs']]
            Sbs[i] = sb
            Vbs[i] = np.maximum(sbb - sb * sb * r['inv_cnt'], 0.0)
        per_rot.append((FG, Sbs, Vbs))
    return per_rot

def prep_probe(img, geom):
    H, W = geom['H'], geom['W']
    fa = np.fft.rfft2(img, (H, W))
    fa2 = np.fft.rfft2(img * img, (H, W))
    per_rot = []
    for r in geom['rots']:
        sa = np.fft.irfft2(fa * np.conj(r['FM']), (H, W))[r['ys'], r['xs']]
        saa = np.fft.irfft2(fa2 * np.conj(r['FM']), (H, W))[r['ys'], r['xs']]
        va = np.maximum(saa - sa * sa * r['inv_cnt'], 0.0)
        per_rot.append((sa, va))
    return fa, per_rot

def ncc_probe_vs_gallery(probe_prepped, gal_packed, geom, mode='max', **kw):
    """Returns per-gallery-sample score vector of length N_gal."""
    fa, p_rots = probe_prepped
    H, W = geom['H'], geom['W']
    n_gal = gal_packed[0][0].shape[0]
    best = np.full(n_gal, -1.0, np.float64)
    if mode == 'max':
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = gal_packed[ri]
            sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W))[:, r['ys'], r['xs']]
            cov = sab - sa[None, :] * Sb * r['inv_cnt'][None, :]
            v = cov / np.sqrt(va[None, :] * Vb + 1e-9)
            rmax = v.max(axis=1)
            best = np.maximum(best, rmax)
        return best
    elif mode in ('psr', 'sidelobe', 'peak_z'):
        # Collect full correlation values across all rotations & shifts per sample
        all_v = []
        all_dy = []
        all_dx = []
        all_ri = []
        for ri, r in enumerate(geom['rots']):
            FG, Sb, Vb = gal_packed[ri]
            sa, va = p_rots[ri]
            sab = np.fft.irfft2(fa[None, :, :] * FG, (H, W))[:, r['ys'], r['xs']]
            cov = sab - sa[None, :] * Sb * r['inv_cnt'][None, :]
            v = cov / np.sqrt(va[None, :] * Vb + 1e-9)
            all_v.append(v)
            all_dy.append(r['dys'])
            all_dx.append(r['dxs'])
            all_ri.append(np.full(len(r['dys']), ri, np.int32))
        V = np.concatenate(all_v, axis=1)  # (n_gal, total_shifts)
        DY = np.concatenate(all_dy)
        DX = np.concatenate(all_dx)
        RI = np.concatenate(all_ri)
        idx = np.argmax(V, axis=1)
        p1 = V[np.arange(n_gal), idx]
        if mode == 'psr':
            mu = V.mean(axis=1)
            sd = V.std(axis=1) + 1e-9
            lam = kw.get('lam', 0.05)
            return p1 + lam * ((p1 - mu) / sd)
        elif mode == 'peak_z':
            mu = V.mean(axis=1)
            sd = V.std(axis=1) + 1e-9
            return (p1 - mu) / sd
        elif mode == 'sidelobe':
            # Exclude ball of radius r_excl around (dy0, dx0) in the SAME rotation
            r_excl = kw.get('r_excl', 2.0)
            r_outer = kw.get('r_outer', 8.0)
            lam = kw.get('lam', 0.5)
            out = np.empty(n_gal, np.float64)
            for i in range(n_gal):
                j = idx[i]
                same_rot = (RI == RI[j])
                dist2 = (DY - DY[j])**2 + (DX - DX[j])**2
                ann = same_rot & (dist2 >= r_excl**2) & (dist2 <= r_outer**2)
                s2 = V[i, ann].max() if ann.any() else 0.0
                out[i] = p1[i] - lam * s2
            return out
    raise ValueError(mode)

if __name__ == '__main__':
    t0 = time.time()
    gal_raw, st7, probes = load_live3_raw()
    c1 = load_collect1_raw()
    print(f"Loaded raw data in {time.time()-t0:.2f}s")

    t1 = time.time()
    g6 = [pre_cur(*max(fr, key=lambda x: strength(*x))) for fr in gal_raw[6]]
    g8 = [pre_cur(*max(fr, key=lambda x: strength(*x))) for fr in gal_raw[8]]
    g7 = st7
    geom = build_geom(*g6[0].shape)
    G = {6: pack_gallery(g6, geom), 7: pack_gallery(g7, geom), 8: pack_gallery(g8, geom)}
    imp40, imp42, acc39, acc37, rej30 = [], [], [], [], []
    acc27, imp41 = [], []
    for kind, lab, ts, fr in probes:
        P = [prep_probe(pre_cur(*fr[k]), geom) for k in VF]
        sc_all = {f: max(float(ncc_probe_vs_gallery(p, G[f], geom).max()) for p in P) for f in (6, 7, 8)}
        s3 = max(sc_all.values())
        s2 = max(sc_all[6], sc_all[8])
        if kind == 'imp':
            imp40.append(s3); imp42.append(s3); imp41.append(s2)
        else:
            if ts in SLIPS:
                imp42.append(s3)
                if lab != 1:
                    imp41.append(s2)
            if lab is not None and lab >= 0:
                acc39.append(s3)
                if ts not in SLIPS:
                    acc37.append(s3)
                    if lab != 1:
                        acc27.append(s2)
            elif lab == -1:
                rej30.append(s3)
    imp40, imp42, acc39, acc37, rej30 = map(np.array, (imp40, imp42, acc39, acc37, rej30))
    acc27, imp41 = map(np.array, (acc27, imp41))
    print(f"Vectorized live3 cur took {time.time()-t1:.2f}s!")
    print(f"  3-finger (all): imp40 max={imp40.max():.4f} | acc39 @0.49={(acc39>=0.49).mean():.1%} ({(acc39>=0.49).sum()}/39) | acc37(noslip) @0.49={(acc37>=0.49).mean():.1%} ({(acc37>=0.49).sum()}/37) | rej30 @0.49={(rej30>=0.49).mean():.1%}")
    print(f"  2-finger (6,8): imp41 max={imp41.max():.4f} | acc27 @0.49={(acc27>=0.49).mean():.1%} ({(acc27>=0.49).sum()}/27)")

    # collect1 LOO
    t2 = time.time()
    g_c1 = [pre_cur(*frs[-1]) for lab in ('A_same', 'A_move') for _, frs in c1[lab]]
    b_c1 = [pre_cur(*frs[-1]) for _, frs in c1['B_other']]
    G_c1 = pack_gallery(g_c1, geom)
    gen_c1 = []
    for i, img in enumerate(g_c1):
        sc = ncc_probe_vs_gallery(prep_probe(img, geom), G_c1, geom)
        sc[i] = -1.0
        gen_c1.append(sc.max())
    imp_c1 = [ncc_probe_vs_gallery(prep_probe(img, geom), G_c1, geom).max() for img in b_c1]
    gen_c1, imp_c1 = np.array(gen_c1), np.array(imp_c1)
    print(f"Vectorized collect1 took {time.time()-t2:.2f}s!")
    print(f"  collect1: gen med={np.median(gen_c1):.3f} min={gen_c1.min():.3f} @0.49={(gen_c1>=0.49).sum()}/20 ({(gen_c1>=0.49).mean():.0%}) | imp(excl B1) max={imp_c1[1:].max():.4f} | @imp+.02({imp_c1[1:].max()+0.02:.3f}): {(gen_c1>=imp_c1[1:].max()+0.02).sum()}/20")
