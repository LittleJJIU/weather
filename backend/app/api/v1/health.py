import os
from fastapi import APIRouter

router = APIRouter()

@router.get("/health")
def health():
    inference_url = os.getenv("INFERENCE_SERVER_URL", "http://localhost:8000")
    monodino_url = os.getenv("MONODINO_SERVER_URL", "http://localhost:8003")
    return {
        "status": "ok",
        "inference_url": inference_url,
        "monodino_url": monodino_url,
    }
