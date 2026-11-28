# Runtime steering and capacity validation

**Goal:** Accept bounded user instructions during chat/report execution, inject at complete message boundaries, guard commits, and measure concurrent workload behavior.

**Architecture:** A SQLite instruction inbox keyed by chat request/report job carries revisioned, idempotent user messages. Each loop tracks its own cursor; report save/turn completion check the accepted revision in the same transaction. Multi-agent runs invalidate affected stages. Bounded HTTP admission and an upstream model limiter protect memory, connections and SQLite; cancellation/instruction endpoints remain accessible.

- [x] Write failing tests for batched tool ordering, late final-answer instructions, terminal-state rejection, instruction limits, commit races and admission release.
- [x] Implement app/runtime_instructions.py and shared-loop checkpoints for full and streaming chat. Integrate CanvasTurn and report jobs, including scoped multi-agent replay and persistence.
- [x] Add frontend supplement controls. Running chat input stays editable; explicitly independent questions queue for a later turn. Report supplements target the active generation job.
- [x] Implement bounded admission/model calls and runtime metrics, preserving fast cancellation and polling routes.
- [x] Run full regressions. Deploy to Docker without interrupting active user jobs.
- [x] Run an isolated fake-provider pressure instance with 1/8/16/32/64/128 concurrency and mixed report bursts, cancellation and steering; collect response and CPU/RSS samples. Run a bounded real-provider smoke/concurrency check separately.
- [x] Write reproducible scripts plus a report distinguishing measured workload limits from hardware/OOM limits and external-provider behavior.
