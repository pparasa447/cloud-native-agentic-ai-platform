import os
import secrets
from contextlib import asynccontextmanager
from fastapi import Query, FastAPI, Header, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
import storage
import broker


@asynccontextmanager
async def lifespan(app):
    if len(os.getenv("API_KEY", "")) < 24:
        raise RuntimeError("Set API_KEY to a random secret of at least 24 characters")
    storage.init()
    yield


app = FastAPI(title="Incident triage", lifespan=lifespan)


def auth(x_api_key: str = Header(default="")):
    if not secrets.compare_digest(x_api_key.encode(), os.environ["API_KEY"].encode()):
        raise HTTPException(401, "Invalid key")


class Incident(BaseModel):
    log: str = Field(min_length=1, max_length=20000)


@app.get("/health")
def health():
    return {"alive": True}


@app.post("/jobs", status_code=202, dependencies=[Depends(auth)])
def submit(data: Incident, idempotency_key: str = Header(min_length=1, max_length=120)):
    try:
        uid, fresh = storage.submit(idempotency_key, data.log)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if fresh:
        broker.notify()
    return {"id": uid, "created": fresh}


@app.get("/jobs/{uid}", dependencies=[Depends(auth)])
def read(uid: str):
    job = storage.get(uid)
    if job is None:
        raise HTTPException(404, "Unknown job")
    return job


@app.get("/metrics", dependencies=[Depends(auth)], response_class=PlainTextResponse)
def metrics():
    counts = storage.counts()
    gauges = "".join(
        f'triage_jobs{{state="{s}"}} {counts.get(s, 0)}\n'
        for s in ("queued", "running", "done", "failed", "cancelled")
    )
    return gauges + "".join(
        f'triage_transitions_total{{kind="{k}"}} {v}\n'
        for k, v in storage.event_counts().items()
    )


@app.get("/ready")
def ready():
    from sqlalchemy.exc import SQLAlchemyError

    try:
        with storage.engine.connect() as db:
            db.execute(storage.select(storage.jobs.c.id).limit(1))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Database unavailable") from exc
    return {"ready": True}


@app.get("/dead-letter", dependencies=[Depends(auth)])
def dead_letter(limit: int = Query(default=25, ge=1, le=100)):
    return storage.failed(limit)


@app.get("/jobs/{uid}/events", dependencies=[Depends(auth)])
def timeline(uid: str):
    if storage.get(uid) is None:
        raise HTTPException(404, "Unknown job")
    return storage.history(uid)


@app.post("/jobs/{uid}/{action}", dependencies=[Depends(auth)])
def change(uid: str, action: str):
    if action not in ("cancel", "redrive") or storage.get(uid) is None:
        raise HTTPException(404, "Unknown job or action")
    if not storage.transition(uid, action):
        raise HTTPException(409, "Invalid state transition")
    if action == "redrive":
        broker.notify()
    return {"id": uid, "action": action}
