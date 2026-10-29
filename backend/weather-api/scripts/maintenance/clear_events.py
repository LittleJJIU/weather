import sys
import os
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import SessionLocal, redis_client
from app.models.models import Event
from sqlalchemy import text

def clear_events():
    print(">>> Starting Event Cleanup...")
    
    # 1. Clear MySQL Database
    try:
        db = SessionLocal()
        # Delete all events
        num_deleted = db.query(Event).delete()
        
        # Reset Auto Increment (Optional, but good for clean slate)
        try:
            db.execute(text("ALTER TABLE events AUTO_INCREMENT = 1"))
        except Exception:
            pass # Might fail on some DBs, ignore

        db.commit()
        print(f"[MySQL] Deleted {num_deleted} records from 'events' table.")
        db.close()
    except Exception as e:
        print(f"[MySQL] Error: {e}")

    # 2. Clear Redis Cache
    if redis_client:
        try:
            redis_client.delete("dashboard:recent_events")
            print("[Redis] Cleared 'dashboard:recent_events' cache.")
        except Exception as e:
            print(f"[Redis] Error: {e}")
    else:
        print("[Redis] Client not initialized, skipping.")

    # 3. Clear Static Images
    static_events_dir = str(BACKEND_ROOT / "app" / "static" / "events")
    if os.path.exists(static_events_dir):
        count = 0
        try:
            for filename in os.listdir(static_events_dir):
                file_path = os.path.join(static_events_dir, filename)
                if os.path.isfile(file_path) or os.path.islink(file_path):
                    os.unlink(file_path)
                    count += 1
            print(f"[Files] Deleted {count} images from '{static_events_dir}'.")
        except Exception as e:
            print(f"[Files] Error deleting files: {e}")
    else:
        print(f"[Files] Directory '{static_events_dir}' does not exist, skipping.")

    print(">>> Cleanup Completed Successfully.")

if __name__ == "__main__":
    clear_events()
