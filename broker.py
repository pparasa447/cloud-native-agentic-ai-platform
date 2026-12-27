import os
import time
from redis import Redis, RedisError

url = os.getenv("REDIS_URL")
queue = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=4) if url else None


def notify():
    if queue is not None:
        try:
            queue.pipeline().lpush("triage:wake", "1").ltrim(
                "triage:wake", 0, 99
            ).execute()
        except RedisError:
            pass  # SQL polling recovers missed notifications


def wait():
    if queue is not None:
        try:
            queue.brpop("triage:wake", timeout=2)
            return
        except RedisError:
            pass
    time.sleep(1)
