from fastapi import APIRouter
from pydantic import BaseModel
from app.core.simulation import sim_engine # [DEPENDENCY] Engine is required here

router = APIRouter(tags=["Digital Twin"])

class SimConfig(BaseModel):
    weather: str
    light: int
    density: float
    violation_rate: float

@router.post("/simulation/start")
async def start_simulation(config: SimConfig):
    """
    Start Real-time Simulation / Digital Twin.
    Initializes MetaDrive engine (Singleton).
    """
    sim_engine.start(config.dict())
    return {"status": "started", "mode": "mock_loop"}

@router.post("/simulation/trigger")
async def trigger_event(type: str):
    sim_engine.trigger_event(type)
    return {"status": "triggered", "type": type}

@router.post("/simulation/stop")
async def stop_simulation():
    sim_engine.stop()
    return {"status": "stopped"}

@router.get("/simulation/status")
async def get_simulation_status():
    return {
        "is_running": sim_engine.is_running,
        "config": sim_engine.config,
    }
