from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
import subprocess
import os
import sys
import json
import asyncio
import time
from pathlib import Path
from datetime import datetime
from app.core.database import get_db
from app.models.models import SimulationRecord

router = APIRouter(tags=["Simulation Factory"])

BACKEND_ROOT = Path(__file__).resolve().parents[3]
SIMULATION_MODULE = "scripts.simulation.generate_sim_video"
SIMULATION_SCRIPT = BACKEND_ROOT / "scripts" / "simulation" / "generate_sim_video.py"

# Data Models
class GenConfig(BaseModel):
    density: float = 0.2
    duration: int = 20
    map: str = "STSCSTSCS"
    time: int = 0                  # start_seed (map randomization)
    mode: str = "monitor"          # "monitor" | "factory"
    daytime: str = "12:00"         # time-of-day string "HH:MM"
    render_pipeline: bool = False  # enable render pipeline (required for daytime lighting)
    inverse_traffic: bool = False  # oncoming traffic
    accident_prob: float = 0.0     # probability of road obstacles/accidents
    annotate: bool = False         # draw bounding boxes on video
    export_labels: bool = False    # export per-frame label JSON

@router.post("/simulation/generate")
async def generate_simulation_video(config: GenConfig, db: Session = Depends(get_db)):
    """
    On-Demand Video Generation (Factory Mode).
    Executes separate process to generate video.
    NO DEPENDENCY on MetaDrive Singleton.
    """
    print(f"INFO: Generation Request [{config.mode}]: {config}")
    
    # [MOCK MODE] For Demo / Monitor Page
    if config.mode == "monitor":
        print("INFO: Starting Mock Reconstruction (Dual View)...")
        await asyncio.sleep(2)
        return {
            "status": "success",
            "video_url_main": "/uploads/scene/simulation.mp4",
            "video_url_top": "/uploads/scene/demo.gif",
            "duration": config.duration,
        }
    
    # 2. Factory Mode (Standard Single View) - REAL GENERATION
    print(f"INFO: Starting Scenario Generation (Factory Mode): {config}")
    
    # 3. Factory Mode - In-Process Generation
    # [REF] Switch to direct import to avoid Subprocess Timeouts
    # [REF] Switch to direct import to avoid Subprocess Timeouts --> OBSOLETE
    # We now use Subprocess CLI exclusively for stability.
    # checking file existence instead of importing
    
    if not SIMULATION_SCRIPT.is_file():
         print(f"CRITICAL: Generation script not found at {SIMULATION_SCRIPT}")
         raise HTTPException(status_code=500, detail="Backend Misconfiguration: Gen Script Missing")

    try:
        # Use the venv Python with metadrive-main injected via PYTHONPATH
        PYTHON_EXE = sys.executable

        # Locate metadrive-main at the repository root.
        backend_root = str(BACKEND_ROOT)
        project_root = str(BACKEND_ROOT.parent.parent)
        metadrive_path = os.path.join(project_root, "metadrive-main")

        env = os.environ.copy()
        existing_pythonpath = env.get("PYTHONPATH", "")
        pythonpath_entries = [metadrive_path]
        if existing_pythonpath:
            pythonpath_entries.append(existing_pythonpath)
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_entries)
        # Normalize Python output to UTF-8. Native Panda3D messages can still
        # contain Windows code-page bytes, so decoding below remains tolerant.
        env["PYTHONIOENCODING"] = "utf-8"

        cmd = [
            PYTHON_EXE, "-u", "-m", SIMULATION_MODULE,
            "--density",      str(config.density),
            "--map",          config.map,
            "--duration",     str(config.duration),
            "--time",         str(config.time),
            "--view",         "main",
            "--daytime",      config.daytime,
            "--accident-prob", str(config.accident_prob),
        ]
        if config.render_pipeline:
            cmd.append("--render-pipeline")
        if config.inverse_traffic:
            cmd.append("--inverse-traffic")
        if config.annotate:
            cmd.append("--annotate")
        if config.export_labels:
            cmd.append("--export-labels")
        
        print(f"INFO: Executing Sim Command: {' '.join(cmd)}")
        
        loop = asyncio.get_running_loop()
        
        def run_sync_sim(c):
            return subprocess.run(
                c,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                env=env,
                cwd=backend_root,
                timeout=600,  # 最长 10 分钟，防止 MetaDrive 崩溃后永久阻塞
            )
            
        # Run in thread
        result = await loop.run_in_executor(None, run_sync_sim, cmd)
        
        # A reader-thread decoding failure can otherwise leave a stream as
        # None and hide the actual simulation result or error.
        out_str = (result.stdout or "").strip()
        err_str = (result.stderr or "").strip()
        
        if result.returncode != 0:
            print(f"CRITICAL: Sim Subprocess Failed (RC={result.returncode})")
            print(f"STDOUT: {out_str}")
            print(f"STDERR: {err_str}")
            error_detail = err_str or out_str or f"Process exited with code {result.returncode}"
            raise Exception(f"Simulation Failed: {error_detail[-500:]}")
            
        # Parse Result
        data_main = None
        if "JSON_START" in out_str:
            json_str = out_str.split("JSON_START")[1].split("JSON_END")[0].strip()
            data_main = json.loads(json_str)
        else:
            raise Exception("No JSON Output from Simulation Script")
        
        # [SUCCESS PATH]
        # Continue with URL construction...
        def path_to_url(path):
             if not path or not os.path.exists(path): return ""
             filename = os.path.basename(path)
             return f"/static/videos/generated/{filename}"
        
        url_main   = path_to_url(data_main.get("video_path"))
        thumb_main = path_to_url(data_main.get("thumbnail_path"))

        # Labels JSON (optional)
        labels_path = data_main.get("labels_path")
        labels_url  = ""
        if labels_path and os.path.exists(labels_path):
            labels_url = f"/static/videos/generated/{os.path.basename(labels_path)}"

        url_top   = url_main
        thumb_top = thumb_main

        if not url_main:
             raise HTTPException(status_code=500, detail="Generation Output Missing")

        response_data = {
            "status": "success",
            "video_url_main": url_main,
            "thumb_url_main": thumb_main,
            "video_url_top":  url_top,
            "thumb_url_top":  thumb_top,
            "labels_url":     labels_url,
            "meta": {
                "duration":   config.duration,
                "density":    config.density,
                "map":        config.map,
                "annotated":  config.annotate,
                "has_labels": bool(labels_url),
                "created_at": data_main.get("created_at"),
                "size_bytes": data_main.get("size_bytes"),
                "type":       "simulation",
                "id":         f"sim_{int(time.time())}"
            }
        }
        
        # Save to DB
        sim_id = response_data["meta"]["id"]
        db_record = SimulationRecord(
            id=sim_id,
            mapType=config.map,
            density=config.density,
            duration=config.duration,
            videoUrl=url_main,
            thumbUrl=thumb_main,
            sizeBytes=data_main.get("size_bytes"),
            status="completed",
            created_at=datetime.now(),
        )
        db.add(db_record)
        db.commit()
        
        return response_data

    except Exception as e:
        import traceback
        print(f"ERROR: In-Process Generation Failed: {e}")
        traceback.print_exc()
        # Only fallback if absolutely necessary, but for now let's show the real error
        raise HTTPException(status_code=500, detail=f"Engine Error: {str(e)}")

