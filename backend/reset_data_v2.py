import sys
import os

# Add backend to path so we can import app modules
sys.path.append(os.path.join(os.path.dirname(__file__), "app"))

try:
    # Try importing redis directly if available
    import redis
    r = redis.Redis(host='localhost', port=6379, db=0)
    r.delete("dashboard:recent_events")
    # Delete all stats keys
    keys = r.keys("stats:*")
    if keys:
        r.delete(*keys)
    print("Redis Cleared Successfully via direct redis import.")
except Exception as e:
    print(f"Direct redis import failed: {e}")
    print("Trying to use app.core.database redis_client logic...")
    # This might fail if app isnt fully initialized, but worth a shot
    pass
