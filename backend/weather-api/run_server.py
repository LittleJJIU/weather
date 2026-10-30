import uvicorn
import os
import sys
import asyncio
import argparse
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

# [CRITICAL] FORCE WINDOWS PROACTOR EVENT LOOP
# This MUST run before any async loop starts.
# Solves "NotImplementedError" in subprocess on Windows.
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    print("INFO: Enforced WindowsProactorEventLoopPolicy (Entry Script)")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Start the Weather API server.")
    parser.add_argument("--reload", action=argparse.BooleanOptionalAction, default=True,
                        help="Automatically reload backend code (enabled by default).")
    args = parser.parse_args()
    # Keep cwd-relative runtime files inside this service from any launcher.
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    # Ensure backend root is in PYTHONPATH
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    
    print("INFO: Starting MetaWebSystem Backend via Custom Runner...")
    
    # Run Uvicorn Programmatically
    # We use loop="asyncio" to respect the policy we just set.
    uvicorn.run(
        "app.main:app", 
        host="0.0.0.0", 
        port=int(os.getenv("WEATHER_API_PORT", "8002")),
        reload=args.reload,
        log_level="info",
        loop="asyncio" 
    )
