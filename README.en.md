<p align="center">
  <img src="assets/model-routing-banner.png" alt="model-routing — subagents routed to the right model" width="560">
</p>

<p align="center"><a href="README.md">한국어</a> · <b>English</b></p>

# model-routing

A Claude Code and Codex CLI plugin that sends each subagent to the model and reasoning effort its task actually needs.

I kept catching my subagents doing easy lookups on the most expensive model, so I wrote down which model each kind of task
should get and packaged that table, plus the agents that follow it, as a plugin. I run it every day. Each plugin routes only to
its own vendor's models; the session defaults, difficulty scale, delegation checklist and escalation order are shared in
[`core/RULES.md`](core/RULES.md).

### Default

| Tier | Used for | Claude Code | Codex |
|---|---|---|---|
| Lookup | find files, symbols, config, log lines | `scout` haiku / low | `scout` terra / low |
| Read | facts from files, logs, pasted docs, one URL | `reader` haiku / high | `reader` terra / high |
| Tool loops | facts via mail, chat, drive or many web pages | `extractor` sonnet / medium | `extractor` sol / medium |
| Standard | 2-5 file change or review with tests | `implementer`, `reviewer-lite` sonnet / high | `implementer`, `reviewer-lite` terra / high |
| Hard | unknown cause, concurrency, cross-module, no tests, performance, visual output | `implementer-hard`, `reviewer` opus / medium (high after one failed round) | `implementer-hard`, `reviewer` sol / medium |
| Architecture | architecture decisions, major refactors, schema or data migrations | `architect` fable / medium | `implementer-xhigh`, `reviewer-xhigh` sol / xhigh |
| Critical | production paths (deploys, payments), security, data loss, final release review | `implementer-hard`, `reviewer` opus / xhigh | `astra-hard` astra / high |
| Escalation | only after the Critical pick failed twice on the same task | `critical` fable / high | `architect` astra / xhigh |

Standard through Critical use the cheapest variant at or above a quality floor: Terminal-Bench 0.40 for Standard, 0.50 for Hard,
Intelligence Index 55 for Architecture, Terminal-Bench 0.59 for Critical. Ties go to the faster one, and `max` is never picked.
`scripts/refresh.py --pick` recomputes the picks from the stored numbers.

### Hardware profile (off by default)

| Tier | Used for | Claude Code | Codex |
|---|---|---|---|
| Hardware | changes that alter what reaches a physical device: command values, stop and safety paths, limits, firmware, control-loop timing, calibration, device buses, CAD dimensions that go to fabrication | `implementer-hard` opus / xhigh, reviewed by a separate `reviewer` at opus / xhigh | `astra-hard` astra / high, reviewed by a separate `astra-hard` |
| Escalation | only after Opus xhigh / astra high failed twice | `critical` fable / high | `architect` astra / xhigh |

### What goes in each tier

When several signals apply, the highest tier wins.

| Tier | Tasks |
|---|---|
| Easy | 1-2 file mechanical edits (rename, config value, boilerplate, docs), one obvious answer, a small UI style tweak. Not delegated; the main session does it |
| Standard | 2-5 file changes and reviews with a clear spec and tests or a checker |
| Hard | unknown root cause, multi-process systems (services, message buses, simulators), concurrency, crossing modules or more than 5 files, no tests, performance work, a small reversible migration, visual output (UI design, 3D modeling, CAD drawings) |
| Architecture | architecture decisions, major refactors, migrations that change schemas or data or span modules, a Hard task still failing after one fix round |
| Critical | production paths (deploys, payments), security, data-loss risk, final release review |
| Hardware (profile) | changes to what reaches a physical device: command values, stop and safety paths, limits, firmware, control-loop timing, calibration, device buses (CAN and the like), CAD dimensions that go to fabrication |

Some tasks are routed by kind, whatever their difficulty:

| Task | Goes to |
|---|---|
| Find: files, symbols, call sites, config values, where a log line is | Lookup (`scout`) |
| Read or summarize: files, logs, pasted docs, a known web page | Read (`reader`) |
| Investigate: search mail, chat, drive or many web pages for facts | Tool loops (`extractor`) |

Easy-to-miss boundaries:

- Inside a device repository, simulation, benchmarks, measurement and UI are Hard, not Hardware.
- Migrations and performance work are Hard or higher even with a clear spec.

What it does:

- **Session defaults** — `/clear` after each task, `/compact` around 300K tokens, no session past a day. The main session doesn't do
  bulk reading: a sweep over 3+ files, a log, or a search goes to `scout`/`reader`. Independent pieces start in one message (up to
  5 read-only and 3 writing agents, writers in separate worktrees), and a review starts on a different agent right after each
  implementation. Briefs name the files and range to read; reports are the conclusion with `path:line`, at most 200 words. These save
  more tokens than any model choice.
- **Pick the model for the task** — lookups go to the cheapest model, scoped changes to the middle one, unknown causes and
  production paths to the strong one. Easy 1-2 file changes are not delegated; the main session just does them.
- **Delegation checklist** — before handing work off: goal, success criteria, non-goals, allowed files and a check command to run.
  Afterwards: read the diff and run the checks yourself. No check command, no delegation.
- **Step-by-step escalation** — a failed worker gets one fix round, then one effort level up, then the task moves up one tier, and the
  most expensive model only comes in after two failures. `max` only when the user asks for it by name.
- **Visual output** — UI design, 3D modeling and CAD drawings are Hard at minimum, on the Hard-tier model, never the cheap ones. The
  worker renders the result, looks at the image and reports its path; the main session opens the image itself. CAD that goes to
  fabrication moves to the Hardware profile and is checked with a dimension table in numbers.
- **Benchmark refresh** — `scripts/refresh.py` re-pulls Intelligence Index, Terminal-Bench, hallucination rate, and cost and time per
  task from [Artificial Analysis](https://artificialanalysis.ai).
- **Real usage** — `scripts/usage.py` reads this machine's logs and shows which model and effort your subagents actually ran on, and
  with `--tokens`, which agents the tokens went to.

A few things I paid attention to:

- Every number is from AA. Claude Opus xhigh costs 1.75x high per task ($6.05 vs $3.47) for +0.03 Terminal-Bench (0.596 vs 0.566),
  so xhigh is kept for Critical work. Architecture goes to Fable medium: about the same Intelligence Index as Opus xhigh (56.4 vs
  57.4), cheaper ($3.80 vs $6.05) and faster.
- On Codex the floors move Standard down to terra high (Terminal-Bench 0.419, $0.26), Hard to sol medium and Critical to astra high.
  sol high has no role, so a stuck Hard task moves straight up one tier.
- Extraction and summaries go where hallucination is low: Haiku high 0.389, Codex terra high 0.370, versus 0.64-0.67 for Opus.
- "Critical" means the change itself reaches production. Device control moved into the Hardware profile; most people don't need it,
  so it is off by default, and even when on, simulation, local benchmarks, measurement and UI work stay Hard.
- Codex usage is read from `state_<n>.sqlite`, not rollout files. Codex now keeps subagent records in that DB; reading only the
  files found 1 of 329 runs. The DB has no per-call tokens, so only `--tokens` reads the rollout files.

## Layout

| Path | What |
|---|---|
| `core/` | shared rules, the Hardware profile `profiles/hardware.md`, the AA scraper `aa.py`, `sync.py` that copies them into each plugin |
| `claude/` | Claude Code plugin: skill, 12 agents, `routing/routing.json` |
| `codex/` | Codex plugin: skill, 11 role files + `install.sh`, `routing/gpt_rows.json` |

Branches `core`, `claude` and `codex` hold each part's history; `main` merges them.

## Claude Code

| Agent | Model | Effort | Use for |
|---|---|---|---|
| `scout` | haiku | low | find files, symbols, call sites, config values, log lines (read-only) |
| `classifier` | haiku | medium | classify, tag, route or extract fields from many short items |
| `reader` | haiku | high | facts or a summary from files, logs, pasted docs, one known URL |
| `extractor` | sonnet | medium | facts via mail, chat, drive or many web pages; repeated investigation (read-only) |
| `implementer` | sonnet | high | Standard change: 2-5 files, clear spec, tests |
| `reviewer-lite` | sonnet | high | Standard review, no edits |
| `writer` | sonnet | high | documents, slides, spreadsheets, reports |
| `implementer-hard` | opus | medium (high after one failed round, xhigh for Critical / Hardware) | Hard change: unknown cause, concurrency, cross-module, no tests, performance, UI / 3D / CAD |
| `reviewer` | opus | medium (high after a thin result, xhigh for Critical / Hardware) | Hard review, audit or bug hunt, no edits |
| `vision` | opus | medium | browser, computer use, screenshot- or image-heavy loops, checking rendered output |
| `architect` | fable | medium | Architecture first pick: architecture decisions, major refactors, migrations, deep research |
| `critical` | fable | high | Critical / Hardware escalation, only after Opus xhigh failed twice |
| main session | opus | medium | Easy 1-2 file changes, planning, final verification |

## Codex CLI

| Role | Model | Reasoning effort | Sandbox | Use for |
|---|---|---|---|---|
| `scout` | gpt-6.1-terra | low | read-only | find files, symbols, call sites, config |
| `reader` | gpt-6.1-terra | high | read-only | facts or a summary from text at hand |
| `extractor` | gpt-6.2-sol | medium | read-only | facts via mail, chat, drive or many web pages |
| `implementer` | gpt-6.1-terra | high | workspace-write | Standard change: 2-5 files, clear spec, tests |
| `reviewer-lite` | gpt-6.1-terra | high | read-only | Standard review, no edits |
| `implementer-hard` | gpt-6.2-sol | medium | workspace-write | Hard change, including UI / 3D / CAD |
| `reviewer` | gpt-6.2-sol | medium | read-only | Hard review |
| `implementer-xhigh` | gpt-6.2-sol | xhigh | workspace-write | Architecture change (first pick) |
| `reviewer-xhigh` | gpt-6.2-sol | xhigh | read-only | Architecture review (first pick) |
| `astra-hard` | gpt-6.2-astra | high | workspace-write | Critical / Hardware first pick; Architecture escalation after sol xhigh failed twice |
| `architect` | gpt-6.2-astra | xhigh | workspace-write | escalation, only after astra high failed twice |
| main session | gpt-6.2-sol | medium | - | Easy 1-2 file changes, planning, final verification |

## Install

Claude Code:

```
/plugin marketplace add lsy041015/model-routing
/plugin install model-routing@model-routing
```

Agents are named `model-routing:<agent>`, e.g. `model-routing:scout`. Needs Claude Code v2.1.293 or later. A few things the plugin
can't set for you:

- Built-in `general-purpose` and `Plan` inherit your main model. Make them cheaper in `~/.claude/settings.json`:
  `{ "env": { "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet" } }`
- To run the built-in `Explore` on Haiku, copy [`claude/extras/Explore.md`](claude/extras/Explore.md) to `~/.claude/agents/Explore.md`.
- No Fable access? In `architect` and `critical`, change `model: fable` to `model: opus` and set `effort: xhigh`.
- Rules always on: add `Before any Agent call, follow the model-routing skill.` to `~/.claude/CLAUDE.md`.

Codex CLI:

```
codex plugin marketplace add lsy041015/model-routing
codex plugin add model-routing@model-routing
sh codex/install.sh        # from a clone: copies the role files into ~/.codex/agents
```

A Codex plugin can't register subagents, so `install.sh` copies `codex/agents/*.toml` into `$CODEX_HOME/agents` (existing files
are kept unless `--force`; role files from an older version have different models, so reinstall them with `--force`) and prints the
`[agents]` block for `config.toml`; it never edits `config.toml`. Recommended main session: `gpt-6.2-sol` at medium. Rules always
on: add `Before spawning a subagent, follow the model-routing skill.` to `~/.codex/AGENTS.md`.

### Turning on the Hardware profile

If you work on code that sends values to real devices (robots, machines, firmware), add one line to your rules file
(`~/.claude/CLAUDE.md` for Claude Code, `~/.codex/AGENTS.md` for Codex):

```
model-routing: Hardware profile on.
```

With it on, changes that alter what reaches a device start on the Critical pick, and before any real-device test a different
reviewer at the Critical level checks them against a list: limits and saturation, emergency stop, timeouts and lost links, units
and frames, and that every failure ends in a stop. Agents never send commands to a real device, bus or remote host; a real-device
test is approved and run by a person. Details: [`core/profiles/hardware.md`](core/profiles/hardware.md).

## Measuring

```
python3 -I claude/scripts/usage.py 2026-11-01 [CUTOFF]   # ~/.claude/projects
python3 -I claude/scripts/usage.py --tokens 7            # which agents the last 7 days' tokens went to
python3 -I codex/scripts/usage.py 2026-11-01 [CUTOFF]    # ~/.codex/state_<n>.sqlite
python3 -I codex/scripts/usage.py --tokens 7             # same view, from rollout files
python3 -I <plugin>/scripts/refresh.py --dry-run         # re-pull AA numbers
python3 -I <plugin>/scripts/refresh.py --pick            # recompute each tier's pick from stored numbers (no network)
```

With `CUTOFF`, counts are split into before and after (say, a rule change). Claude counts output tokens; Codex counts the input +
output total Codex records. `--tokens` shows, per agent: calls, input-side tokens and their share, average context per call, calls
over 200K, output, and estimated API cost. It warns when one session holds over half the tokens or when the Standard agent
(`implementer`) never ran.

## Rough edges

- AA numbers are API prices and public benchmarks, not your workload. For recurring work, run a few real tasks with an outcome check
  on two models and compare score against spend.
- `writer`, `vision` and UI / 3D / CAD output have no matching AA benchmark, so they aren't backed by numbers; the render-and-look
  check covers that gap.
- `--tokens` cost is an estimate at list price; it ignores Haiku's over-100K rate and approximates Codex cache pricing.
- `extractor` blocks connector write tools by their CLI names (`mcp__claude_ai_Gmail__send_message`, ...). Apps that name connectors
  by id are covered only by its instructions.
- AA has no API, only page data. If the page format changes, `refresh.py` stops with "no records found" rather than writing wrong
  numbers.

MIT licensed.
