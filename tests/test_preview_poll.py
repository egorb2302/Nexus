import asyncio
from threading import Event

import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeout

from nexus import api


def test_recovery_retries_after_pool_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    tried = Event()
    recovered = Event()

    def poll() -> None:
        if not tried.is_set():
            tried.set()
            raise PoolTimeout()
        recovered.set()

    async def verify() -> None:
        task = asyncio.create_task(api.recover_previews(0.01))
        try:
            assert await asyncio.to_thread(recovered.wait, 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    monkeypatch.setattr(api, "resume_previews", poll)
    asyncio.run(verify())
