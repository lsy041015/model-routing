# Hardware profile (opt-in)

Off by default. Turn it on with one line in your rules file (`~/.claude/CLAUDE.md`
for Claude Code, `~/.codex/AGENTS.md` for Codex):

```
model-routing: Hardware profile on.
```

When it is off, work on device code is rated by the normal difficulty signals,
with one floor: a change to what reaches a physical device is at least Hard.

## What counts as Hardware

The change itself alters what reaches a physical device:

- command values, setpoints and their limits;
- stop and safety paths (emergency stop, watchdogs, interlocks);
- firmware;
- control-loop timing;
- calibration;
- device buses (serial, CAN, fieldbus and the like) and their messages;
- CAD dimensions that go to fabrication (machined or printed parts, mounting interfaces);
- a UI control that sends commands or limits to a device (an e-stop handler, a
  velocity slider's limit). With the profile off it is at least Hard; only its
  styling is plain Hard work.

Working inside a device repository is not enough. Simulation, local benchmarks,
profiling, measurement of logs, recordings or simulation output, and UI styling
there stay Hard. Reading a live device bus is not measurement: agents do not
connect to real devices at all (rule 3).

Hardware sits in the same column as Critical and overrides every signal below it.

## Rules

1. **Start on the vendor's Critical pick** (Claude: `implementer-hard`
   with `effort: "high"`; Codex: `astra-hard`, reviews on `reviewer-critical`).
   Escalation follows the Critical path; reviews stay on read-only reviewers.
2. **Independent review before any real-device test.** A different reviewer, at the
   Critical level (Claude: a separate `reviewer` with `effort: "xhigh"`; Codex:
   `reviewer-critical`, read-only), reviews the change against this checklist:
   - limits and saturation: every command is clamped to a safe range;
   - emergency stop: still reachable and still wins on every path;
   - timeouts and lost links: a stale or missing message leads to a safe state;
   - units and frames: every value has the unit and frame the receiver expects;
   - every failure ends in a stop, never in the last command held.
3. **Agents never send commands to a real device, robot or device bus, and never
   log into or run commands on another machine** (ssh, remote shell, a device's web
   or API endpoint), even if the brief asks for it; a task that needs that stops and
   reports. In agents that can edit or run commands this rule wins over any other
   permission in the agent file or the brief; they run offline tests or simulation
   only, and deploys are run by the user or the main session. Every agent file in
   both plugins carries this rule.
4. **ROS tests and simulations stay off the robot's network**, also in the main session:
   `ROS_LOCALHOST_ONLY=1` and a `ROS_DOMAIN_ID` other than 0 in front of every command.
5. **A real-device test is approved and run by a person.**
6. **Fabrication CAD** is verified with a dimension table in numbers (designed vs.
   measured on the model), not by looking at a render.
