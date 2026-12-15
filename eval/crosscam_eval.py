"""M3 + M7 on WILDTRACK: floor error in cm, and cross-camera counts against ground truth.

  .venv/bin/python -m eval.crosscam_eval floor               # M3: pixel -> floor error per camera, coverage plot
  .venv/bin/python -m eval.crosscam_eval detect --imgsz 1280 # run YOLO11n on all 2,800 frames once (cached)
  .venv/bin/python -m eval.crosscam_eval run                 # every input level x setting -> results/m7-wildtrack/

Input levels (to tell where errors come from):
  oracle  ground-truth boxes and ground-truth IDs per camera: only the cross-camera step can be wrong
  gtbox   ground-truth boxes, our tracker: adds tracking errors (ID switches, fragments)
  yolo    YOLO11n + our tracker: the real pipeline
Settings:
  overlap   all 7 cameras, as recorded (each person is seen by 4.3 cameras on average)
  gaps      each camera only "sees" its own strip of floor, with empty bands between strips, so people vanish
            and reappear; matched by place/time only ("spatial") or also by appearance ("reid")
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from eval import wildtrack as wt
from pipeline.crosscam import CrossCamMatcher, FloorTracker
from pipeline.floor import FloorMap, feet

OUT = Path(__file__).resolve().parent.parent / "results" / "m7-wildtrack"
CACHE = wt.DATA / "cache"
W, H = wt.IMG_WH
EDGE = 3                     # px: a box this close to the bottom edge has its feet out of frame
MIN_POINTS = 2               # a track or group needs 2 floor points (1 s) to be counted, as a person
SPLIT_T = 100.0              # thresholds were tuned on t < 100 s; the report also shows t >= 100 s alone
# Scored floor: the annotated area shrunk by 1 m on every side, for ground truth and predictions alike. The
# annotators labelled people on the grid only; someone standing just outside it, seen by a far camera (up to a metre
# of floor error there), projects inside and would be scored as a phantom. The matcher itself sees everything.
MARGIN = 1.0
SCORED = (wt.AREA[0] + MARGIN, wt.AREA[1] - MARGIN, wt.AREA[2] + MARGIN, wt.AREA[3] - MARGIN)


def scored(x, y) -> bool:
    return SCORED[0] <= x <= SCORED[1] and SCORED[2] <= y <= SCORED[3]


# ---------------------------------------------------------------- inputs
def clip_box(b):
    x1, y1, x2, y2 = b
    c = (max(0, x1), max(0, y1), min(W - 1, x2), min(H - 1, y2))
    full = max(1, (x2 - x1) * (y2 - y1))
    vis = max(0, c[2] - c[0]) * max(0, c[3] - c[1])
    return c, vis / full


def gt_detections(frames) -> dict:
    """GT boxes as a detector would see them: clipped to the image, dropped if mostly outside or tiny."""
    out = {}
    for f in frames:
        for cam in wt.CAMS:
            boxes, ids = [], []
            for p in f.people:
                if cam in p.boxes:
                    c, vis = clip_box(p.boxes[cam])
                    if vis >= 0.25 and c[3] - c[1] >= 20:
                        boxes.append(c)
                        ids.append(p.pid)
            out[(cam, f.fid)] = (np.array(boxes, float).reshape(-1, 4), np.full(len(boxes), 0.9), np.array(ids))
    return out


def yolo_detections(frames, imgsz: int) -> dict:
    path = CACHE / f"yolo11n_{imgsz}.npz"
    if not path.exists():
        raise SystemExit(f"no cached detections at {path}: run `-m eval.crosscam_eval detect --imgsz {imgsz}` first")
    z = np.load(path)
    out = {}
    for f in frames:
        for cam in wt.CAMS:
            a = z.get(f"{cam}_{f.fid}", np.zeros((0, 5)))
            out[(cam, f.fid)] = (a[:, :4], a[:, 4], None)
    return out


def detect(frames, imgsz: int):
    import cv2
    from pipeline.detector import PersonDetector
    det = PersonDetector(imgsz=imgsz)
    CACHE.mkdir(parents=True, exist_ok=True)
    res, t0 = {}, time.time()
    for i, f in enumerate(frames):
        imgs = [cv2.imread(str(wt.frame_path(c, f.fid))) for c in wt.CAMS]
        for c, d in zip(wt.CAMS, det(imgs)):
            res[f"{c}_{f.fid}"] = np.hstack([d.xyxy, d.confidence[:, None]]).astype(np.float32)
        if i % 50 == 0:
            print(f"  frame {i}/{len(frames)}  {time.time() - t0:.0f}s", flush=True)
    np.savez_compressed(CACHE / f"yolo11n_{imgsz}.npz", **res)
    print(f"cached {len(res)} camera-frames; detector timing {det.timing()}")


# ---------------------------------------------------------------- per-camera tracking
def local_tracks(frames, dets, fm: FloorMap, track: bool, zones: dict | None = None, tracker_kw: dict | None = None):
    """-> {cam: [(fid, lid, box, conf, xy or None)]}. Detections outside a camera's zone are removed *before*
    tracking in the gaps setting: the camera simply doesn't see there."""
    from pipeline.analytics import make_tracker
    import supervision as sv
    out = defaultdict(list)
    for cam in wt.CAMS:
        tracker = make_tracker(wt.FPS, **(tracker_kw or {})) if track else None
        for f in frames:
            boxes, conf, ids = dets[(cam, f.fid)]
            xy = fm.to_floor(cam, feet(boxes)) if len(boxes) else np.zeros((0, 2))
            keep = np.ones(len(boxes), bool)
            if zones is not None:
                keep = np.array([in_zone(zones[cam], p) for p in xy], bool) if len(boxes) else keep
            boxes, conf, xy = boxes[keep], conf[keep], xy[keep]
            if ids is not None:
                ids = ids[keep]
            if track:
                d = sv.Detections(xyxy=boxes.astype(np.float32), confidence=conf.astype(np.float32),
                                  class_id=np.zeros(len(boxes), int))
                t = tracker.update(d, timestamp=f.t)
                if t.tracker_id is None or not len(t):
                    continue
                t = t[t.tracker_id >= 0]
                tb, tc, tid = t.xyxy, t.confidence, t.tracker_id
                txy = fm.to_floor(cam, feet(tb)) if len(tb) else np.zeros((0, 2))
            else:
                tb, tc, tid, txy = boxes, conf, ids, xy
            for b, c, i, p in zip(tb, tc, tid, txy):
                ok = b[3] < H - EDGE and fm.in_area(p[None])[0]
                out[cam].append((f.fid, int(i), b, float(c if c is not None else 0.9), p if ok else None))
    return out


def in_zone(zone, p) -> bool:
    return zone is not None and not np.isnan(p).any() and zone[0] <= p[0] <= zone[1] and zone[2] <= p[1] <= zone[3]


# ---------------------------------------------------------------- appearance
def track_embeddings(tracks, reid, max_transit_s: float):
    """3 best crops per track -> one embedding. "Best": tall, confident, not overlapping anyone, not cut by the
    image edge. A track that is still young when its match is decided only has its first max_transit_s
    seconds to offer, so only those frames are used for it (no peeking into the future)."""
    import cv2
    want = {}                                   # (cam, lid) -> [(fid, box)]
    by_frame = defaultdict(list)
    for cam, rows in tracks.items():
        per_frame = defaultdict(list)
        for fid, lid, b, c, p in rows:
            per_frame[fid].append(b)
        per_track = defaultdict(list)
        for fid, lid, b, c, p in rows:
            per_track[lid].append((fid, b, c))
        for lid, items in per_track.items():
            f0 = items[0][0]
            scored = []
            for fid, b, c in items:
                if fid - f0 > max_transit_s * 10 or b[0] < 5 or b[1] < 5 or b[2] > W - 5 or b[3] > H - EDGE:
                    continue
                hgt = b[3] - b[1]
                if hgt < 60:
                    continue
                others = [o for o in per_frame[fid] if o is not b]
                occ = max([_iou(b, o) for o in others], default=0.0)
                scored.append((hgt * c * (1 - occ), fid, b))
            best = sorted(scored, key=lambda s: -s[0])[:3]
            want[(cam, lid)] = [(fid, b) for _, fid, b in best]
            for fid, b in want[(cam, lid)]:
                by_frame[(cam, fid)].append(((cam, lid), b))
    crops, owners = [], []
    for (cam, fid), items in sorted(by_frame.items()):
        img = cv2.imread(str(wt.frame_path(cam, fid)))
        for key, b in items:
            x1, y1, x2, y2 = [int(v) for v in b]
            crops.append(img[max(0, y1):y2, max(0, x1):x2])
            owners.append(key)
    embs = np.concatenate([reid.embed(crops[i:i + 64]) for i in range(0, len(crops), 64)]) if crops else np.zeros((0, 512))
    out = defaultdict(list)
    for k, e in zip(owners, embs):
        out[k].append(e)
    return {k: np.array(v) for k, v in out.items()}


def _iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    return inter / max(1e-9, (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


# ---------------------------------------------------------------- matching
def run_matcher(frames, tracks, matcher: CrossCamMatcher, embs=None, fm: FloorMap | None = None):
    """Feed the matcher in time order, as live. With fm, each point carries its sigma (how precise that camera
    is at that spot), as the live workers send it."""
    by_fid = defaultdict(list)
    for cam, rows in tracks.items():
        pts = [(fid, lid, p) for fid, lid, b, c, p in rows if p is not None]
        if not pts:
            continue
        sig = fm.sigma(cam, np.array([p for _, _, p in pts])) if fm is not None else np.full(len(pts), np.nan)
        for (fid, lid, p), s in zip(pts, sig):
            by_fid[fid].append((cam, lid, float(p[0]), float(p[1]), float(s)))
    seen = set()
    for f in frames:
        obs = by_fid.get(f.fid, [])
        matcher.step(f.t, obs)
        if embs is not None:
            for cam, lid, *_ in obs:
                if (cam, lid) not in seen:
                    seen.add((cam, lid))
                    matcher.set_embedding(cam, lid, embs.get((cam, lid)))
    matcher.finish()
    return matcher


# ---------------------------------------------------------------- scoring
def visible_in_zones(p, zones) -> bool:
    """Gaps setting: a person counts only where the camera owning that zone could see them. A zone's camera may not
    cover all of it; people in its blind spots are a coverage problem, not a matching error, so they are not scored."""
    xy = np.array([p.x, p.y])
    return any(in_zone(z, xy) and cam in p.boxes for cam, z in zones.items())


def gt_points(frames, zones=None):
    """t -> [(pid, x, y)] for people inside the counted floor (visible in some zone, in the gaps setting)."""
    pts = {}
    for f in frames:
        pts[f.t] = [(p.pid, p.x, p.y) for p in f.people
                    if scored(p.x, p.y) and (zones is None or visible_in_zones(p, zones))]
    return pts


def pred_points(matcher: CrossCamMatcher):
    """t -> [(gid, x, y)]: a group's position is the mean of its members' floor points at t."""
    acc = defaultdict(lambda: defaultdict(list))
    groups = matcher.groups(min_points=MIN_POINTS)
    for gid, members in groups.items():
        for k in members:
            for t, x, y in matcher.tracks[k].pts:
                acc[t][gid].append((x, y))
    out = {t: [(g, *np.mean(v, axis=0)) for g, v in d.items()] for t, d in acc.items()}
    return {t: [p for p in v if scored(p[1], p[2])] for t, v in out.items()}


def idf1(gt, pred, thr=1.0, t_from=-1.0):
    """IDF1 (Ristani et al. 2016) on the floor: one-to-one map of GT identities to predicted identities that
    maximises the number of frames where both are within thr metres; IDF1 = 2 IDTP / (GT points + predicted points)."""
    co = defaultdict(int)
    n_gt = n_pr = 0
    for t in sorted(gt):
        if t < t_from:
            continue
        G, P = gt[t], pred.get(t, [])
        n_gt += len(G)
        n_pr += len(P)
        for g, gx, gy in G:
            for p, px, py in P:
                if (gx - px) ** 2 + (gy - py) ** 2 <= thr * thr:
                    co[(g, p)] += 1
    if not co:
        return 0.0
    gids = sorted({g for g, _ in co})
    pids = sorted({p for _, p in co})
    gi, pi = {g: i for i, g in enumerate(gids)}, {p: i for i, p in enumerate(pids)}
    M = np.zeros((len(gids), len(pids)))
    for (g, p), n in co.items():
        M[gi[g], pi[p]] = n
    r, c = linear_sum_assignment(-M)
    idtp = M[r, c].sum()
    return 2 * idtp / max(1, n_gt + n_pr)


def moda(gt, pred, thr=0.5, t_from=-1.0):
    """Detection accuracy on the floor: 1 - (misses + false positives) / GT points, matching within thr metres."""
    fn = fp = n = 0
    for t in sorted(gt):
        if t < t_from:
            continue
        G, P = gt[t], pred.get(t, [])
        n += len(G)
        if G and P:
            D = np.linalg.norm(np.array([g[1:] for g in G])[:, None] - np.array([p[1:] for p in P])[None], axis=2)
            r, c = linear_sum_assignment(D)
            tp = int((D[r, c] <= thr).sum())
        else:
            tp = 0
        fn += len(G) - tp
        fp += len(P) - tp
    return 1 - (fn + fp) / max(1, n)


def counts(frames, tracks, matcher, zones=None, t_from=-1.0):
    gt_ids, gt_cam = set(), defaultdict(set)
    for f in frames:
        if f.t < t_from:
            continue
        for p in f.people:
            xy = np.array([p.x, p.y])
            if not scored(p.x, p.y) or (zones is not None and not visible_in_zones(p, zones)):
                continue
            gt_ids.add(p.pid)
            for cam in p.boxes:
                if zones is None or in_zone(zones[cam], xy):
                    gt_cam[cam].add(p.pid)
    per_cam = 0
    for cam, rows in tracks.items():
        n = defaultdict(int)
        for fid, lid, b, c, p in rows:
            if p is not None and fid / 10.0 >= t_from and scored(p[0], p[1]):
                n[lid] += 1
        per_cam += sum(1 for v in n.values() if v >= MIN_POINTS)
    dedup = 0
    for gid, members in matcher.groups().items():
        pts = sum(1 for k in members for t, x, y in matcher.tracks[k].pts if t >= t_from and scored(x, y))
        dedup += pts >= MIN_POINTS
    return dict(gt=len(gt_ids), gt_per_cam_sum=sum(len(v) for v in gt_cam.values()), per_cam_sum=per_cam, dedup=dedup)


# ---------------------------------------------------------------- gaps setting
def make_zones(fm: FloorMap, strip_m=6.0, gap_m=3.0, cell=0.25):
    """Split the 36 m axis into strips with empty bands between them; give each strip to the camera that sees
    most of it (each camera used once). Returns cam -> (x0, x1, y0, y1) or None, and the strip adjacency."""
    x0, x1, y0, y1 = fm.area
    strips, y = [], y0
    while y + strip_m <= y1 + 1e-9:
        strips.append((x0, x1, y, y + strip_m))
        y += strip_m + gap_m
    xs, ys = fm.grid(cell)
    cov = {c: fm.coverage(c, cell) for c in fm.H}
    score = {}
    for si, (_, _, sy0, sy1) in enumerate(strips):
        rows = (ys >= sy0) & (ys <= sy1)
        for c in cov:
            score[(si, c)] = cov[c][rows].mean()
    zones, used, owner = {c: None for c in fm.H}, set(), {}
    for (si, c), s in sorted(score.items(), key=lambda kv: -kv[1]):
        if si in owner or c in used:
            continue
        owner[si], zones[c] = c, strips[si]
        used.add(c)
    topo = defaultdict(set)
    for si in range(len(strips) - 1):
        if si in owner and si + 1 in owner:
            a, b = owner[si], owner[si + 1]
            topo[a].add(b)
            topo[b].add(a)
    return zones, dict(topo), {owner[s]: score[(s, owner[s])] for s in owner}


# ---------------------------------------------------------------- commands
def cmd_floor(a):
    frames = wt.load_gt()
    fm = wt.load_floor_map()
    fm.save(wt.SITE_JSON)
    err = defaultdict(list)
    for f in frames:
        for p in f.people:
            for cam, b in p.boxes.items():
                if b[3] < H - EDGE and b[1] > 0:          # feet inside the image
                    xy = fm.to_floor(cam, feet(np.array([b], float)))[0]
                    err[cam].append(np.hypot(xy[0] - p.x, xy[1] - p.y) * 100)
    rows = [(c, len(e), np.median(e), np.percentile(e, 90)) for c, e in sorted(err.items())]
    for r in rows:
        print(f"C{r[0]}: n={r[1]:5d}  median {r[2]:5.1f} cm  p90 {r[3]:6.1f} cm")
    yolo = {}
    for imgsz in (640, 1280):
        path = CACHE / f"yolo11n_{imgsz}.npz"
        if not path.exists():
            continue
        z = np.load(path)
        e2 = defaultdict(list)
        for f in frames:
            for cam in wt.CAMS:
                d = z.get(f"{cam}_{f.fid}", np.zeros((0, 5)))
                for p in f.people:
                    if cam not in p.boxes or not len(d):
                        continue
                    gb, vis = clip_box(p.boxes[cam])
                    if vis < 0.99 or gb[3] >= H - EDGE:
                        continue
                    ious = [_iou(gb, db) for db in d[:, :4]]
                    j = int(np.argmax(ious))
                    if ious[j] >= 0.5 and d[j, 3] < H - EDGE:
                        xy = fm.to_floor(cam, feet(d[j:j + 1, :4]))[0]
                        e2[cam].append(np.hypot(xy[0] - p.x, xy[1] - p.y) * 100)
        yolo[imgsz] = {c: (len(e), float(np.median(e)), float(np.percentile(e, 90))) for c, e in sorted(e2.items()) if e}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "floor_error.json").write_text(json.dumps({"gt_boxes": {c: (n, m, p) for c, n, m, p in rows}, "yolo": yolo}, indent=1))
    plot_coverage(fm, OUT / "coverage.png")
    print("wrote", OUT / "floor_error.json", OUT / "coverage.png", wt.SITE_JSON)


def plot_coverage(fm, path, zones=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cell = 0.25
    n = sum(fm.coverage(c, cell).astype(int) for c in fm.H)
    x0, x1, y0, y1 = fm.area
    fig, ax = plt.subplots(figsize=(10, 4.2))
    im = ax.imshow(n.T, origin="lower", extent=(y0, y1, x0, x1), cmap="viridis", vmin=0, vmax=7, aspect="equal")
    fig.colorbar(im, ax=ax, label="cameras that see this floor")
    if zones:
        for c, z in zones.items():
            if z:
                ax.add_patch(plt.Rectangle((z[2], z[0]), z[3] - z[2], z[1] - z[0], fill=False, ec="white", lw=2))
                ax.text((z[2] + z[3]) / 2, x1 - 0.8, f"C{c}", color="white", ha="center", fontsize=11, weight="bold")
    ax.set_xlabel("y (m)")
    ax.set_ylabel("x (m)")
    ax.set_title("WILDTRACK floor, 12 m x 36 m: how many cameras cover each spot" + (" (white: gap-test zones)" if zones else ""))
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def cmd_detect(a):
    detect(wt.load_gt(), a.imgsz)


def cmd_run(a):
    frames = wt.load_gt()
    fm = wt.load_floor_map()
    overlaps = fm.overlaps()
    zones, topo, zone_cov = make_zones(fm, a.strip, a.gap)
    gtd = gt_detections(frames)
    levels = {k: v for k, v in {"oracle": (gtd, False), "gtbox": (gtd, True)}.items() if k in a.levels}
    for imgsz in a.imgsz:
        levels[f"yolo{imgsz}"] = (yolo_detections(frames, imgsz), True)
    reid = None
    results = []
    examples = {}
    for level, (dets, track) in levels.items():
        for setting in a.settings:
            z = zones if setting.startswith("gaps") else None
            tracks = local_tracks(frames, dets, fm, track=track, zones=z)
            embs = None
            if setting == "gaps-reid":
                if reid is None:
                    from pipeline.reid import ReID
                    reid = ReID()
                embs = track_embeddings(tracks, reid, a.max_transit)
            if setting == "overlap-v1":          # the first design: join whole per-camera tracks
                m = CrossCamMatcher(overlaps=overlaps, gate_m=a.gate or 1.0, min_votes=a.votes)
            else:
                m = FloorTracker(overlaps=overlaps if z is None else {}, topology=topo if z is not None else None,
                                 use_reid=setting == "gaps-reid", max_transit_s=a.max_transit,
                                 **({"gate_m": a.gate} if a.gate else {}),
                                 max_pred_err_m=a.pred_err, reid_max=a.reid_max)
            t0 = time.perf_counter()
            run_matcher(frames, tracks, m, embs)
            ms = (time.perf_counter() - t0) * 1000 / len(frames)
            gt, pr = gt_points(frames, z), pred_points(m)
            row = dict(level=level, setting=setting, **counts(frames, tracks, m, z),
                       idf1=idf1(gt, pr), moda=moda(gt, pr), merges=dict(m.merges), refused=dict(m.refused),
                       matcher_ms_per_step=ms,
                       late=dict(**counts(frames, tracks, m, z, t_from=SPLIT_T), idf1=idf1(gt, pr, t_from=SPLIT_T)),
                       merge_delay_p50=float(np.median(m.merge_delay_s)) if m.merge_delay_s else None)
            results.append(row)
            examples[(level, setting)] = (m, tracks)
            print(f"{level:9s} {setting:13s} gt {row['gt']:4d}  per-cam sum {row['per_cam_sum']:5d}  "
                  f"dedup {row['dedup']:4d}  IDF1 {row['idf1']:.3f}  MODA {row['moda']:.3f}  {row['merges']}", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    meta = dict(zones={c: z for c, z in zones.items() if z}, topology={c: sorted(v) for c, v in topo.items()},
                zone_coverage=zone_cov, overlaps={c: sorted(v) for c, v in overlaps.items()},
                reid_ms_per_crop=reid.ms_per_crop() if reid else None, reid_crops=reid.crops if reid else 0,
                args=vars(a))
    (OUT / "results.json").write_text(json.dumps({"meta": meta, "rows": results}, indent=1, default=str))
    plot_coverage(fm, OUT / "zones.png", zones)
    if ("gtbox", "overlap") in examples:
        plot_tracks(examples[("gtbox", "overlap")][0], fm, OUT / "global_tracks.png",
                    "annotated boxes + our tracker, fuse then track")
    heat = ("yolo640", "overlap") if ("yolo640", "overlap") in examples else ("gtbox", "overlap")
    if heat in examples:
        plot_heat(examples[heat][0], fm, OUT / "heatmap.png")
    plot_counts(results, OUT / "counts.png")
    write_report(results, meta)
    print("wrote", OUT)


SETTING_NAMES = {"overlap-v1": "overlap, v1 join whole tracks", "overlap": "overlap, v2 fuse then track",
                 "gaps-spatial": "gaps, place + time", "gaps-reid": "gaps, place + time + ReID"}


def write_report(rows, meta):
    fe = json.loads((OUT / "floor_error.json").read_text()) if (OUT / "floor_error.json").exists() else {}
    L = ["# M3 + M7 on WILDTRACK: floor error and counting each person once", "",
         "Generated by `python -m eval.crosscam_eval run`; the reasoning is in "
         "[docs/M3_M7_cross_camera.md](../../docs/M3_M7_cross_camera.md).", "",
         "WILDTRACK: 7 overlapping cameras, 400 frames each (2 fps, 200 s), 12 m x 36 m of annotated floor. "
         "Input levels: **oracle** = annotated boxes and per-camera IDs (only cross-camera matching can be wrong); "
         "**gtbox** = annotated boxes, our ByteTrack; **yolo<size>** = YOLO11n at that input size + our ByteTrack "
         "(the real pipeline). Thresholds were tuned on t < 100 s; the last columns are t >= 100 s only.", "",
         "## Unique people: sum of per-camera counts vs de-duplicated vs ground truth", "",
         "| input | setting | ground truth | sum of per-camera tracks | de-duplicated | error | IDF1 | MODA | "
         "t>=100 s: truth / counted / IDF1 |",
         "|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        err = (r["dedup"] - r["gt"]) / max(1, r["gt"])
        late = r["late"]
        L.append(f"| {r['level']} | {SETTING_NAMES.get(r['setting'], r['setting'])} | {r['gt']} | {r['per_cam_sum']} | "
                 f"**{r['dedup']}** | {err:+.1%} | {r['idf1']:.3f} | {r['moda']:.3f} | "
                 f"{late['gt']} / {late['dedup']} / {late['idf1']:.3f} |")
    L += ["", "In the gaps settings, each of 4 cameras sees only its own 6 m strip, with 3 m unseen bands between strips; "
          "ground truth counts a person only where that strip's camera could see them.", "",
          f"Gap zones: {meta['zones']}; topology: {meta['topology']}; share of each zone its camera sees: "
          + ", ".join(f"C{c} {v:.0%}" for c, v in meta["zone_coverage"].items()) + ".", ""]
    if meta.get("reid_ms_per_crop"):
        L += [f"ReID: OSNet x1.0 on {meta['reid_crops']} crops (3 best per track), "
              f"{meta['reid_ms_per_crop']:.1f} ms per crop (batches of 64, Apple M4 GPU).", ""]
    if fe:
        L += ["## Pixel to floor error (M3)", "", "| camera | annotated boxes: median / p90 (cm) | "
              + " | ".join(f"YOLO11n {k}: median / p90 (cm)" for k in fe.get("yolo", {})) + " |",
              "|---|---|" + "---|" * len(fe.get("yolo", {}))]
        for c, (n, med, p90) in fe["gt_boxes"].items():
            cells = [f"{med:.1f} / {p90:.1f} (n={n})"]
            for k, d in fe.get("yolo", {}).items():
                v = d.get(c) or d.get(str(c))
                cells.append(f"{v[1]:.1f} / {v[2]:.1f} (n={v[0]})" if v else "-")
            L.append(f"| C{c} | " + " | ".join(cells) + " |")
        L.append("")
    L += ["![coverage](coverage.png)", "", "![counts](counts.png)", "", "![global tracks](global_tracks.png)", "",
          "![heatmap](heatmap.png)", "", "![gap zones](zones.png)", ""]
    (OUT / "RESULTS.md").write_text("\n".join(L))


def plot_tracks(m, fm, path, title, t_window=(60.0, 90.0)):
    """Global tracks in a 30 s window (200 s of a crowd is unreadable); lines break where a track was unseen."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x0, x1, y0, y1 = fm.area
    fig, ax = plt.subplots(figsize=(10, 4.2))
    rng = np.random.default_rng(0)
    for gid, members in m.groups(min_points=MIN_POINTS).items():
        pts = sorted(p for k in members for p in m.tracks[k].pts if t_window[0] <= p[0] < t_window[1])
        if len(pts) < 2:
            continue
        a = np.array(pts)
        col = rng.random(3) * 0.8
        for seg in np.split(a, np.where(np.diff(a[:, 0]) > 1.01)[0] + 1):
            ax.plot(seg[:, 2], seg[:, 1], ".-", ms=2.5, lw=1.0, color=col)
        ax.plot(a[-1, 2], a[-1, 1], "o", ms=4, color=col)
    ax.set_xlim(y0, y1)
    ax.set_ylim(x0, x1)
    ax.set_aspect("equal")
    ax.set_xlabel("y (m)")
    ax.set_ylabel("x (m)")
    ax.set_title(f"Global tracks on the floor, t = {t_window[0]:.0f}-{t_window[1]:.0f} s ({title}): one colour per person")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_heat(m, fm, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x0, x1, y0, y1 = fm.area
    pts = np.array([p[1:] for tr in m.tracks.values() for p in tr.pts])
    hist, _, _ = np.histogram2d(pts[:, 0], pts[:, 1], bins=(int((x1 - x0) / 0.5), int((y1 - y0) / 0.5)),
                                range=((x0, x1), (y0, y1)))
    fig, ax = plt.subplots(figsize=(10, 4.2))
    from matplotlib.colors import PowerNorm
    # square-root scale: a few people standing still for minutes would otherwise hide every walkway
    im = ax.imshow(hist, origin="lower", extent=(y0, y1, x0, x1), cmap="magma", aspect="equal", norm=PowerNorm(0.5))
    fig.colorbar(im, ax=ax, label="person-observations per 0.5 m cell (sqrt scale)")
    ax.set_xlabel("y (m)")
    ax.set_ylabel("x (m)")
    ax.set_title("Where people were (YOLO11n 640, all cameras fused): occupancy on the floor plan")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_counts(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [r for r in rows if r["setting"] == "overlap"]
    fig, ax = plt.subplots(figsize=(8, 4))
    x = np.arange(len(rows))
    ax.bar(x - 0.25, [r["per_cam_sum"] for r in rows], 0.25, label="sum of per-camera counts", color="#c0504d")
    ax.bar(x, [r["dedup"] for r in rows], 0.25, label="de-duplicated (global IDs)", color="#4f81bd")
    ax.bar(x + 0.25, [r["gt"] for r in rows], 0.25, label="ground truth", color="#9bbb59")
    ax.set_xticks(x, [r["level"] for r in rows])
    ax.set_ylabel("unique people in 200 s")
    ax.set_title("WILDTRACK, 7 overlapping cameras: counting people once")
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def cmd_plots(a):
    """Redraw the track and heatmap figures only (results.json and RESULTS.md are left alone)."""
    frames = wt.load_gt()
    fm = wt.load_floor_map()
    tr = local_tracks(frames, gt_detections(frames), fm, track=True)
    m = run_matcher(frames, tr, FloorTracker(overlaps=fm.overlaps()))
    plot_tracks(m, fm, OUT / "global_tracks.png", "annotated boxes + our tracker, fuse then track")
    ty = local_tracks(frames, yolo_detections(frames, 640), fm, track=True)
    plot_heat(run_matcher(frames, ty, FloorTracker(overlaps=fm.overlaps())), fm, OUT / "heatmap.png")
    print("wrote", OUT / "global_tracks.png", OUT / "heatmap.png")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("floor")
    sub.add_parser("plots")
    d = sub.add_parser("detect")
    d.add_argument("--imgsz", type=int, default=1280)
    r = sub.add_parser("run")
    r.add_argument("--imgsz", type=int, nargs="*", default=[640, 1280])
    r.add_argument("--strip", type=float, default=6.0)
    r.add_argument("--gap", type=float, default=3.0)
    r.add_argument("--max-transit", type=float, default=12.0)
    r.add_argument("--gate", type=float, default=None, help="'same place' gate in metres (default: each design's own)")
    r.add_argument("--pred-err", type=float, default=2.0, help="(gaps) metres the reappearance may miss the prediction "
                   "by (grows with time unseen); 2.0 had the best IDF1 on t < 100 s")
    r.add_argument("--reid-max", type=float, default=0.5, help="(gaps-reid) reject pairs with cosine distance above "
                   "this; 0.5 had the best IDF1 on t < 100 s (0.3-0.6 and no cap tried)")
    r.add_argument("--votes", type=int, default=2, help="(overlap-v1) co-located votes needed to join two tracks")
    r.add_argument("--settings", nargs="*", default=["overlap-v1", "overlap", "gaps-spatial", "gaps-reid"])
    r.add_argument("--levels", nargs="*", default=["oracle", "gtbox"], help="plus yolo<imgsz> for each --imgsz")
    a = ap.parse_args()
    {"floor": cmd_floor, "detect": cmd_detect, "run": cmd_run, "plots": cmd_plots}[a.cmd](a)


if __name__ == "__main__":
    main()
