"""Send a synthetic incident to an already running local service."""

import os
import time
import uuid
import httpx

with httpx.Client(
    trust_env=False,
    base_url="http://127.0.0.1:8000",
    headers={"X-API-Key": os.environ["API_KEY"]},
) as client:
    req = client.post(
        "/jobs",
        headers={"Idempotency-Key": uuid.uuid4().hex},
        json={"log": "queue lag\nHTTP 503"},
    )
    req.raise_for_status()
    for _ in range(30):
        job = client.get("/jobs/" + req.json()["id"]).raise_for_status().json()
        if job["state"] == "done" and len(job["result"]["findings"]) == 2:
            print(job)
            break
        time.sleep(1)
    else:
        raise SystemExit("Worker did not complete")
