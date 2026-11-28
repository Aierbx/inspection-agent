# Report Agent Comparison Implementation Plan

> **For agentic workers:** Use executing-plans inline in this session. User authorized implementation; keep existing workspace changes and do not commit unrelated work.

**Goal:** Compare single and sub-agent-as-tool report generation through the workbench, existing evaluation pipeline and Langfuse.

**Architecture:** Extend the shared agent_loop with explicit per-call prompt/schema/dispatcher permissions. A report controller invokes planning, evidence, writing and audit agents as tools, holding immutable input and actual retrieval evidence in server state. Background report jobs remove the HTTP gateway wait; report refinement remains the existing single loop.

**Tech Stack:** FastAPI, asyncio, SQLite, Pydantic, existing OpenAI-compatible model and Langfuse observations, HTML/JS.

### Task 1: Scoped loop and code checks
- [x] Add failing tests in tests/test_report_agents.py for an empty tool allowlist and a hallucinated forbidden tool call. Call agent_loop(..., tool_schemas=[], system_prompt='writer') and assert the dispatcher is never invoked.
- [x] Extend app/agent/loop.py with system_prompt, tool_schemas, tool_executor and execution counters; validate the allowlist before dispatch.
- [x] Add app/report_quality.py: deterministic JSON fact ledger, defect coverage, structured numeric comparison, citation/standard and template checks. Tests inject omitted defects, altered counts and nonexistent standard IDs.

### Task 2: Generation architecture and asynchronous jobs
- [x] Add app/report_agents.py with separate controller/planner/retriever/writer/auditor prompts, bounded stages, per-role tool schemas, shared immutable input, one bounded repair and hard overall deadline.
- [x] Add SQLite report job routes in app/routers/report_jobs.py. POST returns 202; GET returns stage/status/result; cancel persists intent and cancels the task; restart marks unfinished jobs interrupted.
- [x] Expose single/multi selection to generation and keep refine_report unchanged. Extend GenerateResponse with optional strategy/quality/metrics fields.
- [x] Verify task restart/timeout/cancellation using fake loops and isolated SQLite.

### Task 3: Evaluation and frontend
- [x] Create eval/report_architecture_cases.jsonl from project inspection inputs: multiple defects, low confidence, missing dimensions, incompatible product family, numbered evidence and empty/invalid cases.
- [x] Add paired report comparison job mode. Both strategies receive identical input and deterministic checks; retain separate traces, timings, counters and per-case outputs. Optional blinded model judge is explicit and versioned; ordinary regression human-verdict policy stays unchanged.
- [x] Add workbench generation strategy, polling and recovery. Add comparison dataset/results table and side-by-side outputs; do not make the browser wait on a long POST.

### Task 4: Verification and deployment
- [x] Run `node --test tests/*.test.cjs` and isolated Docker `python -m unittest discover -s tests -q`.
- [x] Build CSS and Docker, verify job API and frontend without running a costly live evaluation batch (the user will evaluate).
- [x] Document endpoints, role permissions, budgets, metric definitions and limitations in eval/README.md and README.md; link prepared dataset.

Validation: 73 backend tests, 9 frontend tests; two live generation smoke jobs completed, nested Langfuse traces verified. Full paired dataset intentionally left for the user.
