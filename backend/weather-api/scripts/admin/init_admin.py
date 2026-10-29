"""Run once to create the default admin user."""
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import SessionLocal
from app.models.models import User
from app.core.security import get_password_hash

db = SessionLocal()
if not db.query(User).filter(User.username == "admin").first():
    db.add(User(username="admin", hashed_password=get_password_hash("admin"), role="admin"))
    db.commit()
    print("Admin user created. username=admin password=admin")
else:
    print("Admin user already exists.")
db.close()
