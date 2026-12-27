"""SQL is authoritative. Redis provides expendable wake-up messages."""
import os
import time
import uuid
import json
import hashlib
from sqlalchemy import create_engine, Column, String, Text, Integer, BigInteger, MetaData, Table, select, update, or_, and_, func
from sqlalchemy.exc import IntegrityError

engine = create_engine(os.getenv("DATABASE_URL","sqlite:///jobs.db"),pool_pre_ping=True)
meta = MetaData()
jobs = Table("jobs",meta,
    Column("id",String(32),primary_key=True),
    Column("idem",String(120),unique=True,nullable=False),
    Column("digest",String(64)), Column("body",Text),
    Column("state",String(16),index=True), Column("attempts",Integer),
    Column("lease",BigInteger),Column("owner",String(32)),Column("result",Text))


def init():
    meta.create_all(engine)


def submit(key,body):
    digest = hashlib.sha256(body.encode()).hexdigest()
    uid = uuid.uuid4().hex
    try:
        with engine.begin() as db:
            db.execute(jobs.insert().values(id=uid,idem=key,digest=digest,body=body,
                                           state="queued",attempts=0,lease=0))
        return uid,True
    except IntegrityError:
        with engine.connect() as db:
            existing=db.execute(select(jobs).where(jobs.c.idem==key)).one()
            if existing.digest != digest:
                raise ValueError("Idempotency key already used for another request")
            return existing.id,False


def get(uid):
    with engine.connect() as db:
        row=db.execute(select(jobs).where(jobs.c.id==uid)).first()
    if row:
        return dict(id=row.id,state=row.state,attempts=row.attempts,
                    result=json.loads(row.result) if row.result else None)


def claim(now=None):
    now=int(time.time()) if now is None else now
    c=jobs.c
    expired=and_(c.state=="running",c.lease<=now)
    ready=or_(c.state=="queued",expired)
    with engine.begin() as db:
        db.execute(update(jobs).where(expired,c.attempts>=3).values(state="failed",owner=None))
        q=select(jobs).where(ready,c.attempts<3).order_by(c.attempts,c.id).limit(1)
        if engine.dialect.name=="postgresql":
            q=q.with_for_update(skip_locked=True)
        item=db.execute(q).first()
        if not item:
            return None
        token=uuid.uuid4().hex
        changed=db.execute(update(jobs).where(c.id==item.id,ready,c.attempts==item.attempts)
                           .values(state="running",owner=token,lease=now+120,attempts=c.attempts+1))
        return (item.id,token,item.body) if changed.rowcount else None


def finish(uid,token,result):
    c=jobs.c
    with engine.begin() as db:
        q=update(jobs).where(c.id==uid,c.owner==token,c.state=="running")
        if result is None:
            attempts=db.execute(select(c.attempts).where(c.id==uid)).scalar()
            q=q.values(state="failed" if attempts>=3 else "queued",owner=None)
        else:
            q=q.values(state="done",owner=None,result=json.dumps(result))
        return db.execute(q).rowcount==1


def counts():
    with engine.connect() as db:
        return dict(db.execute(select(jobs.c.state,func.count()).group_by(jobs.c.state)).all())
