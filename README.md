# PR Review Multi-Agent System

An in-progress GitHub pull request reviewer built with FastAPI, ARQ, LangGraph, and Tiger Cloud. The MVP targets one test repository and focuses on signed webhook intake, specialist review, searchable code context, audit events, and human approval for uncertain findings.

## Current status

- The webhook API is available from `backend.app.main:app`; `/health` is the health endpoint.
- The ARQ worker entry point is `backend.app.worker.WorkerSettings`. Review orchestration is still being integrated.
- The memory and audit modules provide code chunk indexing, hybrid vector/full-text retrieval, append-only review events, and monthly cost aggregation.
- Tiger Cloud integration has not been exercised from this shell. The integration test below uses a real Tiger database and a disposable schema.

## Memory and audit

`backend/app/memory/` defines an injectable 256-dimensional embedder contract, Tiger Cloud connection handling through `pg8000`, schema setup, chunk upserts, and hybrid search. `backend/app/events/` appends review and cost events and reads monthly totals.

The migration in `backend/migrations/001_memory_audit.sql` enables `timescaledb`, `vector`, and `vectorscale`; creates a DiskANN vector index and full-text GIN index; creates the `agent_events` hypertable and monthly cost continuous aggregate; and schedules 30-day retention for events and chunks. Reindexing a chunk refreshes its `last_indexed_at` timestamp.

Groq remains the intended review LLM provider. No production embedding provider is selected or connected. The tests use a deterministic fake embedder; a future provider should implement the `Embedder` protocol.

## Local setup

Use Python 3.11 or newer. Install the project and development dependencies:

```powershell
python -m pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and set the required values in your local environment. Keep `.env` out of commits. Tiger Cloud must make the `timescaledb`, `vector`, and `vectorscale` extensions available to the configured database role.

Run the API locally:

```powershell
python -m uvicorn backend.app.main:app --reload
```

Run the ARQ worker in a separate terminal:

```powershell
python -m arq backend.app.worker.WorkerSettings
```

## Tiger Cloud integration test

Set `TIGER_DATABASE_URL` in the current process environment without echoing it, then run the approved gate:

```powershell
python -m pytest backend/tests/integration/test_memory_events.py
```

The test connects to the real Tiger Cloud database, creates a uniquely named `test_memory_*` schema, applies the migration twice to check idempotency, exercises retrieval, event links, cost aggregation, append-only behavior and retention, then drops the schema and its scheduled jobs in cleanup. Do not point this test at a database containing data you need to preserve.

## Security

Do not put credentials, connection URLs, hostnames, or private keys in source files, logs, test output, or commits. Configure secrets through environment variables. Database connection failures are reported using fixed categories rather than exception text.
