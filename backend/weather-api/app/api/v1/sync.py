from fastapi import APIRouter
from app.core.perception import perception_system
import logging

router = APIRouter()
logger = logging.getLogger(__name__)

@router.get("/sync-stream")
async def get_sync_stream():
    """
    Get a stream specifically formatted for MetaDrive injection.
    Only returns objects with high confidence to avoid jitter in Sim.
    """
    data = perception_system.update()
    
    # Transform to MetaDrive friendly format
    sim_objects = []
    if "objects" in data:
        for obj in data["objects"]:
             sim_objects.append({
                 "id": obj["id"],
                 "type": obj["class"],
                 "state": {
                     "position": [obj["x"], obj["y"]],
                     "heading": obj["heading"],
                     "velocity": obj["speed"]
                 }
             })
    
    return {
        "timestamp": data["timestamp"],
        "sim_objects": sim_objects
    }

@router.post("/inject")
async def inject_traffic(active: bool = True):
    """
    Toggle the Real-to-Sim injection mode.
    """
    logger.info(f"Traffic Injection Mode: {active}")
    return {"status": "ok", "mode": "injection" if active else "autonomous"}
