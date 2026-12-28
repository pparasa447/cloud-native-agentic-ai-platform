# Cloud-Native Agentic AI Platform

Submit an incident through FastAPI and let a separate worker route the evidence to queue, database and API checks. A bounded optional Ollama step proposes a follow-up check. The worker rejects suggestions that cite unknown rows. There are no autonomous infrastructure changes.

## Local demo

Use Python 3.12. SQLite and polling are the defaults. Run these commands in one shell.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt httpx pytest fakeredis kubernetes-validate==1.37.0
python -m pytest -q
export API_KEY=$(openssl rand -hex 32)
uvicorn api:app --host 127.0.0.1 --port 8000 &
api_pid=$!
# Wait for the API startup message before starting the worker
python worker.py &
worker_pid=$!
python smoke.py
kill "$worker_pid" "$api_pid"
```

The smoke test submits two lines and polls the result. Expect a queue finding for row 1 and an API finding for row 2. The model field reads skipped by default. The SQLite file jobs.db remains local.

## Docker Compose with PostgreSQL and Redis

```bash
export API_KEY=$(openssl rand -hex 32)
export DB_PASSWORD=$(openssl rand -hex 24)
docker compose up --build --scale worker=2 --wait
python smoke.py
docker compose down
```

Use the Python environment above for the smoke client. Keep the same DB_PASSWORD when restarting a persisted volume. Compose exposes only the API on loopback. [Interactive API docs](http://127.0.0.1:8000/docs)

## Architecture

```mermaid
flowchart TD
 A[Client] --> B[FastAPI]
 B --> C[(PostgreSQL or SQLite)]
 B --> D[Redis wake notification]
 D --> E[Worker]
 E -->|Claim lease| C
 E --> F[Match signals and retrieve guidance]
 F --> G[Optional Ollama proposal]
 G --> H[Validate row references]
 F -->|Rules only| I[Store result]
 H --> I
 I --> C
```

SQL owns the job lifecycle. Redis carries bounded wake notifications without log text. If a notification is lost, the worker polls again. PostgreSQL workers claim jobs with skip-locked row locks. SQLite is for a single local worker. A 120-second lease allows crash recovery. Only the current owner can commit results. Failed jobs get at most three attempts. Execution is at least once, so avoid irreversible side effects. Failed attempts wait two then four seconds before becoming eligible. Queue order is not guaranteed.

## API and observability

| Route | Contract |
|---|---|
| POST /jobs | Supply X-API-Key, Idempotency-Key and a JSON log string under the log key. Returns 202. Same key and content returns the original ID. Different content returns 409. |
| GET /jobs/{id} | Returns queued, running, done, cancelled or failed, attempt count and any result. Requires X-API-Key. |
| GET /metrics | Prometheus text gauges for current job counts and transition totals. Requires X-API-Key. |
| GET /health | Process liveness only. |

Set OLLAMA_MODEL in the worker environment for optional inference. OLLAMA_URL defaults to http://127.0.0.1:11434 and must be reachable from the worker. Supply only a trusted endpoint. The model sees matched topics, guidance and line numbers. Its output is advisory. Matching reference IDs cannot prove the explanation. Tests use controlled model responses.

Use synthetic or sanitized data. This is a single-tenant reference implementation with shared-key access. Submitted logs persist in SQL. Apply a retention policy, TLS, identity controls, request limits, network restrictions and database migrations before production use.

## Kubernetes and AWS

[Deployment runbook](deploy/README.md) · [CI integration](.github/workflows/ci.yml)

CI defines unit tests, manifest schema checks and a Compose smoke run with real PostgreSQL and Redis. Local unit tests use isolated SQLite and fake Redis. AWS execution requires an explicit operator action.

## Reliability lab

With Compose running and the same API_KEY exported, run `python concurrency.py`. Eight client threads submit 32 synthetic requests using 25 keys. The test checks for 25 distinct jobs, 25 creation acknowledgements and a single submitted → started → done sequence for each job. The script leaves synthetic rows in the selected local database. Use a disposable environment.

A local integration run against PostgreSQL 16, Redis and two independent worker processes produced 25 submissions, 25 starts and 25 completions. This demonstrates one healthy run. The processing contract remains at-least-once. The tests also simulate a worker crash, stale completion, event-write rollback, cancellation races and retry exhaustion. See the [operations guide](OPERATIONS.md).

| Failure | Behavior to verify |
|---|---|
| Redis unavailable | SQL polling continues |
| Model endpoint unavailable | Keep deterministic findings and open a process-local circuit after three failures |
| Lost worker | Lease expiry permits a new token. Late writes fail |
| Repeated exceptions | Failed job becomes visible in the dead-letter view |
| Duplicate client request | Return the existing ID or reject a conflicting payload |

## Machine learning extension

Learn advisory incident routing with TF-IDF and logistic regression, scenario-disjoint evaluation and explicit abstention. The optional worker integration preserves rule-based findings. See [ML guide](ML_GUIDE.md) for reproduction, data contracts and limitations.
