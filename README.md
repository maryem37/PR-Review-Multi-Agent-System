# PR Review Multi-Agent System

An AI assistant for structured GitHub pull request reviews, with human review for uncertain or critical findings.

**Status: work in progress (MVP).** The webhook, review graph, memory and approval components exist, but the end-to-end review flow is not connected yet.

## Problem and approach

Pull request reviews include repetitive checks across security, code quality, tests, and documentation. This project aims to automate those checks and involve a maintainer when the result needs human judgment: when global confidence is below `0.6`, or when any finding is `CRITICAL`.

## PR flow

```text
GitHub PR event
  -> FastAPI webhook (HMAC verification, then delivery idempotency)
  -> Redis / ARQ queue
  -> LangGraph orchestrator (security | quality | tests | docs agents)
  -> aggregator (merge duplicate findings, calculate global confidence)
  -> confidence gate
       -> confidence < 0.6 or any CRITICAL finding: human approval queue
       -> otherwise: GitHub review publisher
```

The webhook filters for pull request `opened`, `synchronize`, and `reopened` events. Its HTTP handler authenticates and queues events; review work belongs in the background worker.

## Finding format

Each finding has these fields:

| Field | Meaning |
|---|---|
| `agent_type` | Specialist that produced the finding: `security`, `quality`, `tests`, or `docs` |
| `severity` | `CRITICAL`, `MAJOR`, `MINOR`, or `INFO` |
| `category` | Finding category |
| `file` / `line` | Location in the pull request diff |
| `confidence` | Finding confidence from 0 to 1 |
| `rationale` | Evidence and explanation for the finding |

## Memory and audit data

The design uses one Tiger Cloud PostgreSQL database:

- `code_chunks` stores code content, 256-dimensional `pgvector` embeddings, and the last indexing time. It has a DiskANN vector index and a GIN full-text index using `pgvectorscale` and PostgreSQL full-text search.
- `agent_events` is an append-only TimescaleDB hypertable for processing, audit, and cost events. A continuous aggregate summarizes costs.
- `approval_requests` and `approval_decisions` store the human approval queue and decisions, linked to audit events.

The migrations schedule deletion of events and code chunks after 30 days under their respective retention rules.

## Tools

| Area | Tool | Role |
|---|---|---|
| Application | Python, FastAPI | Backend API and webhook |
| Application | Redis, ARQ | Delivery deduplication and background jobs |
| Application | LangGraph | Four-specialist review graph and aggregation |
| Application | Tiger Cloud, PostgreSQL, pgvector, pgvectorscale, TimescaleDB | Code memory, audit events, and cost data |
| Application | Next.js, React | Minimal approval dashboard |
| Application | GitHub App | Planned PR access and review publication; integration is not complete |
| Application | Groq-compatible model API | Intended model provider; the runtime client is not connected yet |
| Development | Python, pytest, Node.js | Backend and frontend tests |
| Development | npm | Frontend dependencies and scripts |
| Method | Genesis kit | Specification, task scope, gates, and project state |
| Method | Codex | Repository implementation and review assistance |

## Task status

| Task | State |
|---|---|
| FOUNDATION | Done |
| WEBHOOK | Done |
| REVIEW | Done |
| SERVICE-SECRETS | Done |
| MEMORY-AUDIT | Done |
| HUMAN-APPROVAL | Done |
| GITHUB-DELIVERY | In progress |

These task states do not mean the MVP works end to end. The ARQ worker does not yet call a review pipeline; the model provider client is not wired; embeddings have no selected provider; deployment is not configured; and a real GitHub review has not been published by the application.

## Run locally

Use Python 3.11 or newer. Copy `.env.example` to `.env` and provide values through your local environment. The variable names in the example are:

| Variable | Role |
|---|---|
| `APP_NAME` | FastAPI application name |
| `APP_ENV` | Runtime environment label |
| `LOG_LEVEL` | Logging level |
| `GITHUB_APP_ID` | GitHub App identifier |
| `GITHUB_APP_PRIVATE_KEY` | GitHub App authentication key |
| `GITHUB_WEBHOOK_SECRET` | HMAC secret for webhook verification |
| `GITHUB_TEST_REPOSITORY` | The single test repository |
| `TIGER_DATABASE_URL` | Tiger Cloud PostgreSQL connection settings |
| `REDIS_URL` | Redis connection settings; the provider check requires the `rediss://` scheme |
| `MODEL_API_KEY` | Model provider credential |

The approval API also reads `APPROVALS_API_TOKEN`; the dashboard server reads `APPROVALS_API_TOKEN` and may use `APPROVALS_API_URL`. These settings are not currently listed in `.env.example`.

Install the Python and frontend dependencies:

```powershell
python -m pip install -e ".[dev]"
npm install --prefix frontend
```

Run the unit and frontend tests:

```powershell
python -m pytest backend/tests/unit
npm test --prefix frontend
```

The provider connectivity check uses `pg8000` for Tiger Cloud and ARQ for Redis. It requires `REDIS_URL` to use `rediss://`; it checks Tiger Cloud and Redis separately and prints sanitized diagnostics.

## Security

- Keep secrets in environment variables; never commit `.env` or put credentials in source, logs, or documentation.
- The approval API compares `APPROVALS_API_TOKEN` using `hmac.compare_digest`.
- Protect the approval API and configure its token before any public deployment. The current repository does not provide a complete public deployment setup.

## Known limits and non-goals

- MVP integration targets one test repository.
- Multi-tenant support is out of scope.
- Scaling to 10,000 pull requests per minute is out of scope.
- The supported diff limit is 2,000 lines, with Python and TypeScript first.
- A supported review is intended to finish within five minutes, but the end-to-end path and live publication are not implemented yet.

## Project documents

- [Product specification](SPEC.md)
- [Genesis implementation plan](.genesis/PLAN.md)