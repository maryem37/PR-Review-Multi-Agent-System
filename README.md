# PR-Review-Multi-Agent-System

An AI assistant that automatically reviews GitHub pull requests the way a senior developer would, and only bothers a human when it is really necessary.

> **Status: work in progress (MVP).** Only the project foundation is finished. The sections below describe what the project does once it is complete.

---

## 1. The problem

When a developer proposes a code change (a *pull request*, or PR), someone has to review it. In practice:

- the review waits for hours or days, because senior reviewers are scarce;
- the review quality is uneven: the 10th review of the day is less careful than the 1st;
- reviewers waste time on mechanical checks (a classic vulnerability, a forgotten test, missing documentation).

## 2. The idea in one sentence

The AI does the mechanical part, fast and at any hour. A human only looks at **critical** or **uncertain** cases.

The goal is not to comment on as much as possible, but to be **selective**: few remarks, but useful ones.

## 3. How it works (simple version)

Think of a restaurant:

| In the restaurant | In the project |
|---|---|
| The waiter takes the order and immediately says "got it" | The **webhook** receives the PR and answers GitHub quickly |
| The waiter checks the customer is genuine | **HMAC signature** verification |
| The waiter refuses to take the same order twice | **Idempotency**: a PR is not reviewed twice |
| The order is hung up in the kitchen | The **Redis/ARQ queue** |
| Four cooks each prepare one dish at the same time | **4 AI agents** in parallel |
| The head chef assembles and checks the plate | The **aggregator** |
| If the plate looks doubtful, the chef asks the owner | **Human approval queue** |
| The dish is served to the customer | The **review published on GitHub** |

## 4. The journey of a PR, step by step

```
 GitHub (PR opened or updated)
        │
        ▼
 1. WEBHOOK (FastAPI)
    - verifies the HMAC signature        → invalid signature = immediate rejection
    - checks idempotency (delivery ID)   → already seen = ignored
    - answers "received" to GitHub
        │
        ▼
 2. QUEUE (Redis + ARQ)
    the job is set aside and processed in the background
        │
        ▼
 3. ORCHESTRATOR (LangGraph)
    starts 4 agents in parallel:
    ┌───────────┬───────────┬───────────┬───────────┐
    │ Security  │ Quality   │ Tests     │ Docs      │
    └─────┬─────┴─────┬─────┴─────┬─────┴─────┬─────┘
          │  each one queries the code memory (RAG)
        │
        ▼
 4. AGGREGATOR
    merges the results, removes duplicates,
    computes an overall confidence
        │
        ▼
 5. CONFIDENCE GATE
    confidence < 0.6  OR  any CRITICAL finding?
       ├── yes → human approval queue (dashboard)
       └── no  → automatic publication
        │
        ▼
 6. PUBLICATION on the GitHub PR
    a summary + comments on the relevant lines
```

Throughout the journey, every action is recorded in an `agent_events` table (traces, audit, costs).

## 5. The 4 specialist agents

Each agent has **a single mission**, like a real reviewer wearing several hats in turn:

- **Security:** can this code be exploited? (SQL injection, secrets in code, weak permission checks)
- **Quality:** is the logic correct? Are there bugs or needlessly complicated code?
- **Tests:** what is not tested? Which edge cases are missing?
- **Documentation:** will the next reader understand this code?

Why four agents instead of one? A single agent asked to do everything does everything superficially. Four specialized agents running in parallel are more precise and easier to control.

## 6. Findings (the remarks)

Every remark always has the same shape, so it can be checked and disputed:

| Field | Meaning |
|---|---|
| `agent_type` | Which agent produced it (security, quality, tests, docs) |
| `severity` | Seriousness: `CRITICAL`, `MAJOR`, `MINOR` or `INFO` |
| `category` | Type of problem (e.g. injection, missing test) |
| `file` / `line` | The exact place in the code |
| `confidence` | How sure the agent is (0 to 1) |
| `rationale` | **Why** it says so (the evidence, not just "this looks wrong") |

## 7. Memory: how the AI knows your code

A model that only sees the change (the *diff*) does not know what code it sits in. It then guesses, with confidence. To avoid this we use **RAG** (retrieval before answering):

1. The repository code is split into pieces (*chunks*).
2. Each chunk is turned into a list of numbers that represents its meaning (an *embedding*).
3. For a PR, we look for the chunks closest **in meaning** (vector search) **and** by exact words (full-text search, useful for a function name).
4. Those chunks are given to the agents together with the diff.

Everything is stored in **a single database**: Tiger Cloud (Postgres with the `pgvector`/`pgvectorscale` and `TimescaleDB` extensions). It holds three kinds of data:

- **Memory:** code chunks (search by meaning);
- **Truth:** reviews, findings and human decisions (regular tables);
- **Time:** the `agent_events` table, which records every action with its cost and duration.

## 8. When a human steps in

A review goes to **human validation** if:

- the overall confidence is **strictly below 0.6**, or
- it contains **at least one `CRITICAL` finding**.

In the dashboard (Next.js), the person can **approve** or **reject**. Their action stays linked to the review and its audit trail.

## 9. Planned safeguards

- **Security:** secrets (keys, passwords, database URLs) come only from environment variables and never appear in logs.
- **Size:** PRs over **2,000 lines** are cleanly refused (no partial review).
- **Languages:** Python and TypeScript first.
- **Time:** a review must be published in under **5 minutes**.
- **Retention:** traces and code chunks are deleted after **30 days**.
- **Budget:** targeted at **0 to 10 USD per month**.

## 10. Tools used

### 10.1 Application (what runs in production)

| Role | Tool | What it does here |
|---|---|---|
| Backend language | Python | The whole server, the agents and the tests |
| API and webhook | FastAPI | Receives GitHub events and exposes the dashboard API |
| Queue | Redis (hosted by Upstash) | Holds reviews to process while the webhook answers quickly |
| Async worker | ARQ | Takes jobs from Redis and runs the review in the background |
| Agent orchestration | LangGraph | Runs the 4 agents in parallel, then the aggregator; keeps state between steps |
| Language model (LLM) | Provider to be chosen (key in `MODEL_API_KEY`) | Agent reasoning; a light model for docs/tests, a stronger one for security |
| Embeddings | Provider not selected yet | The application uses an injectable 256-dimensional interface; tests use a deterministic fake |
| Embeddings | Embedding model from the chosen provider | Turns code chunks into vectors for search |
| Database | Tiger Cloud (managed Postgres) | One database for memory, reviews and traces |
| Vector search | pgvector, pgvectorscale (DiskANN index) | Find code that is close in meaning |
| Keyword search | Postgres full-text (GIN index) | Find an exact function name or error code |
| Time series | TimescaleDB (`agent_events` hypertable, continuous aggregates) | Traces, audit, costs, automatic deletion after 30 days |
| Dashboard | Next.js (very simple) | Human approval queue: approve or reject |
| Hosting | Railway | Deploys the API, the worker and the dashboard |
| GitHub integration | GitHub App + GitHub webhooks | Read PRs and publish the review (one test repository) |
| Webhook security | HMAC-SHA256 signature | Verify the request really comes from GitHub |

### 10.2 Development and quality

| Role | Tool | What it does here |
|---|---|---|
| Backend tests | pytest | Gates for each task (config, webhook, agents, memory, approval, GitHub) |
| Frontend tests | npm (`npm test --prefix frontend`) | Gate for the approval dashboard |
| Test queue | In-memory Redis stand-in | Test the webhook without any external service |
| Source control | Git + GitHub | One branch per task, pull requests, history |
| Runtime | Node.js 18+ and Python | Run the Genesis kit, the frontend and the backend |
| Terminal | PowerShell (Windows) | Run Git and Genesis commands |
| Configuration | Environment variables, `.env.example`, `.gitignore` | Keep secrets out of the code and out of Git |
| Deployment config | `railway.toml` | Compatibility settings for Railway; the real configuration is done in the Railway interface |

### 10.3 Method and coding agents

| Role | Tool | What it does here |
|---|---|---|
| Work harness | Genesis kit (`genesis` CLI) | Specification, plan, tasks, executable gates, evidence, independent review, session resume |
| Bundled skill | Ponytail (kit skill) | Working rules shipped with Genesis |
| Coding agents | Codex, Claude Code | Write the code of one task at a time, from the state stored in `.genesis/` |
| Tiger services | Tiger CLI and Tiger MCP | Create and manage the Tiger Cloud service from the coding agent |
| Reference documents | `SPEC.md`, `.genesis/PLAN.md`, `AGENTS.md`, `CLAUDE.md` | Requirements, plan and instructions given to the agents |

### 10.4 Ideas mentioned but not in the current specification

These tools appear in the architecture study that inspired the project. They are **not** MVP requirements:

- **OpenTelemetry:** tracing standard, to feed `agent_events`;
- **Temporal:** alternative to LangGraph for orchestration, only worth considering if volume demands it;
- **Docker:** isolation of the tools run by the agents;
- **Golden dataset and LLM-as-judge:** measure review quality before changing a prompt or a model.

## 11. Build steps

The project is built with the **Genesis** kit, which enforces short tasks, each validated by executable tests and a human review.

| # | Task | What it does | Status |
|---|---|---|---|
| 1 | **FOUNDATION** | FastAPI and Next.js configuration, secrets via environment variables, Railway settings, test tooling | Done |
| 2 | **WEBHOOK** | Receive PRs, HMAC signature, idempotency, Redis/ARQ queueing, worker | In progress |
| 3 | **REVIEW** | The 4 agents in parallel, aggregation, findings format, size and language limits | To do |
| 4 | **SERVICE-SECRETS** | Check that external services (Tiger Cloud, Redis, GitHub App, model key) are reachable, without ever displaying secrets | To do |
| 5 | **MEMORY-AUDIT** | Hybrid RAG, `agent_events` table, costs, automatic deletion after 30 days | To do |
| 6 | **HUMAN-APPROVAL** | Approval queue and dashboard (approve / reject) | To do |
| 7 | **GITHUB-DELIVERY** | Install the GitHub App, publish the summary and line comments, test on a real PR | To do |

Logical order: first the reception and the queue, then the brain (agents), then memory and audit, then human validation, and finally real publication on GitHub.

## 12. MVP success criteria

- A test PR triggers a review with a summary and line comments.
- An invalid signature is rejected, and no work is started.
- Replaying the same delivery does not create a duplicate.
- Every finding contains all required fields, with one of the four allowed severities.
- A weak review (< 0.6) or a critical one lands in the human queue, and a human can approve or reject it.
- Events can be queried in `agent_events`, and data older than 30 days disappears.

## 13. What the project deliberately does not do

- No multi-customer support (multi-tenant).
- No scaling to 10,000 PRs per minute.
- No promise to find every bug: the tool helps the human reviewer, it does not replace them.

## 14. Running the project locally

Use Python 3.11 or newer. Install the project and development dependencies:

```powershell
python -m pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and set the required values locally. Keep `.env` out of commits. Tiger Cloud must make the `timescaledb`, `vector`, and `vectorscale` extensions available to the configured database role.

Run the API and ARQ worker in separate terminals:

```powershell
python -m uvicorn backend.app.main:app --reload
python -m arq backend.app.worker.WorkerSettings
```

The Tiger Cloud integration gate uses a real database and a disposable `test_memory_*` schema:

```powershell
python -m pytest backend/tests/integration/test_memory_events.py
```

It applies the migration twice, exercises retrieval, event links, costs, append-only behavior and retention, then cleans up the schema and scheduled jobs. Do not point it at a database containing data you need to preserve. This gate has not yet been run from the current shell.
## 14. Running the project locally (to be completed)

This section will be filled in once the tasks are finished. The principle:

1. Copy `.env.example` to `.env` and fill in the variables (never commit `.env`).
2. Install the Python and frontend dependencies.
3. Run the tests: `python -m pytest backend/tests`.
4. Start the FastAPI API and the ARQ worker.

## 15. Repository documents

- `SPEC.md`: the specification (FR and NFR requirements, AC acceptance criteria).
- `.genesis/PLAN.md`: the task plan and its validation gates.
- `.env.example`: the list of expected environment variables, with no values.
