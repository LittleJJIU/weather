"""Inference-only SCI network, adapted from vis-opt-group/SCI (MIT).

The original license is distributed with the bundled model weights.
Training and calibration modules are intentionally not part of this service.
"""
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn


class IlluminationNetwork(nn.Module):
    def __init__(self):
        super().__init__()
        self.in_conv = nn.Sequential(nn.Conv2d(3, 3, 3, padding=1), nn.ReLU())
        self.conv = nn.Sequential(nn.Conv2d(3, 3, 3, padding=1), nn.BatchNorm2d(3), nn.ReLU())
        self.blocks = nn.ModuleList([self.conv])
        self.out_conv = nn.Sequential(nn.Conv2d(3, 3, 3, padding=1), nn.Sigmoid())

    def forward(self, image):
        features = self.in_conv(image)
        for block in self.blocks:
            features = features + block(features)
        return torch.clamp(self.out_conv(features) + image, 0.0001, 1)


class SciEnhancer:
    def __init__(self, weights: Path, device: str):
        self.device = torch.device('cuda:0' if device == 'auto' and torch.cuda.is_available()
                                   else 'cpu' if device == 'auto' else device)
        checkpoint = torch.load(weights, map_location='cpu', weights_only=True)
        state = {key.removeprefix('enhance.'): value for key, value in checkpoint.items()
                 if key.startswith('enhance.')}
        self.network = IlluminationNetwork()
        self.network.load_state_dict(state, strict=True)
        self.network.to(self.device).eval()

    def enhance(self, original: np.ndarray) -> np.ndarray:
        rgb = cv2.cvtColor(original, cv2.COLOR_BGR2RGB)
        tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1)))
        tensor = tensor.unsqueeze(0).to(device=self.device, dtype=torch.float32) / 255
        with torch.inference_mode():
            result = torch.clamp(tensor / self.network(tensor), 0, 1)
        rgb = (result[0].permute(1, 2, 0).cpu().numpy() * 255).clip(0, 255).astype(np.uint8)
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
