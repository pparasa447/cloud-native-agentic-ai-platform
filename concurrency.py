"""Exercise the real HTTP service, SQL and workers against a disposable deployment."""

import os
import time
import uuid
import json
import httpx
from concurrent.futures import ThreadPoolExecutor
from collections import Counter


def run():
    group = uuid.uuid4().hex
    url = os.getenv("LAB_URL", "http://127.0.0.1:8000")
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError("Use a loopback service")
    started = time.monotonic()
    with httpx.Client(
        base_url=url,
        trust_env=False,
        headers={"X-API-Key": os.environ["API_KEY"]},
        timeout=10,
    ) as c:

        def submit(index):
            h = {"Idempotency-Key": f"{group}-{index}"}
            return (
                c.post("/jobs", headers=h, json={"log": "HTTP 503\nqueue lag"})
                .raise_for_status()
                .json()
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(submit, [0] * 8 + list(range(1, 25))))
        ids = {r["id"] for r in responses}
        assert len(ids) == 25 and sum(r["created"] for r in responses) == 25
        pending = set(ids)
        while pending and time.monotonic() - started < 60:
            for uid in list(pending):
                row = c.get("/jobs/" + uid).raise_for_status().json()
                if row["state"] == "done":
                    assert row["attempts"] == 1 and len(row["result"]["findings"]) == 2
                    pending.remove(uid)
            if pending:
                time.sleep(0.2)
        assert not pending, "Timed out waiting for the workers"
        totals = Counter()
        for uid in ids:
            events = c.get(f"/jobs/{uid}/events").raise_for_status().json()
            kinds = [e["kind"] for e in events]
            assert kinds == ["submitted", "started", "done"]
            totals.update(kinds)
        print(json.dumps(dict(requests=len(responses), unique=len(ids), events=totals)))


if __name__ == "__main__":
    run()
