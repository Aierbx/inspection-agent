# Friday quality closure and CI/CD Implementation Plan

> **For agentic workers:** Execute task by task using subagent-driven-development; review specification and quality before accepting each subsystem.

**Goal:** Close Friday acceptance with real business regression, prompt fault injection, versioned reviews and executable CI/CD.

**Architecture:** Deterministic report evidence gates protect product scope and demo data. Live regression/fault injection runs on isolated test storage, reuses the existing evaluator, and records hashes. GitHub Actions performs offline tests on push/PR; manual live tests use secrets; image releases use immutable SHA tags and deployment verifies health and rolls back.

**Tech Stack:** FastAPI, SQLite, unittest/pytest, Node, Docker Compose, GitHub Actions.

## Task 1 — Evidence safety and focused tests
- [x] Add failing tests for ceramic product / PIPE or CAST evidence exclusion, unknown product fail-closed, demo data sanitization and citations. Verify red in project Docker image.
- [x] Implement app/evidence_policy.py, integrate report-loop tools and final citation checks; add scoped chat guidance. Keep historical comparisons readable and do not infer acceptance from mismatched products.
- [x] Run focused and full backend regressions.

## Task 2 — Versioned evaluation and live evidence
- [x] Version review records with actual reviewer identity, prompt text SHA256 and answer hashes; preserve historical records without inventing old model versions.
- [x] Run original nine cases against current service. Fix real regressions without weakening assertions. Explicitly strengthen bc-003/006/009 checks with actual evidence.
- [x] Isolated prompt override: baseline -> deliberately broken report prompt -> restored prompt. Save all results and show lowered pass rate, verified restored source hash. Never mutate production prompt for experiment.
- [x] Capture report generation trace screenshot; record trace IDs and acceptance report.

## Task 3 — CI/CD
- [x] Implement tests/offline replay on push and PR, manual secret-backed live regression, artifacts; image build/publish with SHA identifiers after CI.
- [x] Implement configured-target deployment using Compose, health check and rollback; no secrets in repository/artifacts. Document local/remote runner prerequisites.
- [x] Validate YAML, shell syntax, offline replay and deployment failure handling. Report GitHub-run status honestly; publishing requires usable auth and committed sources.

## Task 4 — Acceptance
- [x] Independent specification/code review, full regression and deployment smoke.
- [x] Update Friday task table and README with evidence links; distinguish local validation from actual GitHub CI/CD execution.
