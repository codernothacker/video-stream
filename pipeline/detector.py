"""Person detector. One class (person), one call that takes a batch of frames.

Why a batch API even for one frame: the same code serves the naive pipeline (batch of 1 per camera
process) and the batched pipeline (one call for all cameras), so the comparison is fair.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import supervision as sv
import torch
from ultralytics import YOLO

MODELS = Path(__file__).resolve().parent.parent / "models"


def best_device() -> str:
    if torch.cuda.is_available():
        return "cuda"          # NVIDIA (the target box)
    if torch.backends.mps.is_available():
        return "mps"           # Apple GPU (this Mac)
    return "cpu"


class PersonDetector:
    def __init__(self, weights: str = "yolo11n.pt", imgsz: int = 640, conf: float = 0.1, device: str | None = None):
        # conf 0.1: keep weak boxes; the tracker decides what they are worth (see analytics.py)
        path = MODELS / weights
        self.model = YOLO(str(path) if path.exists() else weights)
        self.device = device or best_device()
        self.imgsz, self.conf = imgsz, conf

        # where the time goes, summed over all calls (ms): preprocess (resize/letterbox/to-tensor, CPU),
        # inference (the network, GPU) and postprocess (NMS + box scaling)
        self.calls = self.images = 0
        self.ms = {"preprocess": 0.0, "inference": 0.0, "postprocess": 0.0}

    def __call__(self, imgs: list[np.ndarray]) -> list[sv.Detections]:
        results = self.model.predict(imgs, imgsz=self.imgsz, conf=self.conf, classes=[0],
                                     device=self.device, verbose=False)
        if results:
            self.calls += 1
            self.images += len(results)
            for k in self.ms:   # ultralytics reports per-image ms, averaged over the batch
                self.ms[k] += results[0].speed.get(k, 0.0) * len(results)
        return [sv.Detections.from_ultralytics(r) for r in results]

    def timing(self) -> dict:
        n = max(1, self.images)
        return {"calls": self.calls, "images": self.images, "mean_batch": self.images / max(1, self.calls),
                **{f"{k}_ms_per_image": v / n for k, v in self.ms.items()}}
