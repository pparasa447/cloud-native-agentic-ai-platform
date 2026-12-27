# Operating the worker

## Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: claim
    running --> done: current owner completes
    running --> queued: retry after delay
    running --> running: expired lease reclaimed
    running --> failed: attempt limit
    failed --> queued: operator redrive
    queued --> cancelled: cancel
    running --> cancelled: invalidate owner
```

The job row and event record commit in one database transaction. An event write failure rolls back the corresponding mutation. The event table stores a sequence, job ID, attempt, UTC epoch seconds and event kind. Sequence numbers may have gaps. The application only appends events. This is not a tamper-proof audit store.

1. Inspect GET /ready for SQL access and GET /health for API liveness. Redis is optional. Neither route establishes worker progress.
2. Query GET /metrics with X-API-Key. Rising queued counts with no started events suggest a worker or database issue. Compare retry_scheduled, reclaimed and lease_exhausted totals before adding workers.
3. Use GET /jobs/{id}/events to distinguish a worker exception from a crash. The first two handler failures schedule retries after two and four seconds. A crash leaves the lease active for up to 120 seconds. Keep host clocks synchronized.
4. GET /dead-letter?limit=25 lists terminal failures without log bodies. Inspect sanitized worker logs by job ID. Correct the dependency or input issue first. POST /jobs/{id}/redrive reuses the same input and resets the attempt budget. To change input, submit a new job with a new key.
5. POST /jobs/{id}/cancel invalidates queued or running work. An already running operation can continue, but its owner token can no longer commit. Both operator actions require the shared key and reject invalid transitions with HTTP 409. Restrict access to trusted operators.

## Model failure policy

The worker keeps matching and guidance local. Only matched topics, row numbers and static notes reach the model. On transport or decoding failure it returns the deterministic findings with model_unavailable. After three consecutive failures, it skips model calls for 60 seconds. The next call probes recovery. Each worker maintains its own breaker. A well-formed response with invalid evidence is rejected separately. Reference validation cannot establish factual correctness.

## Upgrade notes

Stop old workers before upgrading. Back up the database and use a single API instance to initialize the new job_events table before scaling workers. Existing jobs have no historical event backfill. The existing lease column doubles as the earliest retry time while a job is queued. Use PostgreSQL for multiple workers and SQLite 3.35+ for local tests. Retain the database only as long as needed and protect the raw incident bodies separately.
