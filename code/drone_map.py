"""Builds the 3D map of one spot from its recordings. The dashboard runs this by itself
after a flight, with the Python in the mapper folder:  python drone_map.py maps/spot1

It keeps what it has already worked out, so each new flight only adds to the map.
The size is not in real feet, and long shapes may look stretched until the camera
has been calibrated.
"""
import base64
import json
import os
import shutil
import sys

import cv2
import numpy as np
import pycolmap
from scipy.spatial import Delaunay, cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = sys.argv[1]
IM, DB, OUT = (os.path.join(FOLDER, n) for n in ("pictures", "work.db", "models"))
PER_FLIGHT, PER_WALK, MOST = 50, 160, 450       # pictures used
THREADS = max(1, (os.cpu_count() or 2) - 1)
FOCAL = 1080.0


def say(text):
    with open(os.path.join(FOLDER, "say.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    print(text, flush=True)


def frames(path):
    with open(path, "rb") as f:
        b = f.read()
    out, i = [], 0
    while (s := b.find(b"\xff\xd8\xff", i)) >= 0:
        e = b.find(b"\xff\xd9", s)
        if e < 0:
            break
        out.append(b[s:e + 2])
        i = e + 2
    return out


def useful(path, count):
    """Which part of the recording to use, and whether it was a flight. Takeoff, landing and crashes are left out."""
    times, up, end = [], None, None
    try:
        with open(path.replace("video_", "data_").replace(".mjpeg", ".jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    t, kind, value = json.loads(line)
                except ValueError:
                    continue
                if kind == "picture":
                    times.append(t)
                elif kind == "sent" and up is None and value[:2] == "66" and value[15:17] == "01":
                    up = t
                elif kind in ("land", "cut") and end is None and up is not None:
                    end = t - (0.9 if any(w in str(value) for w in ("Crash", "lost track", "Not moving")) else 0)
    except (OSError, UnicodeDecodeError):
        pass
    times = times[:count]
    if up is None or not times:
        return 0, count, False
    t = np.array(times)
    return int(np.searchsorted(t, up + 2.3)), int(np.searchsorted(t, end if end else t[-1])), True


def pick(path):
    """Save the sharpest pictures, spread evenly along the recording."""
    tag = os.path.basename(path)[6:-6]
    if any(n.startswith(tag) for n in os.listdir(IM)) or not os.path.isfile(path) or not path.endswith(".mjpeg"):
        return 0
    F = frames(path)
    a, b, flight = useful(path, len(F))
    most = PER_FLIGHT if flight else PER_WALK
    step, saved = max(4, (b - a) // most), 0
    for i in range(a, b - step + 1, step):
        best, at = 18.0, None                   # under 18 is too blurry to use
        for j in range(i, i + step, max(1, step // 6)):
            g = cv2.imdecode(np.frombuffer(F[j], np.uint8), cv2.IMREAD_GRAYSCALE)
            sharp = cv2.Laplacian(g, cv2.CV_64F).var() if g is not None and g.shape == (480, 640) else 0
            if sharp > best:
                best, at = sharp, j
        if at is not None:
            with open(os.path.join(IM, f"{tag}_{at:05d}.jpg"), "wb") as f:
                f.write(F[at])
            saved += 1
    return saved


def solve():
    focal, measured = FOCAL, False
    try:
        with open(os.path.join("settings", "camera.json")) as f:
            focal, measured = float(json.load(f)["focal"]), True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    r = pycolmap.ImageReaderOptions()
    r.camera_model, r.camera_params = "SIMPLE_RADIAL", f"{focal},320,240,0"
    x = pycolmap.FeatureExtractionOptions()
    x.num_threads = THREADS
    pycolmap.extract_features(DB, IM, camera_mode=pycolmap.CameraMode.SINGLE, reader_options=r, extraction_options=x)
    m = pycolmap.FeatureMatchingOptions()
    m.num_threads = THREADS
    say("Comparing pictures...")
    pycolmap.match_exhaustive(DB, matching_options=m)
    say("Working out the 3D shape...")
    shutil.rmtree(OUT, True)
    os.makedirs(OUT)
    o = pycolmap.IncrementalPipelineOptions()
    o.num_threads, o.min_model_size, o.ba_refine_focal_length = THREADS, 8, not measured
    models = pycolmap.incremental_mapping(DB, IM, OUT, o)
    return sorted((b for b in models.values() if b.num_reg_images() >= 8), key=lambda b: -b.num_reg_images())[:4]


def surface(b):
    """Fill in the walls: join nearby 3D dots into triangles and paint them from the pictures."""
    F, _, _, bend = list(b.cameras.values())[0].params
    I = sorted(b.images.values(), key=lambda q: q.name)
    C = np.array([q.projection_center() for q in I])
    R = [q.cam_from_world().rotation.matrix() for q in I]
    up = -np.mean([m[1] for m in R], 0)
    up /= np.linalg.norm(up)
    ahead = R[0][2] - up * (R[0][2] @ up)
    ahead /= np.linalg.norm(ahead)
    M = np.stack([np.cross(ahead, up), up, ahead])
    lean = np.arctan(0.18)                      # the camera sits tipped by this much
    tip = np.array([[1, 0, 0], [0, np.cos(lean), -np.sin(lean)], [0, np.sin(lean), np.cos(lean)]])
    flat = np.degrees(np.arccos(np.clip([m[2] @ ahead for m in R], -1, 1))).max()
    M = tip @ M if flat < 60 else M             # after a wide turn the average is already level
    good = {k for k, p in b.points3D.items() if p.error < 1.6 and p.track.length() >= 3}
    counts = [sum(p.has_point3D() and p.point3D_id in good for p in q.points2D) for q in I]
    gap = np.median(np.linalg.norm(np.diff(C, axis=0), axis=1)) if len(C) > 1 else 1.0
    keep, P, Q = [], [], []
    for j in np.argsort(counts)[::-1]:
        if counts[j] < 40 or len(keep) >= 90:
            break
        if any(np.linalg.norm(C[j] - C[k]) < 2 * gap and R[j][2] @ R[k][2] > 0.985 for k in keep):
            continue
        keep.append(j)
        g = [p for p in I[j].points2D if p.has_point3D() and p.point3D_id in good]
        uv = np.array([p.xy for p in g])
        z = (np.array([b.points3D[p.point3D_id].xyz for p in g]) - C[j]) @ R[j][2]
        pic = cv2.imread(os.path.join(IM, I[j].name))
        try:
            T = Delaunay(uv)
        except Exception:
            continue
        S, zs = T.simplices, z[T.simplices]
        wide = np.max([np.linalg.norm(uv[S[:, k]] - uv[S[:, (k + 1) % 3]], axis=1) for k in range(3)], 0)
        ok = (zs.min(1) > 0) & (zs.max(1) < 1.35 * np.maximum(zs.min(1), 1e-6)) & (wide < 230)
        gx, gy = np.meshgrid(np.arange(4, 640, 6), np.arange(4, 480, 6))
        G = np.stack([gx.ravel(), gy.ravel()], 1).astype(float)
        t = T.find_simplex(G)
        m = t >= 0
        m[m] = ok[t[m]]
        if not m.any():
            continue
        G, t = G[m], t[m]
        B = T.transform[t]
        w = np.einsum("nij,nj->ni", B[:, :2], G - B[:, 2])
        w = np.c_[w, 1 - w.sum(1)]
        d = 1 / (w / z[S[t]]).sum(1)
        x = (G - [320, 240]) / F
        x = x / (1 + bend * (x ** 2).sum(1))[:, None]
        P.append(np.c_[x, np.ones(len(x))] * d[:, None] @ R[j] + C[j])
        Q.append(pic[G[:, 1].astype(int), G[:, 0].astype(int)][:, ::-1])
    if not P:
        return None
    o = np.median(C, 0)
    P, Q, C = (np.vstack(P) - o) @ M.T, np.vstack(Q).astype(float), (C - o) @ M.T
    lo, hi = np.percentile(P, [1, 99], 0)
    m = ((P >= lo) & (P <= hi)).all(1)
    P, Q = P[m], Q[m]
    size = float((hi - lo).max())
    _, inv = np.unique(np.floor(P / size * 420).astype(int), axis=0, return_inverse=True)
    inv = inv.ravel()
    n = np.bincount(inv)
    P = np.stack([np.bincount(inv, P[:, k]) / n for k in range(3)], 1)
    Q = np.stack([np.bincount(inv, Q[:, k]) / n for k in range(3)], 1)
    r = np.random.default_rng(0).permutation(len(P))[:60000]
    P, Q = P[r], Q[r]
    middle, s = (lo + hi) / 2, 2 / size
    P, C = (P - middle) * s, (C - middle) * s
    paths = {}
    for q, c in zip(I, C):
        paths.setdefault(q.name.rsplit("_", 1)[0], []).append(np.round(c, 3).tolist())
    near = cKDTree(C).query(P)[0]
    rank = 1 - np.argsort(np.argsort(near)) / max(1, len(near))
    ramp = np.array([[40, 60, 200], [30, 190, 230], [80, 220, 90], [250, 220, 60], [240, 50, 40]], float)
    l = np.minimum((rank * 4).astype(int), 3)
    heat = ramp[l] + (ramp[l + 1] - ramp[l]) * (rank * 4 - l)[:, None]
    pack = lambda a: base64.b64encode(a.tobytes()).decode()
    return {"p": pack((P.clip(-3.2, 3.2) * 10000).astype("<i2")), "c": pack((Q * 1.35 + 14).clip(0, 255).astype(np.uint8)),
            "h": pack(heat.clip(0, 255).astype(np.uint8)), "f": [v for v in paths.values() if len(v) > 1],
            "e": np.round(C[0], 3).tolist(), "n": len(I)}


def main():
    with open(os.path.join(FOLDER, "jobs.json"), encoding="utf-8") as f:
        job = json.load(f)
    os.makedirs(IM, exist_ok=True)
    say("Picking the clearest pictures...")
    for v in job["videos"]:
        if len(os.listdir(IM)) < MOST:
            pick(v)
    total = len(os.listdir(IM))
    if total < 12:
        return say(f"Only {total} clear pictures so far. It needs another flight or more light before there is a map.")
    say(f"Studying {total} pictures...")
    parts = [p for p in map(surface, solve()) if p]
    if not parts:
        return say(f"{total} pictures, but they don't connect into a shape yet. More light and another flight will help.")
    with open(os.path.join(HERE, "drone_map_page.html"), encoding="utf-8") as f:
        page = f.read()
    name = json.dumps(job["name"]).replace("<", "\\u003c")
    with open(os.path.join(FOLDER, "map.new"), "w", encoding="utf-8") as f:
        f.write(page.replace("__NAME__", name).replace("__D__", json.dumps(parts, separators=(",", ":"))))
    os.replace(os.path.join(FOLDER, "map.new"), os.path.join(FOLDER, "map.html"))
    used = sum(p["n"] for p in parts)
    pieces = "one piece" if len(parts) == 1 else f"{len(parts)} pieces that don't connect yet"
    say(f"3D map updated: {used} of {total} pictures fit, in {pieces}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        say(f"The map maker hit a problem: {e}")
        raise
