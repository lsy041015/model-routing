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
   - Standard: `implementer` (sonnet/medium) → the Hard chain.
   - Hard: `implementer-hard` opus/medium → `effort: high` → `effort: xhigh` →
     after Opus xhigh failed twice: `critical` (fable/high).
   - Architecture: `architect` (opus/high) → `effort: xhigh` → after Opus xhigh
     failed twice: `critical` (fable/high).
   - Critical / Hardware: `implementer-hard` with `effort: high` →
     `effort: xhigh` → after Opus xhigh failed twice: `critical` (fable/high).

   Reviews never escalate to a write-capable agent (`architect`, `critical`);
   every step stays on the read-only `reviewer` through Agent overrides:
   - Standard → Hard: `reviewer-lite` (sonnet/medium) → `reviewer` opus/medium →
     `effort: high` → `effort: xhigh` → `model: "fable"`, `effort: "high"`.
   - Critical / Hardware: `reviewer` with `effort: xhigh` → `model: "fable"`,
     `effort: "high"`.
   - Architecture: `reviewer` with `effort: high` → `effort: xhigh` →
     `model: "fable"`, `effort: "high"`.
3. **End of the chain still failing:** stop and report to the user.

Each tier is the cheapest variant over its quality floor (`python3 -I
"${CLAUDE_PLUGIN_ROOT}/scripts/refresh.py" --pick`). Opus xhigh costs about 1.6x high per task for +0.01 Terminal-Bench, so
implementations reach it only as an escalation step; Critical and Hardware
reviews start on it because they are the last check.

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
