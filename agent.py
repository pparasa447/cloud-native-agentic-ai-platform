"""Bounded incident triage. No command execution or autonomous remediation."""

import json
import os
from urllib import request
from urllib.parse import urlparse

GUIDES = {
    "database": (
        ("connection pool", "deadlock", "sql timeout"),
        "Compare connection occupancy and query duration.",
    ),
    "queue": (
        ("queue lag", "backlog", "worker timeout"),
        "Check oldest pending job and worker availability.",
    ),
    "api": (
        ("http 503", "http 500", "gateway timeout"),
        "Correlate request latency with upstream health.",
    ),
}


def local_model(context):
    base = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
    if urlparse(base).scheme not in ("http", "https"):
        raise ValueError("Expected HTTP model endpoint")
    payload = dict(
        model=os.environ["OLLAMA_MODEL"],
        stream=False,
        format="json",
        prompt="Suggest one check. Return JSON with check (string) and rows (integer array). "
        + json.dumps(context),
        options={"temperature": 0, "num_predict": 200},
    )
    req = request.Request(
        base.rstrip("/") + "/api/generate",
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"},
    )
    with request.urlopen(req, timeout=35) as response:
        return json.loads(json.load(response)["response"])


def triage(body, model=None):
    lines = body.splitlines()
    findings = []
    for topic, (signals, note) in GUIDES.items():
        refs = [
            i
            for i, line in enumerate(lines, 1)
            if any(s in line.lower() for s in signals)
        ]
        if refs:
            findings.append(dict(topic=topic, rows=refs[:20], next_check=note))
    result = {"findings": findings, "model": "skipped"}
    if os.getenv("ML_ROUTER_ARTIFACT"):
        try:
            from ml_route import optional_routes
            result["ml_routing"] = optional_routes(body)
        except ImportError:
            result["ml_routing"] = {"status": "unavailable", "rows": []}
    if not findings:
        return result
    if model is None and os.getenv("OLLAMA_MODEL"):
        model = guard
    if model:
        proposal = model(findings)
        if not isinstance(proposal, dict):
            return dict(result, model="rejected")
        if proposal.get("fallback") in ("model_unavailable", "circuit_open"):
            return dict(result, model=proposal["fallback"])
        allowed = {n for f in findings for n in f["rows"]}
        refs = proposal.get("rows")
        check = proposal.get("check")
        if (
            isinstance(check, str)
            and 0 < len(check.strip()) <= 800
            and isinstance(refs, list)
            and refs
            and all(type(n) is int and n in allowed for n in refs)
        ):
            result.update(model="unverified suggestion", suggestion=check, rows=refs)
        else:
            result["model"] = "rejected"
    return result


class ModelGuard:
    """Process-local circuit breaker. One worker handles one job at a time."""

    def __init__(self, call, clock, limit=3, cooldown=60):
        self.call = call
        self.clock = clock
        self.limit = limit
        self.cooldown = cooldown
        self.failures = 0
        self.retry_at = 0

    def __call__(self, context):
        if self.clock() < self.retry_at:
            return {"fallback": "circuit_open"}
        try:
            response = self.call(context)
            if not isinstance(response, dict):
                raise ValueError("Malformed model JSON")
        except (OSError, ValueError, KeyError, TypeError):
            self.failures += 1
            if self.failures >= self.limit:
                self.retry_at = self.clock() + self.cooldown
            return {"fallback": "model_unavailable"}
        self.failures = 0
        self.retry_at = 0
        return {k: response.get(k) for k in ("check", "rows")}


import time

guard = ModelGuard(local_model, time.monotonic)
