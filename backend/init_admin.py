"""Run once to create the default admin user."""
import sys, os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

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
