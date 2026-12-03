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
2. **Effort +1.** Same agent, one effort level up: `implementer-hard` /
   `reviewer` medium → `effort: high`. Sonnet agents already run at high: go
   to step 3.
3. **Tier +1.** `implementer` / `reviewer-lite` (sonnet/high) →
   `implementer-hard` / `reviewer` (opus/medium, then high) → `architect`
   (fable/medium) for Architecture work. Critical work starts on
   `implementer-hard` / `reviewer` with `effort: xhigh`.
4. **Fable high, only after Opus xhigh fails twice** on the same Critical task
   (two fix rounds that still miss the criteria): `critical` (fable/high).
5. **Still failing:** stop and report to the user.

Each tier is the cheapest variant over its quality floor (`scripts/refresh.py
--pick`). Opus xhigh costs about 1.75x high per task for a small Terminal-Bench
gain, so it is kept for Critical work; Hard work stays at opus/medium or high.

## Batches with automatic checks

Run every item at the cheaper tier, then re-run only the failures one tier up.
Example (claude.dev, SWE-bench Pro subset): Opus 5.5 low with failures re-run at
high passed ~97% at ~$0.17/task; every task at high passed 95.3% at $0.29/task.

## Red flags in a worker report

- "Done" without the check command and its output.
- Files changed outside the allowed list.
- A check rewritten or skipped to pass.
- Haiku claiming a fix: Haiku never gets code edits; re-run on the right agent.
