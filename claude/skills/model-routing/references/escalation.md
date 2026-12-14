# Escalation and briefs

## Brief template

```
Goal: <one sentence>
Success criteria: <observable outcomes>
Non-goals: <what not to touch or change>
Allowed files: <paths or globs>
Checks: <exact commands that fail when the change is wrong>
Mode: implement | review (no edits)
```

A brief without a runnable check is not ready. Giving the worker a way to verify
its own work (test, build, a script that calls the endpoint) is usually cheaper
and faster than raising effort.

## When a result misses a criterion

Go one step at a time; stop at the first step that works.

1. **Self-check.** Make sure the worker can run a check that fails on the wrong
   result. Send one fix round to the same agent (SendMessage), with the failing
   output.
2. **Next step of the task's chain.** "Failed twice" means two fix rounds that
   still miss the criteria. Escalating model or effort requires a **new `Agent`
   call** with the higher `effort` / `model` (pass the prior diff and failing
   output); `SendMessage` resumes the same worker and cannot change its model or
   effort.
   Implementations:
   - Standard: `implementer` (sonnet/high, already at high) → the Hard chain.
   - Hard: `implementer-hard` opus/medium → `effort: high` → `effort: xhigh` →
     after Opus xhigh failed twice: `critical` (fable/high).
   - Architecture: `architect` (fable/medium) → after two failed rounds:
     `critical` (fable/high, an effort step on the same model).
   - Critical / Hardware: `implementer-hard` with `effort: xhigh` → after two
     failures: `critical` (fable/high).

   Reviews never escalate to a write-capable agent (`architect`, `critical`);
   every step stays on the read-only `reviewer` through Agent overrides:
   - Standard → Hard: `reviewer-lite` (sonnet/high) → `reviewer` opus/medium →
     `effort: high` → `effort: xhigh` → `model: "fable"`, `effort: "high"`.
   - Critical / Hardware: `reviewer` with `effort: xhigh` → `model: "fable"`,
     `effort: "high"`.
   - Architecture: `reviewer` with `model: "fable"`, `effort: "medium"` →
     `effort: "high"`.
3. **End of the chain still failing:** stop and report to the user.

Each tier is the cheapest variant over its quality floor (`scripts/refresh.py
--pick`). Opus xhigh costs about 1.75x high per task for a small Terminal-Bench
gain, so it is the Critical first pick; Hard work reaches it only as an
escalation step after medium and high failed.

## Batches with automatic checks

Run every item at the cheaper tier, then re-run only the failures one tier up.
Never for Critical, Hardware or device-floor work; those start on their own tier.
Example (claude.dev, SWE-bench Pro subset): Opus 5.5 low with failures re-run at
high passed ~97% at ~$0.17/task; every task at high passed 95.3% at $0.29/task.

## Red flags in a worker report

- "Done" without the check command and its output.
- Files changed outside the allowed list.
- A check rewritten or skipped to pass.
- Haiku claiming a fix: Haiku never gets code edits; re-run on the right agent.
