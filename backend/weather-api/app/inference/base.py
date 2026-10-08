"""Stable contracts shared by inference providers.

Every provider returns detections in original-image pixel coordinates.  New
tasks may add task-specific fields (for example ``segmentation`` or
``bbox_3d``), but must retain the common fields documented below.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np


Detection = Dict[str, Any]


@dataclass
class InferenceOutput:
    detections: List[Detection]
    model: str
    task: str
    image_width: int
    image_height: int
    extra: Dict[str, Any] = field(default_factory=dict)


class InferenceProvider(ABC):
    """Interface implemented by 2D, segmentation, and future 3D providers."""

    @abstractmethod
    def load(self) -> None:
        """Load model resources. Implementations should be idempotent."""

    @abstractmethod
    def predict(
        self,
        frame: np.ndarray,
        confidence: float,
        classes: Optional[List[str]] = None,
    ) -> InferenceOutput:
        """Run inference on a BGR image."""

    @abstractmethod
    def health(self) -> Dict[str, Any]:
        """Return provider-specific health metadata without forcing a load."""
