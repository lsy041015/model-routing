---
name: model-routing
description: Pick the Codex subagent role, model and reasoning effort before delegating, when a delegated result failed and needs escalating, or when the user asks which model or effort to use.
---

# Model routing (Codex)

Main session: `gpt-6.2-sol` medium (`model` / `model_reasoning_effort` in config.toml). Spawn workers with `agent_type` set to a role from `agents.toml` and `fork_turns="none"`; reuse one worker for related tasks and fixes. No nested subagents. User model choices override this skill.

## Session and delegation defaults

- Start a new session after each finished task; compact at about 300K tokens; never keep one session past a day.
- Main does not do bulk reading: a lookup across 3 or more files, a log or large file, or any search sweep goes to `scout` / `reader`. Main keeps the decisions.
- Independent pieces start in one message so they run at once: at most 5 read-only roles and 3 writing roles at a time (`agents.max_threads = 5`); writers that share a repo each get their own worktree.
- After an implementation, start the review on a different role right away; main reads the diff and runs the checks.
- Brief: name the files and range to read, one job per agent. Ask for the conclusion with `path:line`, at most 200 words.

## Subagent routing

Pick the row by task type and the column by the hardest signal present. Roles: `agents/*.toml` in this plugin, installed by `install.sh` and registered under `[agents]` in config.toml. Evidence: `routing/gpt_rows.json` (Artificial Analysis; refresh: `python3 -I scripts/refresh.py`). Each coding tier is the cheapest variant at or above a quality floor (`python3 -I scripts/refresh.py --pick`): Standard Terminal-Bench >= 0.40, Hard >= 0.50, Architecture Intelligence Index >= 55, Critical Terminal-Bench >= 0.59; never `max`.

Difficulty, hardest signal wins:
- Easy: 1-2 files, mechanical (rename, config, boilerplate, docs), or one obvious answer.
- Standard: 2-5 files, clear spec, tests or a checker exist. Migrations and performance work are Hard or higher.
- Hard: unknown root cause, distributed or multi-process systems, concurrency, crosses modules or more than 5 files, no tests, visual output (UI design, 3D modeling, CAD drawings), performance optimization, a reversible migration of 5 files or fewer.
- Architecture: architecture decisions, major refactors, migrations that change schemas or data or span modules; also a Hard task still failing after one fix round.
- Critical: production paths (deploys, payments), security, data-loss risk, final release review. Overrides every other signal. Critical means the change itself alters what reaches production; other work inside such a repository stays at its normal tier.
- Hardware: opt-in profile, off by default. Only when the user's rules turn it on, read `references/hardware.md`; changes that alter what reaches a physical device then take the Critical column with a mandatory independent review before any real-device test.

| Type | Easy | Standard | Hard | Architecture | Critical |
|---|---|---|---|---|---|
| Read-only lookup: files, symbols, call sites, config, logs | `scout` terra/low | `scout` terra/low (thin: rerun on `reader`) | needs a correctness judgment: review row | - | - |
| Facts from text at hand (files, logs, pasted docs, one URL) | `reader` terra/high | `reader` terra/high | `reader` gathers, main synthesizes | - | - |
| Facts via mail, Slack, Drive or many web pages | `extractor` sol/medium | `extractor` sol/medium | `extractor` gathers, main synthesizes | - | - |
| Code change: feature, fix, refactor, tests | main session sol/medium | `implementer` terra/high | `implementer-hard` sol/medium | `implementer-xhigh` sol/xhigh | `astra-hard` astra/high |
| Review, bug hunt or audit, no edits | main session sol/medium | `reviewer-lite` terra/high | `reviewer` sol/medium | `reviewer-xhigh` sol/xhigh | `astra-hard` astra/high (brief says review) |
| Visual output: UI design, 3D modeling, CAD drawings | main session (style tweak, 1-2 files) | `implementer-hard` sol/medium | `implementer-hard` sol/medium | `implementer-xhigh` sol/xhigh | fabrication CAD: Hardware profile |

Visual output: benchmarks do not measure UI, 3D or CAD quality, so the check carries the weight. Hard at minimum on the Hard-tier role, never terra. The worker renders the result (screenshot, render, exported drawing), looks at the image and reports the path; main opens the image itself. Fabrication CAD goes to the Hardware profile and is checked with a dimension table in numbers.

Models: terra = `gpt-6.1-terra`, sol = `gpt-6.2-sol`, astra = `gpt-6.2-astra`. Why (AA Intelligence Index / Terminal-Bench / cost per task):
- terra low: $0.07, 69 s, hallucination 0.42. Cheapest usable lookup; `gpt-6-luna` is cheaper but Terminal-Bench 0-0.13 and hallucination 0.79-0.85.
- terra high: 42.4 / 0.419 / $0.26, hallucination 0.37, lowest of all variants. Text extraction, and the cheapest variant over the Standard floor.
- sol medium: 52.7 / 0.561 / $0.41, AutomationBench 0.70: best tool-workflow value and the cheapest over the Hard floor. sol high (0.586, $0.56) has no role; a stuck Hard task moves up a tier instead.
- sol xhigh: 55.7 / 0.561 / $0.65, the cheapest over the Architecture floor (about a quarter of astra's cost).
- astra high: 60.1 / 0.601 / $2.07, the cheapest over the Critical floor. astra xhigh: 61.6 / 0.641 / $2.52, the top Terminal-Bench score. Escalation only.
- Never `max` or `ultra` unless the user names it: astra max = xhigh on Terminal-Bench (0.641) for +59% cost and +85% time; ultra has no AA data.
- Dominated, never route to: `gpt-6.1-sol`, `gpt-6-sol`, `gpt-6-astra` (beaten by the 6.2 versions on every axis), all `gpt-5.6-*` (5.6-luna xhigh Terminal-Bench 0.035), `gpt-6-luna` high and up.

Delegating a code change:
- Before: settle goal, success criteria, non-goals, allowed files, and runnable check commands; put all in the brief. No runnable check, no delegation.
- After: read `git status` and the whole diff yourself; any file outside the allowed list is a finding. Run the checks yourself and compare against the criteria, not the worker's report.
- Escalate one step at a time (roles carry a fixed effort, so there is no effort step): 1. one fix round to the same worker (make sure it can run the check); 2. one tier up: `implementer`/`reviewer-lite` (terra high) -> `implementer-hard`/`reviewer` (sol medium) -> `implementer-xhigh`/`reviewer-xhigh` (sol xhigh); 3. sol xhigh failed twice on an Architecture task -> `astra-hard`; 4. `astra-hard` failed twice (Critical or Architecture) -> `architect` (astra xhigh); 5. that failed too: stop and report to the user.
- Small models only get work where a mistake is cheap to spot. Code edits outside the Standard tier, judgment calls and visual output stay on main or the sol/astra roles.
- Agents never send commands to a real device, bus or remote host; a real-device test is approved and run by a person.
