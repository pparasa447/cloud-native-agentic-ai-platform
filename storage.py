"""SQL is authoritative. Redis provides expendable wake-up messages."""

import os
import time
import uuid
import json
import hashlib
from sqlalchemy import (
    create_engine,
    Column,
    String,
    Text,
    Integer,
    BigInteger,
    MetaData,
    Table,
    select,
    update,
    or_,
    and_,
    func,
)
from sqlalchemy.exc import IntegrityError

engine = create_engine(
    os.getenv("DATABASE_URL", "sqlite:///jobs.db"), pool_pre_ping=True
)
meta = MetaData()
jobs = Table(
    "jobs",
    meta,
    Column("id", String(32), primary_key=True),
    Column("idem", String(120), unique=True, nullable=False),
    Column("digest", String(64)),
    Column("body", Text),
    Column("state", String(16), index=True),
    Column("attempts", Integer),
    Column("lease", BigInteger),
    Column("owner", String(32)),
    Column("result", Text),
)


events = Table(
    "job_events",
    meta,
    Column("seq", Integer, primary_key=True),
    Column("job_id", String(32), index=True, nullable=False),
    Column("at", BigInteger, nullable=False),
    Column("kind", String(40), nullable=False),
    Column("attempt", Integer, nullable=False),
)


def record(db, uid, kind, attempt, now):
    db.execute(events.insert().values(job_id=uid, kind=kind, attempt=attempt, at=now))


def history(uid):
    with engine.connect() as db:
        q = (
            select(events.c.seq, events.c.at, events.c.kind, events.c.attempt)
            .where(events.c.job_id == uid)
            .order_by(events.c.seq)
        )
        return [dict(row) for row in db.execute(q).mappings()]


def init():
    meta.create_all(engine)


def submit(key, body):
    digest = hashlib.sha256(body.encode()).hexdigest()
    uid = uuid.uuid4().hex
    try:
        with engine.begin() as db:
            db.execute(
                jobs.insert().values(
                    id=uid,
                    idem=key,
                    digest=digest,
                    body=body,
                    state="queued",
                    attempts=0,
                    lease=0,
                )
            )
            record(db, uid, "submitted", 0, int(time.time()))
        return uid, True
    except IntegrityError:
        with engine.connect() as db:
            existing = db.execute(select(jobs).where(jobs.c.idem == key)).one()
            if existing.digest != digest:
                raise ValueError("Idempotency key already used for another request")
            return existing.id, False


def get(uid):
    with engine.connect() as db:
        row = db.execute(select(jobs).where(jobs.c.id == uid)).first()
    if row:
        return dict(
            id=row.id,
            state=row.state,
            attempts=row.attempts,
            result=json.loads(row.result) if row.result else None,
        )


def claim(now=None):
    now = int(time.time()) if now is None else now
    c = jobs.c
    expired = and_(c.state == "running", c.lease <= now)
    ready = or_(and_(c.state == "queued", c.lease <= now), expired)
    with engine.begin() as db:
        dead = (
            update(jobs)
            .where(expired, c.attempts >= 3)
            .values(state="failed", owner=None)
            .returning(c.id)
        )
        for uid in db.execute(dead).scalars().all():
            record(db, uid, "lease_exhausted", 3, now)
        q = (
            select(jobs)
            .where(ready, c.attempts < 3)
            .order_by(c.lease, c.attempts, c.id)
            .limit(1)
        )
        if engine.dialect.name == "postgresql":
            q = q.with_for_update(skip_locked=True)
        item = db.execute(q).first()
        if not item:
            return None
        token = uuid.uuid4().hex
        changed = db.execute(
            update(jobs)
            .where(c.id == item.id, ready, c.attempts == item.attempts)
            .values(
                state="running", owner=token, lease=now + 120, attempts=c.attempts + 1
            )
        )
        if changed.rowcount:
            record(
                db,
                item.id,
                "reclaimed" if item.state == "running" else "started",
                item.attempts + 1,
                now,
            )
            return item.id, token, item.body


def finish(uid, token, result, now=None):
    now = int(time.time()) if now is None else now
    c = jobs.c
    with engine.begin() as db:
        active = and_(
            c.id == uid, c.owner == token, c.state == "running", c.lease > now
        )
        attempts = db.execute(select(c.attempts).where(active)).scalar()
        if attempts is None:
            return False
        q = update(jobs).where(active)
        if result is None:
            retry = attempts < 3
            kind = "retry_scheduled" if retry else "failed"
            q = q.values(
                state="queued" if retry else "failed",
                owner=None,
                lease=now + 2**attempts if retry else 0,
            )
        else:
            kind = "done"
            q = q.values(state="done", owner=None, lease=0, result=json.dumps(result))
        if db.execute(q).rowcount != 1:
            return False
        record(db, uid, kind, attempts, now)
        return True


def transition(uid, action):
    """Atomic, conditional cancellation or manual redrive of failed work."""
    c = jobs.c
    if action == "cancel":
        q = (
            update(jobs)
            .where(c.id == uid, c.state.in_(["queued", "running"]))
            .values(state="cancelled", owner=None, lease=0)
        )
    elif action == "redrive":
        q = (
            update(jobs)
            .where(c.id == uid, c.state == "failed")
            .values(state="queued", attempts=0, owner=None, lease=0, result=None)
        )
    else:
        raise ValueError("unknown action")
    with engine.begin() as db:
        attempt = db.execute(q.returning(c.attempts)).scalar_one_or_none()
        if attempt is None:
            return False
        record(db, uid, action, attempt, int(time.time()))
        return True


def failed(limit):
    with engine.connect() as db:
        c = jobs.c
        q = (
            select(c.id, c.attempts)
            .where(c.state == "failed")
            .order_by(c.id)
            .limit(limit)
        )
        return [dict(r) for r in db.execute(q).mappings()]


def counts():
    with engine.connect() as db:
        return dict(
            db.execute(select(jobs.c.state, func.count()).group_by(jobs.c.state)).all()
        )


def event_counts():
    with engine.connect() as db:
        return dict(
            db.execute(
                select(events.c.kind, func.count()).group_by(events.c.kind)
            ).all()
        )
