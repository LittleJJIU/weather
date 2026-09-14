
import sys
import os

# Add backend to path so we can import app modules
sys.path.append(os.path.join(os.path.dirname(__file__), "app"))

from sqlalchemy import create_engine, MetaData
from sqlalchemy.orm import sessionmaker
from app.core.database import SessionLocal, engine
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
