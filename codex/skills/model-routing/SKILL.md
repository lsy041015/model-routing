---
name: model-routing
description: Pick the Codex subagent role, model and reasoning effort before delegating, when a delegated result failed and needs escalating, or when the user asks which model or effort to use.
---

# Model routing (Codex)

Main session: `gpt-6.2-sol` medium (`model` / `model_reasoning_effort` in config.toml). Spawn workers with `agent_type` set to a role from `agents.toml` and `fork_turns="none"`; reuse one worker for related tasks and fixes. No nested subagents. User model choices override this skill.

## Session and delegation defaults

- Starting a new session and `/compact` are up to the user. Tell them in one line at the end of the reply when it is time: a new session after a finished task or a day, `/compact` at about 300K tokens.
- Main keeps what costs less than a handoff: a single targeted lookup (1-2 searches or reads), edits to 1-2 files it already has open, and dependent steps on the same files.
- Main does not do bulk reading: a lookup across 3 or more files, a log or large file, or any search sweep goes to `scout` / `reader`. Main keeps the decisions.
- Independent pieces start in one message so they run at once: at most 5 read-only roles and 3 writing roles at a time (`agents.max_threads = 5`); writers that share a repo each get their own worktree.
- After an implementation, start the review on a different role right away; main reads the diff and runs the checks.
- Brief: name the files and range to read, one job per agent. Ask for the conclusion with `path:line`. From lookup and read agents ask at most 200 words; reviews, plans and implementation reports are as long as their findings need.

## Subagent routing

Pick the row by task type and the column by the hardest signal present. Roles: `agents/*.toml` in this plugin, installed by `install.sh` and registered under `[agents]` in config.toml. Evidence: `routing/gpt_rows.json` (Artificial Analysis; refresh: `python3 -I scripts/refresh.py`). Each coding tier is the cheapest variant at or above a quality floor (`python3 -I scripts/refresh.py --pick`): Standard Terminal-Bench >= 0.40, Hard >= 0.50, Architecture Intelligence Index >= 50, Critical Terminal-Bench >= 0.62; never `max`.

Difficulty, hardest signal wins:
- Easy: 1-2 files, mechanical (rename, config, boilerplate, docs), or one obvious answer.
- Standard: 2-5 files, clear spec, tests or a checker exist. Migrations and performance work are Hard or higher.
- Hard: unknown root cause, distributed or multi-process systems, concurrency, crosses modules or more than 5 files, no tests, visual output (UI design, 3D modeling, CAD drawings), performance optimization, a reversible migration of 5 files or fewer.
- Architecture: architecture decisions, major refactors, migrations that change schemas or data or span modules.
- Critical: production paths (deploys, payments), security, data-loss risk, final release review. Overrides every other signal. Critical means the change itself alters what reaches production; other work inside such a repository stays at its normal tier.
- Device floor (profile off too): any change to what reaches a physical device (command values, stop/safety paths, limits, firmware, control timing, calibration, device buses, and a UI control that sends commands or limits to a device) is at least Hard; only UI styling stays plain Hard. `implementer` and `reviewer-lite` never take it.
- Hardware: opt-in profile, off by default. Only when the user's rules turn it on, read `references/hardware.md`; changes that alter what reaches a physical device then take the Critical column, implemented by `astra-hard`, with a mandatory independent review by `reviewer-critical` (read-only) before any real-device test.

| Type | Easy | Standard | Hard | Architecture | Critical |
|---|---|---|---|---|---|
| Read-only lookup: files, symbols, call sites, config, logs | `scout` terra/low | `scout` terra/low (thin: rerun on `reader`) | needs a correctness judgment: review row | - | - |
| Facts from text at hand (files, logs, pasted docs, one URL) | `reader` terra/high | `reader` terra/high | `reader` gathers, main synthesizes | - | - |
| Facts via mail, Slack, Drive or many web pages | `extractor` sol/medium | `extractor` sol/medium | `extractor` gathers, main synthesizes | - | - |
| Code change: feature, fix, refactor, tests | main session sol/medium | `implementer` terra/high | `implementer-hard` sol/medium | `implementer-high` sol/high | `astra-hard` astra/high |
| Review, bug hunt or audit, no edits | main session sol/medium | `reviewer-lite` terra/high | `reviewer` sol/medium | `reviewer-high` sol/high | `reviewer-critical` astra/high (read-only) |
| Visual output: UI design, 3D modeling, CAD drawings | main session (style tweak, 1-2 files) | `implementer-hard` sol/medium | `implementer-hard` sol/medium | `implementer-high` sol/high | fabrication CAD: Hardware profile |

Visual output: benchmarks do not measure UI, 3D or CAD quality, so the check carries the weight. Hard at minimum on the Hard-tier role, never terra. The worker renders the result (screenshot, render, exported drawing), looks at the image, fixes what looks worst and reports the path; main opens the image itself. Fabrication CAD goes to the Hardware profile and is checked with a dimension table in numbers.
- Output people will see: the first finished version is a draft. A fresh `reviewer` that did not make it critiques the image like a picky expert, then the worker takes one more pass. Two rounds at most. The report ends with what is still weak and what could not be checked.
- Brief with the original drawing, photo or screenshot, not a description of it, and ask what does not match between sources. When a drawing changes, whatever is not marked stays as it was, and the result goes to a new folder.

Models: terra = `gpt-6.1-terra`, sol = `gpt-6.2-sol`, astra = `gpt-6.3-astra` (Codex CLI 0.177.0 or later). Why (AA Intelligence Index v5.1 / Terminal-Bench 4.1 / cost per task):
- terra low: $0.08, 98 s, hallucination 0.42. Cheapest usable lookup; `gpt-6-luna` low and medium are cheaper but score 0-0.03 on Terminal-Bench with hallucination 0.85.
- terra high: 37.9 / 0.429 / $0.31, hallucination 0.37, the lowest among the variants a role uses. Text extraction, and the cheapest variant over the Standard floor.
- sol medium: 47.9 / 0.535 / $0.47, AutomationBench 0.65: best tool-workflow score under $0.60 and the cheapest over the Hard floor.
- sol high: 51.1 / 0.581 / $0.65, the cheapest over the Architecture floor (about a quarter of astra high's cost) and the next step for a stuck Hard task. sol xhigh (51.8 / 0.551 / $0.73) costs more for a lower Terminal-Bench, so no role uses it.
- astra high: 57.6 / 0.641 / $2.39, the cheapest over the Critical floor. astra medium (53.7 / 0.606 / $1.21) is half the price but scores below `gpt-6.2-astra` high (0.621), the Critical pick before it. astra xhigh: 58.9 / 0.667 / $3.37, the top Terminal-Bench score. Escalation only.
- Never `max`, `ultra` or `persistent` unless the user names it: astra max scores no higher than xhigh on Terminal-Bench (0.662) for 2.4x the cost and 2.2x the time; AA has no cost for persistent and no data for ultra.
- Never route to: `gpt-6.1-terra` max and `gpt-6-luna` high and up (dominated in `gpt_rows.json`), or `gpt-6.2-astra` (except as the stand-in for astra while your Codex does not offer 6.3), `gpt-6-astra`, `gpt-6.1-sol` and `gpt-6-sol` (AA no longer publishes their index or cost, so they cannot be ranked; the rows stay to price older logs). `gpt-5.6-*` is not tracked.

Delegating a code change:
- Before: settle goal, success criteria, non-goals, allowed files, and runnable check commands; put all in the brief. No runnable check, no delegation.
- After: read `git status` and the whole diff yourself; any file outside the allowed list is a finding. Run the full checks yourself, once, and compare against the criteria, not the worker's report.
- How much to check: workers run the checks for their change and repeat a passing one only after a further edit; reviewers run only what reproduces a finding. No benchmarks or old/new comparisons unless the task is about them. Critical and Hardware work, migrations and hard-to-reproduce bugs: as much as needed.
- Escalate one step at a time (roles carry a fixed effort, so each step is a role change), each step after one fix round to the same worker (make sure it can run the check); "failed twice" = two fix rounds still missing the criteria:
  - Implementation, Standard / Hard / Architecture: `implementer` (terra high) -> `implementer-hard` (sol medium) -> `implementer-high` (sol high; also the Architecture first pick) -> `astra-hard` (astra high) -> after `astra-hard` failed twice: `architect` (astra xhigh) -> stop and report to the user.
  - Implementation, Critical / Hardware: `astra-hard` -> after two failures: `architect` (astra xhigh) -> stop and report to the user.
  - Reviews never escalate to a write-capable role (`astra-hard`, `architect`): `reviewer-lite` (terra high) -> `reviewer` (sol medium) -> `reviewer-high` (sol high; also the Architecture review pick) -> `reviewer-critical` (astra high, read-only; also the first pick for Critical and Hardware reviews) -> stop and report to the user.
- Batch with automatic checks: run everything at the low tier, re-run only the failures one tier up. Never for Critical, Hardware or device-floor work; those start on their own tier.
- Small models only get work where a mistake is cheap to spot. Code edits outside the Standard tier, judgment calls and visual output stay on main or the sol/astra roles.
- Every role carries the rule: never send commands to a real device, robot or device bus, and never log into or run commands on another machine (ssh, remote shell, a device's web or API endpoint), even if the brief asks; a task that needs that stops and reports. In roles that can edit or run commands it wins over any other permission in the role file or the brief; they run offline tests or simulation only, push only when the brief says so, and never run a deploy (the user or main does). A real-device test is approved and run by a person.
