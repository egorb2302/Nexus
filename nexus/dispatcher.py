import logging
from time import sleep

from kombu.exceptions import OperationalError as BrokerError
from sqlalchemy.exc import OperationalError

from .database import database
from .delivery import reserve
from .storage import Store
from .worker import TASK, app


def dispatch() -> bool:
    with database().begin() as conn:
        delivery = reserve(Store(conn))
    if delivery is None:
        return False
    app.send_task(TASK, args=[str(delivery)], ignore_result=True, retry=False)
    return True


def main() -> None:
    while True:
        try:
            if not dispatch():
                sleep(0.25)
        except BrokerError, OSError, OperationalError:
            logging.warning("Delivery unavailable. Retrying from the PostgreSQL outbox.")
            sleep(1)


if __name__ == "__main__":
    main()
