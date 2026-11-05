
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import SessionLocal
from app.models.models import Event, TrafficStats

def reset_db_events():
    db = SessionLocal()
    try:
        # Delete All Events
        num_deleted = db.query(Event).delete()
        # Delete All Stats
        num_stats = db.query(TrafficStats).delete()
        
        db.commit()
        print(f"DELETED {num_deleted} Events from DB.")
        print(f"DELETED {num_stats} Stats from DB.")
    except Exception as e:
        print(f"DB Error: {e}")
        db.rollback()
    finally:
        db.close()

if __name__ == "__main__":
    print("Resetting DB Data...")
    reset_db_events()
