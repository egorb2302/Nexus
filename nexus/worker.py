from threading import Event, Thread
from uuid import UUID

from celery import Celery
from sqlalchemy.exc import OperationalError

from .database import database
from .delivery import claim, finish, heartbeat
from .engine import Outcome
from .storage import Store

TASK = "nexus.deliver"
app = Celery("nexus", broker="redis://redis:6379/0")
app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    task_ignore_result=True,
    task_acks_late=True,
    task_time_limit=10,
    worker_prefetch_multiplier=1,
    worker_enable_remote_control=False,
    broker_transport_options={
        "visibility_timeout": 90,
        "socket_connect_timeout": 2,
        "socket_timeout": 3,
        "max_retries": 0,
    },
)


def renew(token: UUID, stop: Event) -> None:
    while not stop.wait(1):
        try:
            with database().begin() as conn:
                if not heartbeat(Store(conn), token):
                    return
        except OperationalError:
            continue


def deliver(delivery: str) -> None:
    with database().begin() as conn:
        attempt = claim(Store(conn), UUID(delivery))
    if attempt is None:
        return
    stop = Event()
    pulse = Thread(target=renew, args=(attempt.token, stop), daemon=True)
    pulse.start()
    transient = False
    try:
        result = attempt.work.evaluate()
    except TimeoutError, ConnectionError:
        transient = True
        result = Outcome("failed", error_code="temporary_failure")
    except Exception:
        result = Outcome("failed", error_code="handler_error")
    finally:
        stop.set()
        pulse.join()
    with database().begin() as conn:
        finish(Store(conn), attempt, result, transient=transient)


app.task(name=TASK)(deliver)
