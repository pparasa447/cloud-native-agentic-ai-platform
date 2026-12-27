import os
import secrets
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel,Field
import storage
import broker


@asynccontextmanager
async def lifespan(app):
    if len(os.getenv("API_KEY",""))<24:
        raise RuntimeError("Set API_KEY to a random secret of at least 24 characters")
    storage.init()
    yield


app=FastAPI(title="Incident triage",lifespan=lifespan)


def auth(x_api_key:str=Header(default="")):
    if not secrets.compare_digest(x_api_key.encode(),os.environ["API_KEY"].encode()):
        raise HTTPException(401,"Invalid key")


class Incident(BaseModel):
    log:str=Field(min_length=1,max_length=20000)


@app.get("/health")
def health():
    return {"alive":True}


@app.post("/jobs",status_code=202,dependencies=[Depends(auth)])
def submit(data:Incident,idempotency_key:str=Header(min_length=1,max_length=120)):
    try:
        uid,fresh=storage.submit(idempotency_key,data.log)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    if fresh:
        broker.notify()
    return {"id":uid,"created":fresh}


@app.get("/jobs/{uid}",dependencies=[Depends(auth)])
def read(uid:str):
    job=storage.get(uid)
    if job is None:
        raise HTTPException(404,"Unknown job")
    return job


@app.get("/metrics",dependencies=[Depends(auth)],response_class=PlainTextResponse)
def metrics():
    counts=storage.counts()
    return "".join(f'triage_jobs{{state="{s}"}} {counts.get(s,0)}\n' for s in ("queued","running","done","failed"))
