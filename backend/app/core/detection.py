import torch
import torchvision
from torchvision.models.detection import fasterrcnn_resnet50_fpn, FasterRCNN_ResNet50_FPN_Weights
import numpy as np
import cv2
from typing import List, Dict, Any

class AIInference:
    """
    Wraps PyTorch Faster R-CNN for object detection.
    """
    def __init__(self, device: str = "cuda" if torch.cuda.is_available() else "cpu"):
        self.device = device
        self.model = None
        self.load_model()
        self.labels = [
            '__background__', 'person', 'bicycle', 'car', 'motorcycle', 'airplane', 'bus',
            'train', 'truck', 'boat', 'traffic light', 'fire hydrant', 'N/A', 'stop sign',
            'parking meter', 'bench', 'bird', 'cat', 'dog', 'horse', 'sheep', 'cow',
            'elephant', 'bear', 'zebra', 'giraffe', 'N/A', 'backpack', 'umbrella', 'N/A', 'N/A',
            'handbag', 'tie', 'suitcase', 'frisbee', 'skis', 'snowboard', 'sports ball',
            'kite', 'baseball bat', 'baseball glove', 'skateboard', 'surfboard', 'tennis racket',
            'bottle', 'N/A', 'wine glass', 'cup', 'fork', 'knife', 'spoon', 'bowl',
            'banana', 'apple', 'sandwich', 'orange', 'broccoli', 'carrot', 'hot dog', 'pizza',
            'donut', 'cake', 'chair', 'couch', 'potted plant', 'bed', 'N/A', 'dining table',
            'N/A', 'N/A', 'toilet', 'N/A', 'tv', 'laptop', 'mouse', 'remote', 'keyboard', 'cell phone',
            'microwave', 'oven', 'toaster', 'sink', 'refrigerator', 'N/A', 'book',
            'clock', 'vase', 'scissors', 'teddy bear', 'hair drier', 'toothbrush'
        ] # COCO labels

    def load_model(self):
        print(f"Loading Faster R-CNN on {self.device}...")
        weights = FasterRCNN_ResNet50_FPN_Weights.DEFAULT
        self.model = fasterrcnn_resnet50_fpn(weights=weights)
        self.model.to(self.device)
        self.model.eval()
        print("Model loaded.")

    def predict(self, frame: np.ndarray, confidence_threshold: float = 0.5) -> Dict[str, Any]:
        """
        Runs inference on a single frame.
        Input: frame (H, W, C) BGR (OpenCV format)
        Output: Dict with detections and annotated frame
        """
        if self.model is None:
             raise RuntimeError("Model not loaded")

        # Preprocess: BGR -> RGB -> Tensor
        img_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img_tensor = torchvision.transforms.functional.to_tensor(img_rgb).to(self.device)
        img_tensor = img_tensor.unsqueeze(0) # Add batch dim

        with torch.no_grad():
            predictions = self.model(img_tensor)

        # Post-process
        pred = predictions[0]
        boxes = pred['boxes'].cpu().numpy()
        labels = pred['labels'].cpu().numpy()
        scores = pred['scores'].cpu().numpy()

        detections = []
        vehicle_count = 0

        # Draw on frame (copy)
        annotated_frame = frame.copy()

        for box, label, score in zip(boxes, labels, scores):
            if score >= confidence_threshold:
                # Filter for vehicles if needed (car=3, motorcycle=4, bus=6, truck=8 in COCO)
                if label in [3, 4, 6, 8]:
                    vehicle_count += 1
                
                x1, y1, x2, y2 = box.astype(int)
                class_name = self.labels[label] if label < len(self.labels) else str(label)
                
                detections.append({
                    "box": [float(x1), float(y1), float(x2), float(y2)],
                    "label": class_name,
                    "score": float(score)
                })

                # Draw box
                cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(annotated_frame, f"{class_name} {score:.2f}", (x1, y1-10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)

        return {
            "vehicle_count": vehicle_count,
            "detections": detections,
            "annotated_frame": annotated_frame
        }
