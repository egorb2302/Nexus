import os
from threading import Event, Thread

import uvicorn
from alembic import command
from alembic.config import Config

from .schedules import poll

if __name__ == "__main__":
    command.upgrade(Config("alembic.ini"), "head")
    stop = Event()
    scheduler = Thread(target=poll, args=(stop,), daemon=True)
    if os.getenv("NEXUS_QUEUE") == "1":
        scheduler.start()
    try:
        uvicorn.run(
            "nexus.api:app",
            host=os.getenv("NEXUS_BIND", "127.0.0.1"),
            port=3730,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    finally:
        stop.set()
        if scheduler.is_alive():
            scheduler.join(timeout=10)
