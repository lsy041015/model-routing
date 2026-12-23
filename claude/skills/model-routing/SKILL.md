---
name: model-routing
description: Pick the Claude model, effort level and subagent for a task before delegating it. Use before any Agent/subagent call, when deciding whether to delegate, when a delegated result failed and needs escalating, when switching the main session's model, or when the user asks which model or effort to use.
---

# Model routing

Apply the session defaults, find the task in the table, use its agent, then apply the difficulty overrides. Agents are this plugin's (`model-routing:<name>`). Load a reference file only when its trigger applies.

## 0. Session and delegation defaults

- Only the user can run `/clear` and `/compact`. Tell them in one line at the end of the reply when it is time: `/clear` after a finished task, `/compact` at about 300K tokens, a new session after a day.
- **Stay in main (do not delegate)** when orchestration overhead exceeds the task: 1-2 file mechanical/obvious edits, edits to 1-2 files already loaded in main's context, a single targeted lookup (1-2 Grep/Read calls), or sequential dependent steps on the same 1-2 files. Subagents start with a cold prompt cache and add brief + diff-check overhead.
- **Reuse warm subagents**: for follow-ups on the same files/scope, resume the existing subagent via `SendMessage` (keeps its prompt cache warm) instead of spawning a fresh `Agent`.
- Main does not do bulk reading: a lookup across 3 or more files, a log or large file, or any search sweep goes to `scout` / `reader`. Main keeps the decisions.
- Independent pieces start in one message so they run at once: up to 5 read-only agents (`scout`, `reader`, `classifier`, `extractor`, `reviewer*`, `researcher`), up to 3 writing agents (`implementer*`, `architect`, `critical`, `writer`, `vision` when it edits), each writer with its own worktree when they share a repo.
- After an implementation, start the review on a different agent right away; main reads the diff and runs the checks.
- Brief: name the files and range to read, one job per agent. Ask for the conclusion with `path:line`. From lookup and read agents ask at most 200 words; reviews, plans and implementation reports are as long as their findings need.

## 1. Pick by task

Coding tiers use the cheapest variant at or above a quality floor (Standard Terminal-Bench >= 0.50, Hard >= 0.65, Architecture Intelligence Index >= 60, Critical Terminal-Bench >= 0.67; never `max`). `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/refresh.py" --pick` (or `python3 -I claude/scripts/refresh.py --pick` from a repo clone) recomputes them.

| Task | Agent | Model / effort | Why |
|---|---|---|---|
| Find files, symbols, call sites, config, log lines | `scout` | haiku / low | Wrong answers are cheap to spot; main makes the judgment calls. Thin result: rerun on `reader`. |
| Classify, tag, route or extract fields from many short items | `classifier` | haiku / medium | Lowest cost and latency; output is checkable. |
| Facts or summary from text already at hand: files, logs, pasted docs, a known URL | `reader` | sonnet / low | No account tools needed; a third of the time of Haiku high at a similar hallucination rate. Thin or doubtful result: rerun on `extractor`. |
| Facts found by searching mail, chat or drive, or following many web pages | `extractor` | sonnet / medium | Tool-call loops; Haiku scores far lower on tool workflows. |
| Repeated agent tasks: investigation, triage, drafting reply text (returned in reply; never sends or saves drafts) | `extractor` | sonnet / medium | Well-defined repeat work rarely needs a bigger model. |
| Bug fix, feature from a spec, 2-5 files, tests exist (Standard) | `implementer` | sonnet / medium | Cheapest variant over the Standard floor (Sonnet low is below it). Fails after one fix round: `implementer-hard`. |
| Standard code review, 2-5 files | `reviewer-lite` | sonnet / medium | Same floor, no edits. Doubtful result: `reviewer`. Not for changes to what reaches a physical device (at least Hard). |
| Documents, slides, spreadsheets, reports | `writer` | sonnet / high | Fast iteration, strong eye for layout. Complex financial model or large source pile: `architect`. |
| Debugging with unknown cause, concurrency, multi-process, cross-module, no tests, performance (Hard) | `implementer-hard` | opus / medium | Cheapest variant over the Hard floor. One failed round: pass `effort: high`, then `effort: xhigh`. |
| Hard review or audit | `reviewer` | opus / medium | Same, no edits. Thin result: `effort: high`, then `effort: xhigh`, then `model: "fable"` with `effort: "high"`, then stop. |
| Architecture review | `reviewer` with `effort: "high"` | opus / high | Reviews stay on the read-only reviewer; then `effort: xhigh`, then `model: "fable"` with `effort: "high"`, then stop. |
| Visual output: UI design, 3D modeling, CAD drawings | `implementer-hard` | opus / medium | Hard at minimum; never Haiku or Sonnet. Renders and looks at the result (section 2). A style tweak in 1-2 files stays in main; Architecture-size work goes to `architect`. |
| Browser / computer use, screenshot- or image-heavy loops, checking rendered output | `vision` | opus / medium | Long agentic loops over many images, on the Hard-tier model. |
| Major refactor or migration, executing a multi-step architectural change (Architecture) | `architect` | opus / high | Cheapest variant over the Architecture floor (Opus medium is just below it). |
| Architecture planning, trade-off design, deep research, scientific or quantitative analysis (read-only) | `researcher` | opus / high | Same Architecture floor, mechanically read-only (no edit or connector tools, read-only Bash guard). |
| Security, data-loss risk, production paths (deploys, payments), final release review (Critical) | `implementer-hard` with `effort: high`; `reviewer` with `effort: xhigh` | opus / high; opus / xhigh | Cheapest variant over the Critical floor; the review starts one step higher because it is the last check. Implementation: `effort: xhigh`, then `critical` (fable / high) only after Opus xhigh fails twice. Review: `model: "fable"`, `effort: "high"`, then stop. |
| Easy: 1-2 files, mechanical, one obvious answer | main session | - | A brief and its check cost more than the task. |

Main session (not a subagent):
- Default and "not sure yet": **Opus 5.6 / medium**.
- Chat a person waits on: Sonnet 5.6 / low or medium (Haiku 5.5 for simple chat at volume).
- Long unattended runs, or Opus high still falls short: Opus 5.6 / xhigh.

## 2. Difficulty overrides (hardest signal wins)

- Any Critical signal (security, data loss, production paths, release review) → `implementer-hard` with `effort: high`, reviews on `reviewer` with `effort: xhigh`, whatever the table said; `critical` only for implementations after Opus xhigh fails twice. Critical means the change itself alters what reaches production; other work inside such a repo stays at its normal tier.
- Hardware is an opt-in profile, off by default. Only when the user's rules turn it on, load `references/hardware.md`: changes that alter what reaches a physical device go the Critical path, with a mandatory independent review before any real-device test. With the profile off, rate device work by the normal signals, but any change to what reaches a physical device (command values, stop/safety paths, limits, firmware, control timing, calibration, device buses, and a UI control that sends commands or limits to a device) is at least Hard; only UI styling stays plain Hard. Every agent in this plugin carries the rule: never send commands to a real device, robot or device bus, and never log into or run commands on another machine (ssh, remote shell, a device's web or API endpoint), even if the brief asks; a task that needs that stops and reports. In agents that can edit or run commands it wins over any other permission in the agent file or the brief; they run offline tests or simulation only, and deploys are run by the user or main.
- Visual output (UI design, 3D modeling, CAD drawings) is Hard at minimum, except a style tweak in 1-2 files, which stays in main. The worker (`implementer-hard`) renders it (screenshot, render, exported drawing), looks at the image, fixes what looks worst and reports the path; use `vision` for dedicated browser/visual verification loops, and main opens the reported image itself. Fabrication CAD goes to the Hardware profile and is checked with a dimension table in numbers.
  - Output people will see: the first finished version is a draft. A fresh `vision` that did not make it critiques it like a picky expert (no edits), then the worker takes one more pass. Two rounds at most. The report ends with what is still weak and what could not be checked.
  - Brief with the original drawing, photo or screenshot, not a description of it, and ask what does not match between sources. When a drawing changes, whatever is not marked stays as it was, and the result goes to a new folder.
- No-Fable override: if the user's rules include `model-routing: no Fable`, skip every `fable` step (`critical`, or `reviewer` with `model: "fable"`): the step before it was already Opus xhigh, so stop there and report. This holds even if the line still says to pass opus/xhigh instead, as older versions advised (see `references/switching.md`).
- A clear spec does not make work easy: performance optimization and migrations of 5 files or fewer that can be rolled back go to `implementer-hard`; migrations that change schemas or data or span several modules go to `architect`.
- Escalation chains (each step after one fix round; "failed twice" = two fix rounds still missing the criteria; end of every chain: stop and report). Reviews never escalate to a write-capable agent (`architect`, `critical`):
  - Implementation, Standard → Hard: `implementer` (sonnet/medium) → `implementer-hard` (opus/medium) → `effort: high` → `effort: xhigh` → after Opus xhigh failed twice: `critical` (fable/high).
  - Implementation, Architecture: `architect` (opus/high) → `effort: xhigh` → after Opus xhigh failed twice: `critical` (fable/high).
  - Implementation, Critical / Hardware: `implementer-hard` with `effort: high` → `effort: xhigh` → after Opus xhigh failed twice: `critical` (fable/high).
  - Review, Standard → Hard: `reviewer-lite` (sonnet/medium) → `reviewer` (opus/medium) → `effort: high` → `effort: xhigh` → `reviewer` with `model: "fable"`, `effort: "high"`.
  - Review, Critical / Hardware: `reviewer` with `effort: xhigh` → `reviewer` with `model: "fable"`, `effort: "high"`.
  - Review, Architecture: `reviewer` with `effort: high` → `effort: xhigh` → `model: "fable"`, `effort: "high"`.
- The lookup and read agents (`scout`, `classifier`, `reader`) only get work where a mistake is cheap to spot. Code edits, judgment calls, visual output and account-tool loops (mail, chat, drive) never go to them.

## 3. Before and after delegating

- Brief: goal, success criteria, non-goals, allowed files, and a runnable check. No check → not ready.
- After: read `git status` and the whole diff yourself; run the full checks yourself, once; judge against the success criteria, not the worker's report.
- How much to check: workers run the checks for their change and repeat a passing one only after a further edit; reviewers run only what reproduces a finding. No benchmarks or old/new comparisons unless the task is about them. Critical and Hardware work, migrations and hard-to-reproduce bugs: as much as needed.
- Result misses a criterion → follow `references/escalation.md`. Never jump to `max`.

## 4. Limits

- At most 5 read-only and 3 writing agents at once; parallel edits in one repo → one git worktree each.
- Keep the main context lean: hand verbose reading to `scout` / `reader`, keep main for decisions.

## References (load on demand)

- `references/escalation.md`: a result failed or looks weak; batch re-run strategy (never for Critical, Hardware or device-floor work); brief template.
- `references/costs.md`: comparing cost or speed; prices, benchmark tables, cache and context costs.
- `references/switching.md`: changing the main session's model, mixing models, API compatibility when moving a request between models.
- `references/measure.md`: choosing between models for a recurring workload on your own data; `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" --tokens` (or `python3 -I claude/scripts/usage.py --tokens` from a repo clone) for where the tokens went.
- `references/hardware.md`: only when the user's rules turn the Hardware profile on.
