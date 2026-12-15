"""Appearance embeddings for re-identifying a person across cameras that don't overlap.

Cost is the whole design question here. A ReID network on every box of every frame on 30 cameras would cost
more GPU than detection itself. We run it on a few good crops per track (see crosscam.best_crops), when the
track ends: that is once per person per camera, not once per frame.

Model: OSNet x1.0 trained on all of MSMT17, torchreid's model for use on unseen footage (no fine-tuning on ours).
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import torch

from .detector import MODELS, best_device
from .osnet import osnet_x1_0

WEIGHTS = MODELS / "osnet_x1_0_msmt17_combineall.pth"
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)   # ImageNet stats, as torchreid trains with
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class ReID:
    def __init__(self, weights: Path = WEIGHTS, device: str | None = None, size=(256, 128)):
        self.device = device or best_device()
        self.model = osnet_x1_0(str(weights)).to(self.device)
        self.h, self.w = size
        self.crops = 0
        self.ms = 0.0

    def _prep(self, crop_bgr: np.ndarray) -> np.ndarray:
        import cv2
        img = cv2.resize(crop_bgr, (self.w, self.h), interpolation=cv2.INTER_LINEAR)[:, :, ::-1]  # BGR -> RGB
        return ((img.astype(np.float32) / 255.0 - MEAN) / STD).transpose(2, 0, 1)

    @torch.inference_mode()
    def embed(self, crops: list[np.ndarray]) -> np.ndarray:
        """L2-normalised 512-d embedding per crop, so cosine distance = 1 - dot product."""
        if not crops:
            return np.zeros((0, 512), np.float32)
        t0 = time.perf_counter()
        x = torch.from_numpy(np.stack([self._prep(c) for c in crops])).to(self.device)
        f = torch.nn.functional.normalize(self.model(x), dim=1).float().cpu().numpy()
        self.ms += (time.perf_counter() - t0) * 1000
        self.crops += len(crops)
        return f

    def ms_per_crop(self) -> float:
        return self.ms / max(1, self.crops)
