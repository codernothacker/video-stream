"""Pixels to floor: one homography per camera, from image pixels to floor-plan metres (M3).

Why a homography: people stand on the floor, and the floor is a plane. Any plane seen by a pinhole camera maps
to the image by a 3x3 matrix H, so the feet of a person (bottom-centre of the box) map back to metres with
H^-1. It is exact for points on the floor and wrong for anything off it, which is why we use the feet and never
the box centre (a box centre is about 0.9 m up; projected as if it were on the floor it lands metres away).

Two ways to get H, stored the same way (one JSON file per site, so the pipeline doesn't care which):
  * from a full calibration (K, R, t), as WILDTRACK provides: for the plane z = 0, image ~ K [r1 r2 t] (x y 1)^T;
  * from 4+ points clicked on the image and measured on the floor plan (cv2.findHomography): what a real
    building gets at install time.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def feet(boxes_xyxy: np.ndarray) -> np.ndarray:
    """Bottom-centre of each box: where the person touches the floor."""
    b = np.asarray(boxes_xyxy, dtype=np.float64).reshape(-1, 4)
    return np.stack([(b[:, 0] + b[:, 2]) / 2, b[:, 3]], axis=1)


def _apply(H: np.ndarray, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    q = np.hstack([p, np.ones((len(p), 1))]) @ H.T
    w = q[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        return q[:, :2] / w[:, None], w


class FloorMap:
    """Image -> floor homographies for every camera of a site, plus the floor area that is counted."""

    def __init__(self, img_to_floor: dict[int, np.ndarray], area: tuple[float, float, float, float] | None = None,
                 image_size: dict[int, tuple[int, int]] | None = None):
        self.area = area                      # (xmin, xmax, ymin, ymax) in metres; None = no limit
        self.image_size = {int(c): tuple(v) for c, v in (image_size or {}).items()}   # cam -> (w, h) it was calibrated at
        self.H = {}
        for c, h in img_to_floor.items():
            c, h = int(c), np.asarray(h, dtype=np.float64)
            # H and -H are the same homography, but the sign of w tells floor points in front of the camera from
            # points "behind" it (above the horizon). Fix the sign so that w > 0 means on the floor, using the
            # bottom-centre pixel, which on any CCTV camera looks at the floor.
            w_, h_ = self.size(c)
            if _apply(h, [[w_ / 2, h_ - 1]])[1][0] < 0:
                h = -h
            self.H[c] = h
        self.Hinv = {c: np.linalg.inv(h) for c, h in self.H.items()}

    # ---- building one
    @classmethod
    def from_calibration(cls, cams: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]], unit_m: float = 1.0, **kw):
        """cams: cam -> (K, R, t) with the floor at z = 0 in world units; unit_m converts world units to metres."""
        H = {}
        for c, (K, R, t) in cams.items():
            floor_to_img = K @ np.column_stack([R[:, 0], R[:, 1], np.ravel(t)])
            S = np.diag([1 / unit_m, 1 / unit_m, 1.0])           # world units -> metres
            H[c] = np.linalg.inv(floor_to_img @ S)
        return cls(H, **kw)

    @classmethod
    def from_points(cls, pairs: dict[int, tuple[list, list]], **kw):
        """pairs: cam -> (image points px, floor points m), 4 or more each, not three on a line."""
        import cv2
        H = {}
        for c, (img, flr) in pairs.items():
            h, _ = cv2.findHomography(np.float64(img), np.float64(flr), method=0)
            H[c] = h
        return cls(H, **kw)

    @classmethod
    def load(cls, path: Path):
        d = json.loads(Path(path).read_text())
        return cls({int(c): v for c, v in d["img_to_floor"].items()}, area=tuple(d["area"]) if d.get("area") else None,
                   image_size={int(c): tuple(v) for c, v in d.get("image_size", {}).items()})

    def save(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"img_to_floor": {c: h.tolist() for c, h in self.H.items()},
                                          "area": self.area, "image_size": self.image_size}, indent=1))

    # ---- using one
    def size(self, cam: int) -> tuple[int, int]:
        return self.image_size.get(cam, (1920, 1080))

    def to_floor(self, cam: int, pts_px: np.ndarray, frame_wh: tuple[int, int] | None = None) -> np.ndarray:
        """Image points -> floor metres. Points above the horizon have no floor position: NaN.
        frame_wh: size of the frame the points come from, if it isn't the calibration size (e.g. the 640x360
        sub stream of a camera calibrated on its 1080p main stream): the same view, so just rescale."""
        p = np.asarray(pts_px, dtype=np.float64).reshape(-1, 2)
        if frame_wh is not None and tuple(frame_wh) != self.size(cam):
            p = p * (np.array(self.size(cam)) / np.array(frame_wh))
        xy, w = _apply(self.H[cam], p)
        xy[~(w > 0)] = np.nan
        return xy

    def sigma(self, cam: int, xy_m: np.ndarray, px_noise: float = 6.0, base_m: float = 0.15) -> np.ndarray:
        """How far off (metres, about 1 sigma) a floor point from this camera is likely to be.

        A box's bottom edge jitters by a few pixels. Near the camera a pixel is a centimetre; far away, along the
        viewing direction, it can be 20 cm, because the floor is foreshortened. So the error depends on where the
        person stands: px_noise divided by the pixels-per-metre in the *worst* direction there (smallest singular
        value of the floor -> image Jacobian), plus a floor of base_m for everything else (box centring, posture).
        Measured on WILDTRACK with YOLO boxes: p90 error ~3 m below 10 px/m, ~0.4 m above 40 px/m."""
        P = np.asarray(xy_m, dtype=np.float64).reshape(-1, 2)
        e = 0.05
        p0 = self.to_image(cam, P)
        jx = (self.to_image(cam, P + [e, 0]) - p0) / e
        jy = (self.to_image(cam, P + [0, e]) - p0) / e
        J = np.stack([jx, jy], axis=2)                           # N x 2 (image) x 2 (floor)
        smin = np.linalg.svd(J, compute_uv=False)[:, -1]
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.sqrt(base_m ** 2 + (px_noise / smin) ** 2)

    def to_image(self, cam: int, xy_m: np.ndarray) -> np.ndarray:
        px, w = _apply(self.Hinv[cam], xy_m)
        px[~(w > 0)] = np.nan        # behind the camera
        return px

    def in_area(self, xy: np.ndarray) -> np.ndarray:
        xy = np.asarray(xy).reshape(-1, 2)
        ok = ~np.isnan(xy).any(axis=1)
        if self.area is None:
            return ok
        x0, x1, y0, y1 = self.area
        return ok & (xy[:, 0] >= x0) & (xy[:, 0] <= x1) & (xy[:, 1] >= y0) & (xy[:, 1] <= y1)

    def grid(self, cell: float = 0.25):
        x0, x1, y0, y1 = self.area
        xs, ys = np.arange(x0 + cell / 2, x1, cell), np.arange(y0 + cell / 2, y1, cell)
        return xs, ys

    def coverage(self, cam: int, cell: float = 0.25, margin_px: int = 0, min_px_per_m: float = 7.0) -> np.ndarray:
        """Boolean grid [len(ys), len(xs)]: which floor cells this camera sees. It drives the overlap graph (which
        cameras can see the same person) and the gap experiment.
        A cell counts if it lands inside the image *and* is close enough to be useful: a metre of floor there spans
        at least min_px_per_m pixels. 7 px/m is where the farthest 1% of WILDTRACK's annotated people stand (a person
        there is ~12 px tall). Without this rule, floor 100 m beyond the site (under 1 px/m) "is covered" by every
        camera, just above the horizon, and unrelated cameras look like neighbours."""
        xs, ys = self.grid(cell)
        X, Y = np.meshgrid(xs, ys)
        P = np.stack([X.ravel(), Y.ravel()], axis=1)
        px = self.to_image(cam, P)
        w, h = self.size(cam)
        ok = (px[:, 0] >= margin_px) & (px[:, 0] < w - margin_px) & (px[:, 1] >= margin_px) & (px[:, 1] < h - margin_px)
        step = 0.5
        dx = np.linalg.norm(self.to_image(cam, P + [step, 0]) - px, axis=1) / step
        dy = np.linalg.norm(self.to_image(cam, P + [0, step]) - px, axis=1) / step
        ok &= np.fmin(dx, dy) >= min_px_per_m
        return ok.reshape(X.shape)

    def overlaps(self, cell: float = 0.25, min_m2: float = 1.0) -> dict[int, set[int]]:
        """Camera overlap graph: cams that share at least min_m2 of floor."""
        cov = {c: self.coverage(c, cell) for c in self.H}
        g = {c: set() for c in cov}
        for a in cov:
            for b in cov:
                if a < b and (cov[a] & cov[b]).sum() * cell * cell >= min_m2:
                    g[a].add(b)
                    g[b].add(a)
        return g
