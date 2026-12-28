# AgentCorp

**Open-source, local-first Virtual AI Software Company & Multi-Account Parallel Agent Orchestrator.**

AgentCorp lets a developer run a coordinated team of specialized AI engineering personas directly on their laptop by strictly **decoupling Agent Personas/Roles from AI Provider Accounts** through logical **Account Pools**.

---

## Project Vision

Most agent wrappers hardcode a single API key to every role. When rate limits hit—or when you want your Architect to reason on one provider while your Code Reviewer uses another—everything breaks or requires rewriting code.

AgentCorp separates **who is doing the work** (`AgentProfile` + `Skills` + `allowed_tools`) from **which account pays for and executes the inference** (`Account` ↔ `AccountPool` ↔ `BaseProvider`).

---

## Key Features & The 3 Operating Modes

Without changing a single line of core orchestration code, AgentCorp natively supports:

1. **Single Account, Parallel Agents**
   One provider account powers multiple specialized agents concurrently via an async queue, concurrency slots (`max_concurrency`), and rate-limit cooldowns.
2. **Multi-Account, Single Provider**
   Multiple accounts from the same provider (e.g., several Gemini accounts) join a shared pool for true parallel execution with automatic quota failover.
3. **Multi-Account, Multi-Provider**
   Accounts spanning different providers (`gemini`, `copilot`, `codex`, `openai_compatible`, `anthropic`) are grouped into role-specific pools (`architects`, `frontend`, `reviewers`, `default`) with fallback policies.

---

## 4-Layer Architecture Overview

```text
+-------------------------------------------------------------------+
| 1. Control Plane & Virtual Office UI (React + TypeScript + Vite)  |
|    Health status, agent/skill registry, pool & task views         |
+-------------------------------------------------------------------+
                                  |  HTTP / JSON  (SSE/WS in Phase 2+)
+-------------------------------------------------------------------+
| 2. API & Orchestration Engine (FastAPI + engine/)                 |
|    AgentLoader (YAML/MD), safe DB sync, BaseOrchestrator          |
+-------------------------------------------------------------------+
                                  |  Pool name + strategy
+-------------------------------------------------------------------+
| 3. Account Pool & Provider Layer (providers/)                     |
|    BasePoolRouter, BaseProvider, cooldown & failover policies     |
+-------------------------------------------------------------------+
                                  |  Async ORM (WAL mode)
+-------------------------------------------------------------------+
| 4. Persistence & Workspace Layer (SQLite + Git Worktrees)         |
|    Accounts, AccountPools, AgentProfiles, TaskRuns, TaskEventLogs |
+-------------------------------------------------------------------+
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete architecture specification, data model invariants, auth strategy, and Phase 3 Git worktree isolation design.

---

## Tech Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, pydantic-settings, SQLAlchemy 2.0 (async) + `aiosqlite`, PyYAML, `pytest` + `httpx`, Ruff
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS
- **Declarative Config:** YAML for Virtual Employees (`/agents`), Markdown with YAML frontmatter for Skills (`/skills`)
- **Database:** Local-first SQLite with `WAL` mode, `foreign_keys=ON`, and `busy_timeout=5000`

---

## Local Quickstart

### Prerequisites
- Python 3.11+ (WSL/Linux recommended)
- Node.js 18+ and npm

### 1. Copy environment template (optional)
```bash
cp .env.example .env
```
> `.env` and `*.db` files are gitignored. Never commit API keys or secrets.

### 2. Start the Backend (FastAPI)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify:
- Health: `http://127.0.0.1:8000/api/v1/health`
- Agents: `http://127.0.0.1:8000/api/v1/agents`
- Skills: `http://127.0.0.1:8000/api/v1/skills`
- OpenAPI Docs: `http://127.0.0.1:8000/docs`

### 3. Start the Frontend (React + Vite)
In a second terminal:
```bash
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` requests automatically to `http://127.0.0.1:8000`.

### 4. Run Automated Verification
```bash
# Backend lint + tests
cd backend && .venv/bin/ruff check app tests && .venv/bin/pytest -v

# Frontend typecheck + production build
cd frontend && npx tsc --noEmit && npm run build
```

---

## Roadmap (Phase 0–5)

- [x] **Phase 0 — Foundation & Clean Architecture:** FastAPI + Async SQLite (WAL) schema, many-to-many `AccountPool`, declarative `/agents` & `/skills` loader with safe DB sync, abstract provider/orchestrator boundaries, minimal React Virtual Office shell, docs, and passing automated tests.
- [ ] **Phase 1 — Account Vault & Provider Pool Router:** Local Fernet credential encryption, `Account`/`AccountPool` CRUD API, provider adapters (`oauth`, `api_key`, `cli_bridge`, `local_gateway`), concurrency semaphore, cooldown/failover scheduler.
- [ ] **Phase 2 — Single-Agent Execution Loop & Streaming Events:** Tool execution sandbox, `TaskEventLog` SSE/WebSocket streaming, workspace file scoping, prompt-injection guards, sequential `TaskRun` execution.
- [ ] **Phase 3 — Parallel Orchestrator & Git Worktree Isolation:** Hierarchical DAG task planning, concurrent multi-agent waves, isolated `.worktrees/` branches per write task, automated diff review & merge approval gate.
- [ ] **Phase 4 — Virtual Office Dashboard & Controls:** Account pool health matrix, live task DAG graph, streaming log console, inline agent persona editor (`is_customized`), human-in-the-loop approval UI.
- [ ] **Phase 5 — Hardening, Packaging & Open-Source Release:** Alembic migrations, CLI launcher, benchmark suite, plugin SDK for custom providers/skills, contributor docs & release automation.

---

## Security & Open-Source Auth Policy

AgentCorp prioritizes **official, maintainable authentication paths**: `oauth`, `api_key`, `cli_bridge`, and `local_gateway` (such as LiteLLM, Ollama, or OpenRouter). Unofficial session scraping is intentionally excluded from core development for safety, reliability, and terms-of-service hygiene.

---

## License

Released under the [MIT License](LICENSE).
