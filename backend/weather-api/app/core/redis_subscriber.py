import json
import asyncio
from app.core.database import SessionLocal, redis_client
from app.models.models import Event as EventModel
from datetime import datetime

async def start_redis_subscriber():
    """
    Background worker: listens on Redis 'events_channel' and saves events to MySQL.
    Mirrors Java RedisSubscriber logic.
    """
    client = redis_client._ensure_connected()
    if not client:
        print("WARNING: Redis not available, subscriber won't start.")
        return

    print("INFO: Started Python Redis Subscriber loop.")
    pubsub = client.pubsub()
    pubsub.subscribe("events_channel")

    while True:
        message = pubsub.get_message(ignore_subscribe_messages=True)
        if message:
            try:
                data = json.loads(message["data"])
                db = SessionLocal()
                try:
                    db_event = EventModel(
                        type=data.get("type", "info"),
                        title=data.get("title", "Redis Event"),
                        description=data.get("description", ""),
                        device_id=data.get("deviceId", ""),
                        timestamp=datetime.now(),
                        snapshot_path=data.get("snapshotPath", ""),
                        video_path=data.get("videoPath"),
                        meta_data=data.get("metaData", {}),
                    )
                    db.add(db_event)
                    db.commit()
                except Exception as e:
                    print(f"ERROR saving Redis event: {e}")
                finally:
                    db.close()
            except Exception as e:
                print(f"ERROR parsing Redis message: {e}")
        await asyncio.sleep(0.1)
