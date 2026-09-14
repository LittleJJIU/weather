import torch
import torch.nn as nn
import numpy as np
import sys
import cv2

# Try importing Detectron2 (Notify user if missing)
try:
    from detectron2.config import get_cfg
    from detectron2.engine import DefaultPredictor
    from detectron2.modeling import build_model
    from detectron2.checkpoint import DetectionCheckpointer
    import detectron2.data.transforms as T
    HAS_D2 = True
except ImportError:
    HAS_D2 = False

class CustomFasterRCNN(nn.Module):
    """
    Adapter Class: Wraps a Local Detectron2 model to behave like a standard PyTorch model.
    """
    def __init__(self):
        super().__init__()
        
        if not HAS_D2:
            print("ERROR: Detectron2 not found in local Python environment!")
            print("NOTE: You cannot simply 'download' a Linux Conda env to Windows.")
            print("      You must install 'detectron2' for Windows specifically.")
            raise ImportError("Detectron2 missing. Please install it locally.")
        else:
            print(f"✅ Detectron2 found locally at: {sys.modules['detectron2'].__file__}")

        # --- 1. CONFIGURATION ---
        # Update these paths to match your uploaded files
        self.config_path = "backend/app/custom/config.yaml"
        self.weights_path = "backend/app/custom/model_final.pth"
        
        # --- 2. LOAD MODEL ---
        print(f"Building Detectron2 Model from {self.config_path}...")
        try:
            cfg = get_cfg()
            cfg.merge_from_file(self.config_path)
            # Force Model to use provided weights
            cfg.MODEL.WEIGHTS = self.weights_path
            cfg.MODEL.ROI_HEADS.SCORE_THRESH_TEST = 0.5
            cfg.MODEL.DEVICE = 'cuda' if torch.cuda.is_available() else 'cpu'
            
            self.model = build_model(cfg)
            self.model.eval()
            
            checkpointer = DetectionCheckpointer(self.model)
            checkpointer.load(cfg.MODEL.WEIGHTS)
            print("Detectron2 Model Loaded Successfully!")
        except Exception as e:
            print(f"Critical Error loading Detectron2: {e}")
            raise e

    def forward(self, images, targets=None):
        """
        Input: List of Tensors (0-1 RGB)
        Output: List of Dicts (Boxes, Labels, Scores)
        """
        # Detectron2 'inference' method usually expects a list of dicts or standard input
        # But 'model(inputs)' typically expects BGR images in dicts for the generalized R-CNN.
        
        d2_inputs = []
        for img_tensor in images:
            # 1. Tensor (0-1 RGB) -> Numpy (0-255 BGR)
            img_np = img_tensor.permute(1, 2, 0).cpu().numpy() * 255
            img_np = img_np.astype(np.uint8)
            img_bgr = cv2.cvtColor(img_np, cv2.COLOR_RGB2BGR)
            
            c, h, w = img_bgr.shape[2], img_bgr.shape[0], img_bgr.shape[1]
            
            # Detectron2 standard input format
            d2_inputs.append({"image": torch.as_tensor(img_bgr.astype("float32").transpose(2, 0, 1)), "height": h, "width": w})

        # 2. Inference
        # Note: We must manage "no_grad" outside or here.
        # D2 model() calls preprocess_image -> backbone -> ...
        results = self.model(d2_inputs) 

        # 3. Convert Output -> System Format
        final_output = []
        for res in results:
            inst = res["instances"]
            output_dict = {
                "boxes": inst.pred_boxes.tensor,
                "scores": inst.scores,
                "labels": inst.pred_classes
            }
            final_output.append(output_dict)
            
        return final_output
