# Hardware profile (opt-in)

Off by default. Turn it on with one line in your rules file (`~/.claude/CLAUDE.md`
for Claude Code, `~/.codex/AGENTS.md` for Codex):

```
model-routing: Hardware profile on.
```

When it is off, work on device code is rated by the normal difficulty signals.

## What counts as Hardware

The change itself alters what reaches a physical device:

- command values, setpoints and their limits;
- stop and safety paths (emergency stop, watchdogs, interlocks);
- firmware;
- control-loop timing;
- calibration;
- device buses (serial, CAN, fieldbus and the like) and their messages;
- CAD dimensions that go to fabrication (machined or printed parts, mounting interfaces).

Working inside a device repository is not enough. Simulation, local benchmarks,
profiling, read-only measurement and UI styling there stay Hard.

Hardware sits in the same column as Critical and overrides every signal below it.

## Rules

1. **Start on the vendor's Critical pick** (Claude: `implementer-hard` / `reviewer`
   with `effort: "xhigh"`; Codex: `astra-hard`). Escalation follows the Critical path.
2. **Independent review before any real-device test.** A different reviewer, at the
   Critical level, reviews the change against this checklist:
   - limits and saturation: every command is clamped to a safe range;
   - emergency stop: still reachable and still wins on every path;
   - timeouts and lost links: a stale or missing message leads to a safe state;
   - units and frames: every value has the unit and frame the receiver expects;
   - every failure ends in a stop, never in the last command held.
3. **Agents never send commands to a real device, bus or remote host.** They run
   offline tests or simulation only.
4. **A real-device test is approved and run by a person.**
5. **Fabrication CAD** is verified with a dimension table in numbers (designed vs.
   measured on the model), not by looking at a render.
