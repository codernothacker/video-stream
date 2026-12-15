"""WILDTRACK loader: 7 overlapping cameras, joint calibration, person IDs shared across cameras.

Dataset: Chavdarova et al., "WILDTRACK: A Multi-camera HD Dataset for Dense Unscripted Pedestrian Detection",
CVPR 2018. https://www.epfl.ch/labs/cvlab/data/data-wildtrack/ (research use; not redistributed here).

What's in it (Wildtrack_dataset/):
  Image_subsets/C1..C7/00000000.png ...   400 synchronised frames per camera, 1920x1080, already undistorted;
                                          frame numbers step by 5 at 10 fps, so 2 fps over 200 s
  annotations_positions/00000000.json     per frame: personID (same on every camera), positionID (a cell of the
                                          ground grid) and a box per view (-1 when not visible)
  calibrations/intrinsic_zero, extrinsic  K per camera (zero distortion, matching the undistorted frames); rvec, tvec
Ground grid: 480 x 1440 cells of 2.5 cm starting at (-300, -900) cm, so the annotated area is 12 m x 36 m.
"""
from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent.parent / "data" / "wildtrack"
ROOT = Path(os.environ.get("WILDTRACK_ROOT", DATA / "Wildtrack_dataset"))
CAMS = list(range(1, 8))
IMG_WH = (1920, 1080)
FPS = 2.0                                   # annotated frames per second
AREA = (-3.0, 9.0, -9.0, 27.0)              # metres: x 12 m, y 36 m
SITE_JSON = DATA / "site.json"              # the floor map, in the pipeline's own format (pipeline/floor.py)


def pos_to_xy(position_id: int) -> tuple[float, float]:
    gx, gy = position_id % 480, position_id // 480
    return (-300 + 2.5 * gx) / 100.0, (-900 + 2.5 * gy) / 100.0


@dataclass
class Person:
    pid: int
    x: float
    y: float
    boxes: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)   # cam -> x1 y1 x2 y2 (unclipped)


@dataclass
class Frame:
    fid: int
    t: float
    people: list[Person]


def load_gt(root: Path = ROOT) -> list[Frame]:
    frames = []
    for f in sorted((root / "annotations_positions").glob("*.json")):
        fid = int(f.stem)
        people = []
        for p in json.loads(f.read_text()):
            x, y = pos_to_xy(p["positionID"])
            boxes = {v["viewNum"] + 1: (v["xmin"], v["ymin"], v["xmax"], v["ymax"])
                     for v in p["views"] if v["xmin"] != -1}
            people.append(Person(p["personID"], x, y, boxes))
        frames.append(Frame(fid, fid / 10.0, people))
    return frames


def load_floor_map(root: Path = ROOT):
    """Calibration -> pipeline FloorMap (metres). Camera Ck uses the k-th calibration file in sorted order
    (CVLab1-4, IDIAP1-3), as in the dataset's own toolkit."""
    import cv2
    from pipeline.floor import FloorMap
    intr = sorted((root / "calibrations" / "intrinsic_zero").glob("*.xml"))
    extr = sorted((root / "calibrations" / "extrinsic").glob("*.xml"))
    assert len(intr) == len(extr) == 7, (intr, extr)
    cams = {}
    for c, fi, fe in zip(CAMS, intr, extr):
        # plain XML parsing: OpenCV 5's FileStorage fails an assertion on these (OpenCV 3 era) files
        K = np.array([float(v) for v in ET.parse(fi).getroot().find("camera_matrix/data").text.split()]).reshape(3, 3)
        er = ET.parse(fe).getroot()
        rvec = np.array([float(v) for v in er.find("rvec").text.split()])
        tvec = np.array([float(v) for v in er.find("tvec").text.split()])
        R, _ = cv2.Rodrigues(rvec)
        cams[c] = (K, R, tvec)
    return FloorMap.from_calibration(cams, unit_m=0.01, area=AREA, image_size={c: IMG_WH for c in CAMS})


def frame_path(cam: int, fid: int, root: Path = ROOT) -> Path:
    return root / "Image_subsets" / f"C{cam}" / f"{fid:08d}.png"
