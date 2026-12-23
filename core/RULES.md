# Model routing rules (provider-neutral)

Each plugin (`claude/`, `codex/`) maps these rules to its own models. Only the
model names differ; the session defaults, difficulty scale, delegation checklist
and escalation order are the same everywhere.

## Session and delegation defaults

These save more than any model choice.

- A new session (`/clear`) after each finished task, `/compact` at about 300K tokens, no session past a day. These are user commands: the agent says in one line when it is time.
- Main keeps what costs less than a handoff: a single targeted lookup (1-2 searches or reads), edits to 1-2 files it already has open, and dependent steps on the same files.
- Follow-ups on the same files or scope go to the agent that already has them (Claude: `SendMessage`; Codex: the same worker), not to a new one.
- The main session does not do bulk reading: a lookup across 3 or more files, a log or large file, or any search sweep goes to the lookup or read agent. Main keeps the decisions.
- Independent pieces start in one message so they run at once: at most 5 read-only agents and 3 writing agents at a time; writers that share a repository each get their own worktree.
- After an implementation, start the review on a different agent right away; main reads the diff and runs the checks.
- Brief: name the files and the range to read, one job per agent. Ask for the conclusion with `path:line`. From lookup and read agents ask at most 200 words; reviews, plans and implementation reports are as long as their findings need.

## Tier picks

Each coding tier uses the cheapest variant at or above a quality floor (cost per
task on Artificial Analysis; ties go to the faster one; `max` is never picked).
`scripts/refresh.py --pick` recomputes the picks from the stored rows.

Floors are per vendor and stored next to the rows (`tiers`). Both plugins use
Intelligence Index v5.1 and Terminal-Bench 4.1. After a scoring change, set each
floor again so that no tier drops to a variant that scores lower than its last pick.

| Tier | Floor (Claude; Codex) | Claude | Codex |
|---|---|---|---|
| Lookup | cheapest; output easy to check | haiku / low | terra / low |
| Read | text already at hand; output easy to check | sonnet / low | terra / high |
| Tool loops | mail, chat, drive, many web pages | sonnet / medium | sol / medium |
| Standard | Terminal-Bench >= 0.50; 0.40 | sonnet / medium | terra / high |
| Hard | Terminal-Bench >= 0.65; 0.50 | opus / medium (then high, then xhigh) | sol / medium (then sol / high) |
| Architecture | Intelligence Index >= 60; 50 | opus / high | sol / high |
| Critical | Terminal-Bench >= 0.67; 0.62 | opus / high (reviews: xhigh) | astra / high |
| Escalation | implementation only, after the last pick of a chain failed twice (see Escalate below) | fable / high | astra / xhigh |

Claude also ships specialist agents outside the shared coding tiers: `classifier` (haiku / medium, high-volume labeling), `writer` (sonnet / high, documents/decks/sheets), `vision` (opus / medium, browser/image-heavy loops and visual checks), and `researcher` (opus / high, mechanically read-only architecture planning and deep research).

## Difficulty (hardest signal wins)

- **Easy**: 1-2 files, mechanical (rename, config, boilerplate, docs), or one obvious answer. Stays in the main session.
- **Standard**: 2-5 files, clear spec, tests or a checker exist. A clear spec alone is not Standard: migrations and performance work go Hard or higher.
- **Hard**: any of unknown root cause, distributed or multi-process systems, concurrency, crosses modules or more than 5 files, no tests, visual output (see below), performance optimization, a reversible migration of 5 files or fewer.
- **Architecture**: architecture decisions, major refactors, migrations that change schemas or data or span several modules.
- **Critical**: production paths (deploys, payments), security, data-loss risk, final release review. Overrides every other signal. Critical means the change itself alters what reaches production (deployed code or config, payment or auth paths); working inside such a repository is not enough.
- **Device floor** (always on, profile or not): any change to what reaches a physical device (command values, stop/safety paths, limits, firmware, control timing, calibration, device buses) is at least Hard even when the Hardware profile is off; with the profile on it is Hardware. A UI control that sends commands or limits to a device (an e-stop handler, a velocity slider's limit) counts; only UI styling stays Hard.
- **Hardware** (opt-in, off by default): the change alters what reaches a physical device. Same column as Critical. See [`profiles/hardware.md`](profiles/hardware.md).

## Task type x difficulty

| Type | Easy | Standard | Hard | Architecture | Critical |
|---|---|---|---|---|---|
| Read-only lookup: files, symbols, call sites, config, logs | Lookup | Lookup (thin result: rerun one tier up) | needs a judgment: review row | - | - |
| Facts from text at hand (files, logs, pasted docs, a known URL) | Read | Read | Read gathers, main synthesizes | - | - |
| Facts via mail, chat, drive or many web pages | Tool loops | Tool loops | Tool loops gathers, main synthesizes | - | - |
| Code change: feature, fix, refactor, tests | main | Standard | Hard | Architecture | Critical |
| Review, bug hunt or audit, no edits | main | Standard | Hard | Architecture | Critical |
| Visual output: UI design, 3D modeling, CAD drawings | main (style tweak, 1-2 files) | Hard | Hard | Architecture | fabrication CAD: Hardware profile |

Small models only get work where a mistake is cheap to spot. Code edits, judgment
calls, visual output and account-tool loops never go to the Lookup or Read agents;
a Standard agent may run on the same model as Read when the floor picks it.
Visual output stays on the Hard-tier model.

## Visual output

Benchmarks do not measure UI, 3D or CAD quality, so the check carries the weight.

- Hard at minimum, on the Hard-tier model; never the Lookup, Read or Standard models.
- The worker renders the result (screenshot, render, exported drawing), looks at the image, fixes what looks worst, and reports the file path. Main opens the image itself.
- For output people will see, the first finished version is a draft: a fresh agent that did not make it critiques it like a picky expert, then the worker takes one more pass. Two rounds at most.
- The report ends with what is still weak and what could not be checked.
- Give the worker the original drawing, photo or screenshot, not a description of it, and ask what does not match between sources.
- When a drawing changes, whatever is not marked stays as it was; the result goes to a new folder so old and new can be compared.
- CAD that goes to fabrication (machined or printed dimensions, mounting interfaces) belongs to the Hardware profile and is verified with a dimension table in numbers, not by eye.

## Delegating a code change

- **Before**: settle goal, success criteria, non-goals, allowed files, and runnable check commands; put all of them in the brief. No runnable check, no delegation.
- **After**: read `git status` and the whole diff yourself; a file outside the allowed list is a finding. Run the full checks yourself, once, and judge against the criteria, not the worker's report.
- **How much to check**: the worker runs the checks for its change and repeats a passing one only after a further edit; a reviewer runs only what reproduces a finding. No benchmarks or old/new comparisons unless the task is about them. Critical and Hardware work, migrations and hard-to-reproduce bugs: as much as needed.
- **Escalate one step at a time**: one fix round to the same worker first (make
  sure it can run the check), then the next step of the task's chain. "Failed
  twice" means two fix rounds that still miss the criteria. At the end of every
  chain: stop and report to the user.
  - Reviews never escalate to a write-capable agent: every review step stays on
    a read-only reviewer.
  - Claude implementation, Hard: opus medium -> opus high -> opus xhigh -> after opus xhigh failed twice: fable high (`critical`) -> stop.
  - Claude implementation, Architecture (`architect`) and Critical / Hardware (`implementer-hard`): opus high -> opus xhigh -> after opus xhigh failed twice: fable high (`critical`) -> stop.
  - Claude reviews: sonnet medium (`reviewer-lite`) -> `reviewer` opus medium -> high -> xhigh -> `reviewer` with model fable, effort high -> stop. Architecture reviews start at `reviewer` high, Critical / Hardware reviews at `reviewer` xhigh.
  - Codex implementation: terra high -> sol medium -> sol high (also the Architecture pick) -> astra high (`astra-hard`) -> after astra high failed twice: astra xhigh (`architect`) -> stop.
  - Codex implementation, Critical / Hardware: astra high -> after two failures: astra xhigh -> stop.
  - Codex reviews: terra high (`reviewer-lite`) -> sol medium (`reviewer`) -> sol high (`reviewer-high`, also the Architecture review pick) -> astra high (`reviewer-critical`, read-only, also the first pick for Critical and Hardware reviews) -> stop.
  - Standard work on Claude (sonnet medium) moves to the Hard chain.
- **Batch with automatic checks**: run everything at the low tier, re-run only the failures one tier up. Never for Critical, Hardware or device-floor work; those start on their own tier.

## Agent safety rule

Every agent file in both plugins carries one rule. Agents never send commands
to a real device, robot or device bus, and never log into or run commands on
another machine (ssh, remote shell, a device's web or API endpoint), even if
the brief asks for it; a task that needs that stops and reports. In agents that
can edit or run commands, this rule wins over any other permission in the agent
file or the brief; they run offline tests or simulation only, and deploys are
run by the user or the main session (the agent prepares the change and the
exact command).

## Limits

- Never use `max` (or any effort above the table) unless the user names it: on AA it costs far more with sharp diminishing returns (Opus 5.6 max costs 3.3x Opus xhigh for +0.045 Terminal-Bench; Sonnet 5.6 max costs 2.8x Sonnet xhigh for +0.01).
- At most 5 read-only and 3 writing agents at once (see Session and delegation defaults). A lead with many cheap workers pays off only when the work exceeds one context window; for one chain of dependent steps, use one agent.
- Benchmarks (Artificial Analysis) are a proxy. Measure on your own tasks before trusting a tier for a recurring workload (each plugin ships a `usage.py`).
