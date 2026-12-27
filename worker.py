import logging
import storage
import broker
from agent import triage


def step(handler=triage):
    work = storage.claim()
    if not work:
        return False
    uid, owner, body = work
    try:
        result = handler(body)
    except Exception as exc:
        logging.warning("job %s failed: %s", uid, type(exc).__name__)
        result = None
    storage.finish(uid, owner, result)
    return True


if __name__ == "__main__":
    storage.init()
    while True:
        if not step():
            broker.wait()
