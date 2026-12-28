---
slug: relational_db_design
name: Relational Database Design
description: Production checklist for relational schema modeling, indexing, integrity constraints, migrations, and SQLite WAL concurrency.
version: 1.0.0
tags:
  - database
  - sql
  - sqlalchemy
  - sqlite
  - architecture
---

# Relational Database Design Checklist

Apply this checklist when authoring ORM models, schemas, queries, or migrations.

## 1. Modeling & Normalization
- [ ] Start from Third Normal Form (3NF) so each fact has a single source of truth.
- [ ] Use explicit many-to-many join tables when entities share flexible associations (e.g., `account_pool_members`), keeping metadata like `priority` on the join table.
- [ ] Denormalize only for documented read-performance bottlenecks and define how derived values stay consistent.
- [ ] Use strict enums for bounded domain states (`status`, `provider`, `auth_type`, `execution_mode`).

## 2. Keys, Types & Constraints
- [ ] Choose stable primary keys (UUID strings or ULIDs for distributed/local-first portability) and avoid exposing sequential internals unnecessarily.
- [ ] Enforce referential integrity with explicit `FOREIGN KEY` constraints and intentional `ON DELETE` rules (`CASCADE`, `SET NULL`, or `RESTRICT`).
- [ ] Add `UNIQUE` constraints for natural business keys (such as `slug` and `pool.name`) at the database level—never rely on application checks alone.
- [ ] Store timestamps in UTC with timezone-aware columns (`DateTime(timezone=True)`).

## 3. Indexing Strategy
- [ ] Index foreign keys, status filters, and high-frequency lookup columns (`preferred_pool`, `assigned_agent_slug`, `status`).
- [ ] Add composite indexes aligned with real `WHERE` + `ORDER BY` access patterns when tables grow.
- [ ] Avoid indexing every column; unnecessary indexes slow down writes and bloat storage.

## 4. Concurrency & SQLite Hygiene
- [ ] Enable `PRAGMA foreign_keys=ON` on every SQLite connection (disabled by default in SQLite).
- [ ] Enable `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=NORMAL` for file-based databases so concurrent readers do not block writers.
- [ ] Configure `PRAGMA busy_timeout=5000` (or higher under heavy parallel agent load) to absorb transient lock contention gracefully.
- [ ] Keep write transactions short; never hold an open DB transaction while waiting on an external LLM HTTP call.

## 5. Migrations & Evolvability
- [ ] Design additive, backward-compatible schema changes (nullable columns or explicit defaults) so upgrades do not corrupt local user databases.
- [ ] Separate schema definitions from seed data synchronization; protect user-customized rows from being overwritten during startup sync.
- [ ] Verify cascading deletes and orphan cleanup behavior with automated tests.
