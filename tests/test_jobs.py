import os
import pytest
import fakeredis
from sqlalchemy import create_engine
from fastapi.testclient import TestClient
import api, broker, storage, worker
from agent import triage

KEY = "test-only-" + "x" * 24
HEAD = {"X-API-Key": KEY, "Idempotency-Key": "run-1"}
BODY = {"log": "worker timeout\nHTTP 503"}


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("API_KEY", KEY)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    db = create_engine("sqlite:///" + str(tmp_path / "test.db"))
    monkeypatch.setattr(storage, "engine", db)
    monkeypatch.setattr(broker, "queue", fakeredis.FakeRedis())
    storage.init()
    yield
    storage.meta.drop_all(db)
    db.dispose()


def test_lifecycle():
    with TestClient(api.app) as c:
        assert c.post("/jobs", json=BODY).status_code == 401
        job = c.post("/jobs", headers=HEAD, json=BODY).json()
        assert broker.queue.llen("triage:wake") == 1
        assert c.post("/jobs", headers=HEAD, json=BODY).json() == dict(
            job, created=False
        )
        assert c.post("/jobs", headers=HEAD, json={"log": "changed"}).status_code == 409
        assert worker.step()
        r = c.get("/jobs/" + job["id"], headers=HEAD).json()
        assert r["state"] == "done" and len(r["result"]["findings"]) == 2
        assert 'state="done"} 1' in c.get("/metrics", headers=HEAD).text
        assert not worker.step()


def test_reclaim():
    uid, _ = storage.submit("a", "sample")
    first = storage.claim(1)
    assert storage.claim(120) is None
    next_owner = storage.claim(121)
    assert not storage.finish(uid, first[1], {}, 122)
    assert storage.finish(uid, next_owner[1], {}, 122)


def test_exhaustion(monkeypatch):
    uid, _ = storage.submit("a", "sample")
    for t in [10, 12, 16]:
        monkeypatch.setattr(storage.time, "time", lambda: t)
        assert worker.step(lambda _: 1 / 0)
    assert storage.get(uid)["state"] == "failed" and not worker.step()


def test_crash_limit():
    uid, _ = storage.submit("a", "sample")
    for t in (0, 121, 242):
        assert storage.claim(t)
    assert storage.claim(370) is None
    assert storage.get(uid)["state"] == "failed"


@pytest.mark.parametrize(
    "refs,accepted", [([1], True), ([2], False), ([], False), ([True], False)]
)
def test_check(refs, accepted):
    result = triage(
        "deadlock", lambda f: {"check": "inspect transactions", "rows": refs}
    )
    assert ("suggestion" in result) == accepted


def test_no_signal():
    assert triage("all clear", lambda _: 1 / 0)["findings"] == []


def test_poll_fallback(monkeypatch):
    monkeypatch.setattr(broker, "queue", None)
    with TestClient(api.app) as client:
        assert client.post("/jobs", json=BODY, headers=HEAD).status_code == 202
        assert worker.step()


def test_backoff_and_expiry():
    uid, _ = storage.submit("a", "sample")
    first = storage.claim(0)
    assert storage.finish(uid, first[1], None, 1)
    assert storage.claim(2) is None
    second = storage.claim(3)
    assert storage.finish(uid, second[1], None, 4)
    assert storage.claim(7) is None
    third = storage.claim(8)
    assert not storage.finish(uid, third[1], {}, 128)
    storage.claim(129)
    assert storage.history(uid)[-1]["kind"] == "lease_exhausted"


def test_cancel_fences_owner():
    with TestClient(api.app) as client:
        uid, _ = storage.submit("test", "PRIVATE INCIDENT")
        _, token, _ = storage.claim()
        assert client.post(f"/jobs/{uid}/cancel", headers=HEAD).status_code == 200
        assert not storage.finish(uid, token, {"answer": 1})
        assert client.post(f"/jobs/{uid}/redrive", headers=HEAD).status_code == 409
        r = client.get(f"/jobs/{uid}/events", headers=HEAD)
        assert [e["kind"] for e in r.json()] == ["submitted", "started", "cancel"]
        assert "PRIVATE" not in r.text and token not in r.text


def test_dead_letter_redrive():
    with TestClient(api.app) as client:
        uid, _ = storage.submit("a", "private")
        for t in [0, 121, 242, 363]:
            storage.claim(t)
        assert client.get("/dead-letter", headers=HEAD).json() == [
            {"id": uid, "attempts": 3}
        ]
        assert client.post(f"/jobs/{uid}/redrive", headers=HEAD).status_code == 200
        assert client.post(f"/jobs/{uid}/redrive", headers=HEAD).status_code == 409
        assert worker.step()
        assert storage.get(uid)["attempts"] == 1
        assert client.get("/dead-letter", headers=HEAD).json() == []
        assert 'kind="redrive"' in client.get("/metrics", headers=HEAD).text


def test_transaction_rollback(monkeypatch):
    def fail(*args):
        raise RuntimeError("simulated journal error")

    uid, _ = storage.submit("key", "log")
    monkeypatch.setattr(storage, "record", fail)
    with pytest.raises(RuntimeError):
        storage.claim()
    assert storage.get(uid)["state"] == "queued"


def test_access():
    with TestClient(api.app) as c:
        assert c.get("/ready").status_code == 200
        assert c.get("/dead-letter").status_code == 401
        assert c.get("/jobs/a/events").status_code == 401
        assert c.post("/jobs/a/redrive").status_code == 401
        assert c.get("/dead-letter?limit=101", headers=HEAD).status_code == 422
