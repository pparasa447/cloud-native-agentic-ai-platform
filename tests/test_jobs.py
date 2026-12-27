import os
import pytest
import fakeredis
from sqlalchemy import create_engine
from fastapi.testclient import TestClient
import api,broker,storage,worker
from agent import triage

KEY="test-only-"+"x"*24
HEAD={"X-API-Key":KEY,"Idempotency-Key":"run-1"}
BODY={"log":"worker timeout\nHTTP 503"}


@pytest.fixture(autouse=True)
def environment(tmp_path,monkeypatch):
    monkeypatch.setenv("API_KEY",KEY)
    monkeypatch.delenv("OLLAMA_MODEL",raising=False)
    db=create_engine("sqlite:///"+str(tmp_path/"test.db"))
    monkeypatch.setattr(storage,"engine",db)
    monkeypatch.setattr(broker,"queue",fakeredis.FakeRedis())
    storage.init()
    yield
    storage.meta.drop_all(db)
    db.dispose()


def test_lifecycle():
    with TestClient(api.app) as c:
        assert c.post("/jobs",json=BODY).status_code==401
        job=c.post("/jobs",headers=HEAD,json=BODY).json()
        assert broker.queue.llen("triage:wake")==1
        assert c.post("/jobs",headers=HEAD,json=BODY).json()==dict(job,created=False)
        assert c.post("/jobs",headers=HEAD,json={"log":"changed"}).status_code==409
        assert worker.step()
        r=c.get("/jobs/"+job["id"],headers=HEAD).json()
        assert r["state"]=="done" and len(r["result"]["findings"])==2
        assert 'state="done"} 1' in c.get("/metrics",headers=HEAD).text
        assert not worker.step()


def test_reclaim():
    uid,_=storage.submit("a","sample")
    first=storage.claim(1)
    assert storage.claim(120) is None
    next_owner=storage.claim(121)
    assert not storage.finish(uid,first[1],{})
    assert storage.finish(uid,next_owner[1],{})


def test_exhaustion():
    uid,_=storage.submit("a","sample")
    for _ in range(3):
        assert worker.step(lambda _:1/0)
    assert storage.get(uid)["state"]=="failed" and not worker.step()


def test_crash_limit():
    uid,_=storage.submit("a","sample")
    for t in (0,121,242):
        assert storage.claim(t)
    assert storage.claim(370) is None
    assert storage.get(uid)["state"]=="failed"


@pytest.mark.parametrize("refs,accepted",[([1],True),([2],False),([],False),([True],False)])
def test_check(refs,accepted):
    result=triage("deadlock",lambda f:{"check":"inspect transactions","rows":refs})
    assert ("suggestion" in result)==accepted


def test_no_signal():
    assert triage("all clear",lambda _:1/0)["findings"]==[]


def test_poll_fallback(monkeypatch):
    monkeypatch.setattr(broker,"queue",None)
    with TestClient(api.app) as client:
        assert client.post("/jobs",json=BODY,headers=HEAD).status_code==202
        assert worker.step()
