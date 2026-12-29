import os

import uvicorn
from alembic import command
from alembic.config import Config

if __name__ == "__main__":
    command.upgrade(Config("alembic.ini"), "head")
    uvicorn.run(
        "nexus.api:app", host=os.getenv("NEXUS_BIND", "127.0.0.1"), port=3730, access_log=False
    )
