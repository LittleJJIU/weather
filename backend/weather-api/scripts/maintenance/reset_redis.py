
import redis
import os

try:
    r = redis.Redis(host='localhost', port=6379, db=0)
    
    # 1. Clear Dashboard Events
    r.delete("dashboard:recent_events")
    print("Deleted dashboard:recent_events")
    
    # 2. Clear Stats
    keys = r.keys("stats:*")
    if keys:
        r.delete(*keys)
        print(f"Deleted {len(keys)} stats keys")
        
    print("Redis Cleared Successfully.")
except Exception as e:
    print(f"Redis Error: {e}")

# Note: Static files were deleted via shell command
