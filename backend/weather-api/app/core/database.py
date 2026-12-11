import os
from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = os.getenv("MYSQL_PORT", "3306")
MYSQL_DB = os.getenv("MYSQL_DB", "metaweb")

SQLALCHEMY_DATABASE_URL = (
    f"mysql+pymysql://{MYSQL_USER}:{MYSQL_PASSWORD}"
    f"@{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}"
    f"?charset=utf8mb4"
)

engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# --- Redis Configuration ---
redis_client = None

class LazyRedis:
    """Lazy wrapper for Redis client to prevent startup blocking."""
    def __init__(self):
        self._client = None
        self._attempted = False

    def _ensure_connected(self):
        if self._attempted:
            return self._client
        self._attempted = True
        try:
            import redis
            host = os.getenv("REDIS_HOST", "localhost")
            port = int(os.getenv("REDIS_PORT", "6379"))
            client = redis.Redis(host=host, port=port, db=0, decode_responses=True)
            client.ping()
            print(f"Redis connected at {host}:{port}")
            self._client = client
        except ImportError:
            print("WARNING: 'redis' module not found. Caching disabled.")
        except Exception as e:
            print(f"WARNING: Redis connection failed: {e}. Caching disabled.")
            self._client = None
        return self._client

    def __getattr__(self, name):
        client = self._ensure_connected()
        if client:
            return getattr(client, name)
        return self._dummy_op

    def _dummy_op(self, *args, **kwargs):
        return None

redis_client = LazyRedis()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    from app.models import models  # noqa: F401
    from app.models import inspection  # noqa: F401
    from app.services.inspection_agent import knowledge_revision  # noqa: F401
    from app.models import event_simulation  # noqa: F401
    from app.models import traffic_agent
    from app.models import traffic_situation
    from app.models import tunnel_environment  # noqa: F401
    from app.models import tunnel_monitoring  # noqa: F401
    Base.metadata.create_all(bind=engine)
    traffic_agent.ensure_investigation_schema(engine)
    traffic_situation.ensure_congestion_sample_schema(engine)
    # create_all() does not add columns to an existing table.  Keep upgrades
    # compatible with databases created before event video evidence existed.
    columns = {column["name"] for column in inspect(engine).get_columns("events")}
    if "video_path" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE events ADD COLUMN video_path VARCHAR(500) NULL")
            )
        print("Database migration applied: events.video_path")
    user_columns = {column["name"] for column in inspect(engine).get_columns("users")}
    if "is_active" not in user_columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"))
    print("Database tables initialized.")
