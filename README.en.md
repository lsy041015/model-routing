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
| Read | facts from files, logs, pasted docs, one URL | `reader` sonnet / low | `reader` terra / high |
| Tool loops | facts via mail, chat, drive or many web pages | `extractor` sonnet / medium | `extractor` sol / medium |
| Standard | 2-5 file change or review with tests | `implementer`, `reviewer-lite` sonnet / medium | `implementer`, `reviewer-lite` terra / high |
| Hard | unknown cause, concurrency, cross-module, no tests, performance, visual output, changes to what reaches a device | `implementer-hard`, `reviewer` opus / medium (then high, then xhigh) | `implementer-hard`, `reviewer` sol / medium (then sol / high) |
| Architecture | architecture decisions, major refactors, schema or data migrations | `architect`, `reviewer` opus / high (then xhigh) | `implementer-high`, `reviewer-high` sol / high |
| Critical | production paths (deploys, payments), security, data loss, final release review | `implementer-hard` opus / high (then xhigh); reviews: `reviewer` opus / xhigh | `astra-hard`, `reviewer-critical` astra / high |
| Escalation | implementation only, after the last pick of a chain failed twice on the same task | `critical` fable / high | `architect` astra / xhigh |

The escalation chains. Each step comes after one fix round on the same worker; when the end of a chain fails, stop and report to
the user.

- Claude implementation, Hard: opus medium → high → xhigh → after xhigh failed twice, `critical` fable / high
- Claude implementation, Architecture (`architect`) and Critical / Hardware (`implementer-hard`): opus high → xhigh → after xhigh failed twice, `critical` fable / high
- Claude reviews: `reviewer-lite` sonnet / medium → `reviewer` opus / medium → high → xhigh → `reviewer` with `model: "fable"`, `effort: "high"` → stop. Architecture reviews start at `reviewer` high, Critical / Hardware reviews at `reviewer` xhigh
- Codex implementation: terra high → sol medium → sol high (`implementer-high`, also the Architecture pick) → `astra-hard` astra / high → after two failures, `architect` astra / xhigh
- Codex implementation, Critical / Hardware: `astra-hard` → after two failures, `architect`
- Codex reviews: `reviewer-lite` terra / high → `reviewer` sol / medium → `reviewer-high` sol / high (also the Architecture review pick) → `reviewer-critical` astra / high (read-only, also the first pick for Critical / Hardware reviews) → stop

Reviews only ever move up on read-only agents; they never go to the write-capable `architect`, `critical` or `astra-hard`.

Standard through Critical use the cheapest variant at or above a quality floor: for Claude, Terminal-Bench 0.50 for Standard,
0.65 for Hard, Intelligence Index 60 for Architecture, Terminal-Bench 0.67 for Critical. For Codex the floors
are 0.40, 0.50, Intelligence Index 50 and 0.62. Ties go to the faster one, and `max` is never picked.
`scripts/refresh.py --pick` recomputes the picks from the stored numbers.

### Hardware profile (off by default)

| Tier | Used for | Claude Code | Codex |
|---|---|---|---|
| Hardware | changes that alter what reaches a physical device: command values, stop and safety paths, limits, firmware, control-loop timing, calibration, device buses, CAD dimensions that go to fabrication | `implementer-hard` opus / high, reviewed by a separate `reviewer` at opus / xhigh | `astra-hard` astra / high, reviewed by the read-only `reviewer-critical` at astra / high |
| Escalation | implementation only, after Opus xhigh / astra high failed twice | `critical` fable / high | `architect` astra / xhigh |
| Review escalation | after a thin review still falls short following one follow-up | `reviewer` with `model: "fable"`, `effort: "high"` | none: stops at `reviewer-critical` |

### What goes in each tier

When several signals apply, the highest tier wins.

| Tier | Tasks |
|---|---|
| Easy | 1-2 file mechanical edits (rename, config value, boilerplate, docs), one obvious answer, a small UI style tweak. Not delegated; the main session does it |
| Standard | 2-5 file changes and reviews with a clear spec and tests or a checker |
| Hard | unknown root cause, multi-process systems (services, message buses, simulators), concurrency, crossing modules or more than 5 files, no tests, performance work, a small reversible migration, visual output (UI design, 3D modeling, CAD drawings) |
| Architecture | architecture decisions, major refactors, migrations that change schemas or data or span modules |
| Critical | production paths (deploys, payments), security, data-loss risk, final release review |
| Hardware (profile) | changes to what reaches a physical device: command values, stop and safety paths, limits, firmware, control-loop timing, calibration, device buses (CAN and the like), CAD dimensions that go to fabrication |

Some tasks are routed by kind, whatever their difficulty:

| Task | Goes to |
|---|---|
| Find: files, symbols, call sites, config values, where a log line is | Lookup (`scout`) |
| Read or summarize: files, logs, pasted docs, a known web page | Read (`reader`) |
| Investigate: search mail, chat, drive or many web pages for facts | Tool loops (`extractor`) |

Easy-to-miss boundaries:

- Inside a device repository, simulation, benchmarks, measurement of logs, recordings or simulation output, and UI styling are Hard, not Hardware.
  A UI control that sends commands or limits to a device (an e-stop handler, a velocity slider's limit) is Hardware with the profile on and at least Hard with it off.
- Even with the profile off, a change to what reaches a physical device (command values, stop and safety paths, limits, firmware,
  control timing, calibration, device buses) is at least Hard.
- Migrations and performance work are Hard or higher even with a clear spec.
- Batches with automatic checks run at the low tier first and re-run only the failures one tier up, never for Critical, Hardware or
  device-floor work; those start on their own tier.

What it does:

- **Session defaults** — `/clear` after each task, `/compact` around 300K tokens, no session past a day. Only you can run
  these, so the agent says in one line when it is time. A single lookup or an edit to 1-2 files already open stays in the main session,
  and follow-ups go to the agent that already has the files. The main session doesn't do
  bulk reading: a sweep over 3+ files, a log, or a search goes to `scout`/`reader`. Independent pieces start in one message (up to
  5 read-only and 3 writing agents, writers in separate worktrees), and a review starts on a different agent right after each
  implementation. Briefs name the files and range to read; reports are the conclusion with `path:line`, at most 200 words from lookup and
  read agents. These save
  more tokens than any model choice.
- **Pick the model for the task** — lookups go to the cheapest model, scoped changes to the middle one, unknown causes and
  production paths to the strong one. Easy 1-2 file changes are not delegated; the main session just does them.
- **Delegation checklist** — before handing work off: goal, success criteria, non-goals, allowed files and a check command to run.
  Afterwards: read the diff and run the full checks yourself, once. Reviewers run only what reproduces a finding, and a passing check
  is repeated only after another edit; Critical and Hardware work, migrations and hard-to-reproduce bugs get as many checks as they
  need. No check command, no delegation.
- **Step-by-step escalation** — a failed worker gets one fix round, then one effort level up, then the task moves up one tier, and the
  most expensive model only comes in after two failures; if that fails too, stop and report. `max` only when the user asks for it by name.
- **Visual output** — UI design, 3D modeling and CAD drawings are Hard at minimum, on the Hard-tier model, never the cheap ones. The
  worker renders the result, looks at the image and reports its path; the main session opens the image itself. CAD that goes to
  fabrication moves to the Hardware profile and is checked with a dimension table in numbers. Output people will see gets a critique
  from a fresh agent and one more pass, two rounds at most, and the report says what is still weak.
- **Benchmark refresh** — `scripts/refresh.py` re-pulls Intelligence Index, Terminal-Bench, hallucination rate, and cost and time per
  task from [Artificial Analysis](https://artificialanalysis.ai).
- **Real usage** — `scripts/usage.py` reads this machine's logs and shows which model and effort your subagents actually ran on, and
  with `--tokens`, which agents the tokens went to.

A few things I paid attention to:

- Every number is from AA. Claude Opus 5.6 xhigh costs 1.6x high per task ($3.48 vs $2.20) for +0.01 Terminal-Bench (0.687 vs 0.677),
  so implementations reach xhigh only after high failed, and only Critical / Hardware reviews, the last check, start there. Architecture
  goes to Opus high: the cheapest over the Intelligence Index floor of 60 (61.2 at $2.20; Opus medium has 58.9).
- On Codex the floors move Standard down to terra high (Terminal-Bench 0.429, $0.31), Hard to sol medium, Architecture to sol high
  (Intelligence Index 51.1, $0.65) and Critical to astra high (Terminal-Bench 0.641, $2.39). A stuck Hard task moves to sol high.
- Reading goes to Sonnet low: 3x faster than Haiku high (158 s vs 481 s) at a slightly higher hallucination rate (0.417 vs 0.389).
  Codex uses terra high, where hallucination is low (0.370).
- "Critical" means the change itself reaches production. Device control moved into the Hardware profile; most people don't need it,
  so it is off by default, and even when on, simulation, local benchmarks, measurement of logs, recordings or simulation output, and UI
  styling stay Hard. Even when off, a change to what reaches a device is at least Hard.
- Codex usage is read from `state_<n>.sqlite`, not rollout files. Codex now keeps subagent records in that DB; reading only the
  files found 1 of 329 runs. The DB has no per-call tokens, so only `--tokens` reads the rollout files.

## Layout

| Path | What |
|---|---|
| `core/` | shared rules, the Hardware profile `profiles/hardware.md`, the AA scraper `aa.py`, `sync.py` that copies them into each plugin |
| `claude/` | Claude Code plugin: skill, 13 agents, `SessionStart` + `PreToolUse` guard hooks (`hooks/`), `routing/routing.json` |
| `codex/` | Codex plugin: skill, 12 role files + `install.sh`, `routing/gpt_rows.json` |

Branches `core`, `claude` and `codex` are snapshots from the initial build; `main` is current.

## Claude Code

| Agent | Model | Effort | Use for |
|---|---|---|---|
| `scout` | haiku | low | find files, symbols, call sites, config values, log lines (read-only) |
| `classifier` | haiku | medium | classify, tag, route or extract fields from many short items |
| `reader` | sonnet | low | facts or a summary from files, logs, pasted docs, one known URL |
| `extractor` | sonnet | medium | facts via mail, chat, drive or many web pages; repeated investigation (read-only) |
| `implementer` | sonnet | medium | Standard change: 2-5 files, clear spec, tests (not changes to what reaches a device) |
| `reviewer-lite` | sonnet | medium | Standard review, no edits (not changes to what reaches a device) |
| `writer` | sonnet | high | documents, slides, spreadsheets, reports |
| `implementer-hard` | opus | medium (then high, then xhigh; Critical / Hardware start at high) | Hard change: unknown cause, concurrency, cross-module, no tests, performance, small migrations, UI / 3D / CAD, changes to what reaches a device |
| `reviewer` | opus | medium (then high, then xhigh, then `model: "fable"` high; Critical / Hardware start at xhigh) | Hard and Critical review, audit or bug hunt, no edits; Architecture reviews start at `effort: "high"` |
| `vision` | opus | medium | browser, computer use, screenshot- or image-heavy loops, checking rendered output |
| `architect` | opus | high (then xhigh) | Architecture implementation first pick: major refactors, migrations, multi-step architectural changes; read-only planning/research goes to `researcher`, reviews to `reviewer` |
| `researcher` | opus | high | read-only architecture planning, design trade-offs, deep research and quantitative analysis; no edits or code reviews |
| `critical` | fable | high | implementation escalation only: after `implementer-hard` or `architect` failed twice at xhigh; no reviews |
| main session | opus | medium | Easy 1-2 file changes, planning, final verification |

## Codex CLI

| Role | Model | Reasoning effort | Sandbox | Use for |
|---|---|---|---|---|
| `scout` | gpt-6.1-terra | low | read-only | find files, symbols, call sites, config |
| `reader` | gpt-6.1-terra | high | read-only | facts or a summary from text at hand |
| `extractor` | gpt-6.2-sol | medium | read-only | facts via mail, chat, drive or many web pages |
| `implementer` | gpt-6.1-terra | high | workspace-write | Standard change: 2-5 files, clear spec, tests (not changes to what reaches a device) |
| `reviewer-lite` | gpt-6.1-terra | high | read-only | Standard review, no edits (not changes to what reaches a device) |
| `implementer-hard` | gpt-6.2-sol | medium | workspace-write | Hard change, including UI / 3D / CAD |
| `reviewer` | gpt-6.2-sol | medium | read-only | Hard review |
| `implementer-high` | gpt-6.2-sol | high | workspace-write | Architecture change (first pick); a stuck Hard change |
| `reviewer-high` | gpt-6.2-sol | high | read-only | Architecture review (first pick); a stuck Hard review; still stuck: `reviewer-critical` |
| `astra-hard` | gpt-6.3-astra | high | workspace-write | Critical / Hardware implementation, first pick; escalation after `implementer-high` failed twice; no reviews |
| `reviewer-critical` | gpt-6.3-astra | high | read-only | Critical / Hardware review first pick, Hardware checklist; end of every review chain |
| `architect` | gpt-6.3-astra | xhigh | workspace-write | implementation escalation, only after `astra-hard` failed twice; no reviews |
| main session | gpt-6.2-sol | medium | - | Easy 1-2 file changes, planning, final verification |

## Install

Claude Code:

```
/plugin marketplace add lsy041015/model-routing
/plugin install model-routing@model-routing
```

Then start a new session and work as usual; Claude picks the agent. Agents are named `model-routing:<agent>`, e.g.
`model-routing:scout`, so you can also ask for one:

```
Where is the retry limit set?                          -> scout, or main itself for a single lookup
Add a coupon field to checkout, tests are in tests/    -> implementer, then reviewer-lite
Review deploy.sh before I run it                       -> reviewer at xhigh (production path)
Use model-routing:reviewer on the last commit          -> the agent you named
```

Requirements:

- Claude Code v2.1.295 or later.
- Python 3.9 or later as `python3` on the PATH, for the two hooks and the scripts. Without it the session reminder and the guard are
  off; the agents and the skill still work.
- Linux or macOS. It is developed on Linux and has not been tried on Windows.

A few things the plugin can't set for you:

- Built-in `general-purpose` and `Plan` inherit your main model. Make them cheaper in `~/.claude/settings.json`:
  `{ "env": { "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet" } }`
- `usage.py` and `refresh.py` come with the plugin, but in a cache folder whose path changes with every version. To run them
  yourself, or to edit `extras/Explore.md`, clone the repo: `git clone https://github.com/lsy041015/model-routing`
- To run the built-in `Explore` on Haiku, copy [`claude/extras/Explore.md`](claude/extras/Explore.md) from the clone to `~/.claude/agents/Explore.md`.
- No Fable access? Don't edit files in the plugin cache; updates overwrite them. Add this line to `~/.claude/CLAUDE.md` instead:
  `model-routing: no Fable. Skip every step that names fable: once opus xhigh has failed, stop and report.` The Fable
  step only comes after Opus xhigh has failed, so the chain ends there instead.
- The plugin's `SessionStart` hook automatically injects a routing reminder at session start; optionally add `Before any Agent call, follow the model-routing skill.` to `~/.claude/CLAUDE.md` to reinforce it.

Update, then start a new session:

```
claude plugin marketplace update model-routing
claude plugin update model-routing@model-routing
```

Uninstall, then remove the lines you added to `~/.claude/CLAUDE.md` and `settings.json` (and `~/.claude/agents/Explore.md` if you copied it):

```
claude plugin uninstall model-routing@model-routing
claude plugin marketplace remove model-routing
```

### The guard

A `PreToolUse` hook checks what this plugin's own agents (`model-routing:*`) are about to run. It never touches the main session,
built-in agents, your own agents or other plugins' agents.

| Who | What it stops |
|---|---|
| every agent of this plugin | `ssh`, `scp`, `sftp`, remote `rsync`, CAN, GPIO and I2C tools, setting up a real CAN interface, serial / SPI / I2C / GPIO / HID device files |
| `reviewer`, `reviewer-lite`, `researcher` | the usual commands that change files, git state, a pull request (`gh`), installed packages or services. Reads, tests, and work on a copy in the temp folder go through; `git push` and publishing do not, even from there |
| calls to this plugin's agents | a review sent to an agent that can edit, or an edit sent to a read-only one. `effort: "max"` asks you first (in `claude -p`, where nobody can answer, it is refused) |

To turn it off, add `{ "env": { "MODEL_ROUTING_GUARD": "off" } }` to `~/.claude/settings.json`. The agents' own instructions still
tell them not to do these things.

If you copied the agents to `~/.claude/agents`, use `"all"` instead: the guard then checks every subagent, built-in ones and your own
included, but still never the main session.

Codex CLI:

```
git clone https://github.com/lsy041015/model-routing
cd model-routing
sh codex/install.sh        # copies the role files into ~/.codex/agents
codex plugin marketplace add lsy041015/model-routing
codex plugin add model-routing@model-routing
```

The `scripts/usage.py`, `scripts/refresh.py` and `routing/gpt_rows.json` paths the skill mentions live under `codex/` in the clone.
A Codex plugin can't register subagents, so `install.sh` in the clone copies `codex/agents/*.toml` into `$CODEX_HOME/agents` and prints
the tables to add to `config.toml`; it never edits `config.toml`. Role files that differ from this version are kept unless you pass
`--force`, which replaces them and leaves your old file next to it as `<file>.bak-<time>`. `gpt-6.3-astra` needs Codex CLI 0.177.0
or later; if `/model` does not list it yet, set `model` back to `gpt-6.2-astra` in the `astra-hard`, `reviewer-critical` and
`architect` role files. Recommended main session: `gpt-6.2-sol` at medium. Rules always
on: add `Before spawning a subagent, follow the model-routing skill.` to `~/.codex/AGENTS.md`.

Upgrading from an older version:

1. `git pull` in the clone, then `codex plugin marketplace upgrade` and `codex plugin add model-routing@model-routing`.
2. `sh codex/install.sh --force`. If you had changed a role file (say, its `model`), copy your change back from the `.bak-` file.
3. Edit `config.toml` as the script says: it names the tables to add, replace or remove and prints the new ones. Your own
   `[agents.<name>]` roles stay as they are.
4. If it lists a role file that is no longer used (e.g. `implementer-xhigh.toml`), delete it; the script deletes nothing.

To uninstall: `codex plugin remove model-routing@model-routing`, `codex plugin marketplace remove model-routing`, then delete the 12
role files listed under [Codex CLI](#codex-cli) from `~/.codex/agents` and their `[agents.<name>]` tables from `config.toml`.

### Turning on the Hardware profile

If you work on code that sends values to real devices (robots, machines, firmware), add one line to your rules file
(`~/.claude/CLAUDE.md` for Claude Code, `~/.codex/AGENTS.md` for Codex):

```
model-routing: Hardware profile on.
```

With it on, changes that alter what reaches a device start on the Critical pick, and before any real-device test a different
reviewer at the Critical level (on Codex, the read-only `reviewer-critical`) checks them against a list: limits and saturation, emergency stop, timeouts and lost links, units
and frames, and that every failure ends in a stop. Profile on or off, every agent refuses to send commands to a real device, robot
or device bus, and to log into or run commands on another machine (ssh, remote shell, a device's web or API endpoint), even if the
brief asks; it stops and reports when a task needs that. In agents that can edit or run commands this rule wins over any other
permission in the agent file or the brief; they run offline tests or simulation only, and a deploy is prepared (change plus exact
command) but run by the user or the main session. A real-device test is approved and run by a person. Details: [`core/profiles/hardware.md`](core/profiles/hardware.md).

## Measuring

```
python3 -I claude/scripts/usage.py 2026-11-01 [CUTOFF]   # ~/.claude/projects
python3 -I claude/scripts/usage.py --tokens 7 [--normalize]  # which agents the last 7 days' tokens went to
python3 -I codex/scripts/usage.py 2026-11-01 [CUTOFF]    # ~/.codex/state_<n>.sqlite
python3 -I codex/scripts/usage.py --tokens 7             # same view, from rollout files
python3 -I <plugin>/scripts/refresh.py --dry-run         # re-pull AA numbers
python3 -I <plugin>/scripts/refresh.py --pick            # recompute each tier's pick from stored numbers (no network)
```

With `CUTOFF`, counts are split into before and after (say, a rule change). Claude counts output tokens; Codex counts the input +
output total Codex records. `--tokens` shows, per agent: calls, input-side tokens and their share, average context per call, calls
over 200K, output, and estimated API cost. It warns when one session holds over half the tokens, when the Standard agent
(`implementer`) never ran, or when a model has no stored price. Codex compresses older rollout files; `--tokens` reads those only with
the `zstd` command installed, and says so when it skips them.

## Rough edges

- AA numbers are API prices and public benchmarks, not your workload. For recurring work, run a few real tasks with an outcome check
  on two models and compare score against spend.
- `writer`, `vision` and UI / 3D / CAD output have no matching AA benchmark, so they aren't backed by numbers; the render-and-look
  check covers that gap.
- `--tokens` cost is a list-price estimate, for comparing agents only. Claude cache reads use the per-model rates from
  `references/costs.md`, but cache writes are a flat 1.25x and Haiku's over-100K rate is ignored; Codex cached input is a flat
  0.1x of list price. It is not what a subscription plan bills.
- `extractor` blocks connector write tools by their CLI names (`mcp__claude_ai_Gmail__send_message`, ...). Apps that name connectors
  by id are covered only by its instructions.
- The guard knows the usual commands, not everything that can change a project. Scripts, `python3 -c`, formatters (`black .`,
  `prettier --write`), `mkdir`, `tar x`, `curl -O`, `docker` and `pkill` get through, and so does a call to a device's web or API endpoint; only
  the agents' instructions cover those. It catches mistakes; it is not a sandbox.
- AA has no API, only page data. If the page format changes, `refresh.py` stops with "no records found"; offline it says it could not
  read any page. It also stops, says why and
  leaves the file as it is when a stored value would become empty, the scoring version changed or a tier would get another pick. Pass `--force` to accept that
  after checking, and set the floors in `tiers` again if the scoring version changed.

MIT licensed.
