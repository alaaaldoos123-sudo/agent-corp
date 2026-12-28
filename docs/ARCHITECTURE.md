# AgentCorp Architecture Specification

This document describes the Phase 0 architecture of **AgentCorp**, explaining how **Accounts**, **Account Pools**, **Agents**, **Skills**, and **Parallel Orchestration** interact across all future phases.

---

## 1. Core Architectural Principle

**Strict Decoupling of Personas from Accounts.**

- An **Agent Persona** (`AgentProfile` / `/agents/*.yaml`) defines *capabilities and intent*: role title, department, system prompt, linked skills, allowed tools, and a logical `preferred_pool` name (e.g., `architects`, `frontend`, `reviewers`).
- A **Provider Account** (`Account`) defines *execution capacity and authentication*: provider type, auth mechanism, concurrency limit (`max_concurrency`), status, cooldown window, and encrypted credentials.
- An **Account Pool** (`AccountPool`) bridges the two with a **many-to-many** membership table (`account_pool_members`), a scheduling `strategy`, and an optional `fallback_pool_name`.

Because agents never reference specific account IDs or API keys, scaling from 1 laptop account to a heterogeneous multi-provider fleet requires **zero changes to orchestration logic or agent definitions**.

---

## 2. The 4-Layer Architecture

### Layer 1: Control Plane & Virtual Office UI (`frontend/`)
- React 18 + TypeScript + Vite + Tailwind CSS.
- Communicates with the backend exclusively through typed wrappers under `src/lib/api.ts` targeting `/api/v1/*`.
- Phase 0 renders live backend health, database connectivity, operating modes, and loaded agent/skill definitions.
- Phases 2–4 add account pool administration, streaming event logs, DAG monitoring, and approval gates.

### Layer 2: API & Orchestration Engine (`backend/app/api/`, `backend/app/engine/`)
- **API Layer (`api/`):** Thin FastAPI routers validating DTOs with Pydantic v2 and delegating to engine services.
- **Registry Loader (`engine/agent_loader.py`):** Parses declarative `/agents/*.yaml` and `/skills/*.md` (YAML frontmatter via `yaml.safe_load`), validates cross-references, and performs safe startup sync into `agent_profiles`.
- **Orchestrator Boundary (`engine/orchestrator.py`):** Defines `BaseOrchestrator`, `ExecutionMode` (`sequential`, `parallel`), `OrchestrationPlan`, `SubTaskSpec`, and `ExecutionResult`. Phases 2 and 3 implement this interface without modifying API or DB contracts.

### Layer 3: Account Pool & Provider Layer (`backend/app/providers/`)
- **`BaseProvider`:** Normalized `generate(ProviderRequest) -> ProviderResponse` and `health_check()` contract across `gemini`, `copilot`, `codex`, `openai_compatible`, and `anthropic`.
- **`BasePoolRouter`:** Acquires and releases account concurrency slots (`acquire_account`, `release_account`) and marks accounts temporarily unavailable (`mark_cooldown`) when rate limits or quota errors occur.
- **Routing Strategies (`PoolStrategy`):**
  - `least_busy` — pick the eligible account with the fewest active leases.
  - `round_robin` — distribute evenly across active pool members.
  - `priority` — prefer lowest numeric `priority` from `account_pool_members`.
  - `failover` — stay on the primary healthy account and shift only on cooldown/error.

### Layer 4: Persistence & Workspace Layer (`backend/app/db/`)
- SQLAlchemy 2.0 async ORM over local-first SQLite (`aiosqlite`).
- **SQLite Concurrency Hygiene:** Every connection runs:
  - `PRAGMA foreign_keys=ON;`
  - `PRAGMA busy_timeout=5000;`
  - `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;` (for file-based databases)
- **Short Write Transactions:** The orchestrator never holds an open DB transaction while waiting for an external LLM response.

---

## 3. How the 3 Operating Modes Work

| Mode | Accounts | Pools | Orchestrator Behavior |
| :--- | :--- | :--- | :--- |
| **1. Single Account, Parallel Agents** | 1 active account (`max_concurrency >= 1`) | All agents route to `default` | Async queue multiplexes concurrent agent calls respecting `max_concurrency` and cooldown backoff. |
| **2. Multi-Account, Single Provider** | N accounts from the same provider | Shared pool (e.g., `gemini-pool`) | `BasePoolRouter` fans tasks out in true parallel across accounts; quota errors put only the affected account into `cooldown`. |
| **3. Multi-Account, Multi-Provider** | Mixed accounts across providers | Role-specific pools (`architects`, `frontend`, `reviewers`) with `fallback_pool_name` | Each agent uses its `preferred_pool`; if exhausted, the router falls back cleanly to `fallback_pool_name`. |

---

## 4. Database Schema Highlights

### Many-to-Many `Account` ↔ `AccountPool`
`account_pool_members` links `accounts.id` and `account_pools.id` with a composite primary key `(account_id, pool_id)` plus `priority` and `added_at`. A single account can therefore serve both `architects` (high priority) and `default` (fallback) simultaneously.

### Declarative Source of Truth for `AgentProfile`
- `/agents/*.yaml` files are the **declarative seed source**.
- `agent_profiles` is the **runtime database copy** with two governance columns:
  - `source`: `yaml` | `custom`
  - `is_customized`: `bool` (default `false`)
- **Startup Sync Rule:**
  1. New YAML slug → insert with `source=yaml`, `is_customized=false`.
  2. Existing row with `source=yaml` and `is_customized=false` → refresh from YAML.
  3. Existing row with `source=custom` or `is_customized=true` → **skip** so user edits made via UI/API are never overwritten.

### `TaskRun` & `TaskEventLog`
- `TaskRun` supports hierarchical subtasks (`parent_task_id`), observability (`token_usage_json`), and Phase 3 Git isolation (`branch_name`, `worktree_path`).
- `TaskEventLog` is an append-only audit/streaming log ordered by `sequence` to guarantee deterministic replay for SSE/WebSocket clients.

---

## 5. Authentication Strategy

AgentCorp prioritizes **safe, official, and maintainable** authentication mechanisms as primary `AuthType` values:

- **`oauth`** — Official user-authorized OAuth flows where supported.
- **`api_key`** — Standard provider API keys encrypted locally at rest (Phase 1 Fernet stub in `app/core/security.py`).
- **`cli_bridge`** — Delegating through locally installed, authenticated vendor CLIs.
- **`local_gateway`** — OpenAI-compatible gateways (e.g., Ollama, LiteLLM, OpenRouter).

`session` exists only as an optional, non-core compatibility enum value and is intentionally outside AgentCorp's core roadmap for open-source security and reliability.

---

## 6. Phase 3: Parallel Execution & File-Write Conflict Avoidance

Running multiple coding agents concurrently against a single working directory risks clobbered edits, broken builds, and dirty diffs. Phase 3 eliminates this via **three complementary safeguards**:

1. **Logical File Scoping (`SubTaskSpec.file_scope`)**
   - The Planner (`planner.yaml`) assigns disjoint file/directory ownership globs to each parallel subtask (e.g., Agent A owns `backend/app/providers/*`, Agent B owns `frontend/src/*`).
   - Tasks with overlapping write scopes are automatically serialized into separate dependency waves.
2. **Isolated Git Worktrees (`.worktrees/`)**
   - Every parallel subtask that holds write tools (`write_file`) runs inside its own detached/dedicated Git worktree under `.worktrees/<task-slug>/` on a branch recorded in `TaskRun.branch_name` and `TaskRun.worktree_path`.
   - `.worktrees/` is explicitly ignored in `.gitignore` so temporary agent workspaces can never be accidentally committed.
3. **Verification & Merge Gate**
   - Each worktree executes its own targeted verification (`pytest`, `tsc --noEmit`, `npm run build`) before marking the subtask ready.
   - Read-only review agents (`code_reviewer`, `security_auditor`) inspect the resulting branch diff prior to merging back into the integration branch (with optional `waiting_approval` human gate).

---

## 7. Security Boundaries

- Secrets are never hardcoded in code, YAML files, tests, or logs.
- YAML parsing uses `yaml.safe_load` exclusively; database queries use SQLAlchemy parameterized statements exclusively.
- Agent tool access is governed by per-persona least-privilege `allowed_tools` allowlists (e.g., `security_auditor` holds only read/search/diff tools).
- `CredentialEncryptor` (`backend/app/core/security.py`) defines the Phase 1 contract for local Fernet credential encryption before any account secrets are persisted.
