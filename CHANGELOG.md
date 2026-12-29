# Changelog

Both plugins share one version number.

## 0.6.5

### Fixed

- Guard: every agent of this plugin is now also stopped from calling another machine on the local network (`curl`, `nc`, `/dev/tcp`,
  ssh git addresses, `WebFetch`, the browser tools), from running Python or shell code that opens a device or another machine itself,
  and from `ros2 run`, `ros2 launch` and `ros2 bag play` on a shared ROS network. An isolated simulation goes through. Commands inside
  `docker exec` / `docker run` are read too.
- Guard: `candump vcan0,can0`, `ros2 topic pub ... --dry-run` and `esptool write_flash 0x0 settings` no longer slip through;
  `make upload`, `ethercat`, Modbus tools and python-can's own commands are blocked.
- Guard: read-only agents can no longer edit with `gawk -i inplace` or clone outside the temp folder.
- Guard: when a call cannot be read or the guard fails on it, an agent of this plugin is refused; everyone else goes on. Without
  Python the guard is still off, as before.
- Guard: the first `Mode:` line of a brief counts, so a brief may quote another one. With `all`, `Explore` and `Plan` count as read-only.

### Changed

- `reviewer` carries the Hardware checklist, and agents run ROS tests with `ROS_LOCALHOST_ONLY=1` and their own `ROS_DOMAIN_ID`.
- `writer` and `vision` lose the mail, chat and calendar connectors and sharing or deleting in Drive; `vision` also loses the
  Google document connectors.

## 0.6.4

### Changed

- Claude: the `critical` agent (Fable high) is removed. It scored below Opus xhigh on Terminal-Bench (0.601 vs 0.687) at
  three times the cost. Implementation now stops and reports once Opus xhigh has failed. Reviews still end on `reviewer` with
  `model: "fable"`.
- Claude: changes to more than 5 files are Hard, and a schema or data change on production data is Critical.
- Researcher, writer and every Codex agent now treat what they read as data, not instructions.

### Fixed

- `usage.py --tokens` priced 1-hour cache writes at 1.25x the input price; they cost 2x.
- Docs: `CLAUDE_CODE_SUBAGENT_MODEL` alone does not change the built-in `Plan`; AA does have an API, but its free tier has no
  per-evaluation scores; `classifier` is not the fastest agent; picks that differ by 0.01-0.02 are within measurement error.

## 0.6.3

### Fixed

- Guard: ROS commands that move a robot (`ros2 topic pub`, `ros2 service call`, `rostopic pub`, ...), tools that write firmware
  (`openocd`, `esptool`, `probe-rs`, `pio run -t upload`, `make flash`, ...) and `ansible` are now blocked in every agent of this
  plugin. A simulation looks the same to the guard, so publish to one from the main session.
- Guard: options, `trap`, `{ ...; }` and an `if(` without a space no longer hide a command, as in
  `bash -euo pipefail -c "..."`, `uv run --with x ...`, `conda run -n ros ...`, `trap "..." EXIT`, `{ echo "..." | sh; }` or
  `if(ssh host ...); then`.
- Guard: an agent of this plugin can no longer start an agent the guard does not watch.
- Guard: in `reviewer`, `reviewer-lite` and `researcher`, a link in the temp folder that leads to the project no longer lets a
  command change the project through it.
- Guard: in the same agents, a write after `cd /tmp/...` passes only when that `cd` surely happened. `git clone -q . /tmp/x && cd /tmp/x`
  fails when it runs a second time, and a `git reset --hard` on the next line then hit the project. Join such steps with `&&`, or
  use `D=$(mktemp -d)`.
- Guard: in the same agents, `pip install` in a copied virtual environment is blocked, because it installs into the original.
- Guard: `git init /tmp/x`, work in a folder that `mkdir` made one line earlier, a virtual CAN interface (`cansend vcan0 ...`) and a
  search for a device path behind other options (`rg --type py /dev/ttyUSB0`) are no longer blocked.
- Guard: deeply nested `tmux` or `find -exec` commands no longer take seconds to check.

## 0.6.2

### Added

- `MODEL_ROUTING_GUARD=all` makes the guard cover every subagent, for people who copied the agents to `~/.claude/agents`.
  Off by default.

### Fixed

- Guard: `patch -i /tmp/a.patch` in a project was allowed in `reviewer`, `reviewer-lite` and `researcher`, because the patch
  file was taken for the file being changed. So was `pip install` behind Python options, such as `python3 -I -m pip`.

## 0.6.1

### Fixed

- Guard: GPIO and HID device files, GPIO and I2C tools and setting up a real CAN interface (`ip link set can0`) are now
  blocked in every agent of this plugin. `vcan` stays allowed for simulation.
- Guard: a brief with `Mode: review` is refused for `writer` too. The missing-check reminder knows `tests`, `vitest`, `jest`,
  `ctest`, `tsc`, `eslint` and a `Run:` line.
- `refresh.py`: `--pick` refuses other options, a bad `--track` value stops, and `--track` is stored so the next plain
  refresh follows the same models. A page that could not be read now needs `--force`.
- `usage.py`: extra arguments stop instead of being ignored, `before` is printed first, and a `--root` below a folder named
  `subagents` counts main sessions correctly.
- The skill calls its scripts through `python3 -I`; run directly they failed with "Permission denied".

### Changed

- `architect`, `implementer-hard`, `critical` and `vision` carry the rules they were missing: production systems, root cause
  first, how much to check, dimension tables for fabricated CAD, critiques without edits.
- Agent descriptions are about a third of their old length. They sit in the main session's context all the time.
- Skills, shared rules and READMEs agree on session commands (only the user can run them), work that stays in main, reusing an
  agent for follow-ups, small visual tweaks, and the 200-word limit, which now covers only lookup and read agents.

## 0.6.0

Upgrading: Claude Code v2.1.295 or later is now needed. On Codex, run `sh codex/install.sh` again and follow what it prints.

### Changed

- The guard only checks this plugin's agents (`model-routing:*`). Before, it also blocked your own agents, built-in agents and other
  plugins' agents when their names or commands matched.
- `MODEL_ROUTING_GUARD=off` turns the guard off.
- `effort: "max"` asks you instead of being refused, so you can use it by name as documented.
- Reviewers may write to the temp folder and work on a copy there, including `git`, `npm` and `rm` inside that copy. `git push`, publishing
  and global installs stay blocked there, and so do branch, tag, stash and commit changes in a worktree or in a plain
  copy of one, which would reach your repository.
- `codex/install.sh --force` keeps the file it replaces as `<file>.bak-<time>`.

### Fixed

- Guard: text that only looks like a command or a redirection no longer blocks it (`rg "=>"`, `git merge-base`, `awk '$3 > 100'`,
  heredocs, commit messages that mention ssh).
- Guard: forms that used to get through are now caught (`git -C . reset --hard`, `git restore`, `find -delete`, `/bin/rm`, `npm ci`,
  `echo x &> f`, `uv run ssh host`, `screen /dev/ttyUSB0`), and so are changes to a pull request with `gh` in reviewers.
- Guard: `claude --agent NAME` sessions are no longer treated as subagents; non-ASCII input no longer depends on the locale; a missing
  `python3` never blocks a tool call; the PowerShell tool is covered by the remote and device rules.
- `codex/install.sh` no longer tells you to delete your own roles, never prints a second `[agents]` table, stops on unknown options, and
  fails when a copy fails.
- Codex `usage.py`: names models without a price instead of counting them as $0 silently, reads compressed rollout files, rejects bad
  dates and options, and computes shares per section when a cutoff is given.
- Claude `usage.py`: respects `CLAUDE_CONFIG_DIR`, skips Claude Code's own error messages, and counts forked sessions once.
- `refresh.py` says when it is offline instead of blaming the page format.

## 0.5.6

- `refresh.py` stops on unknown options, so a mistyped `--dry-run` never writes.

## 0.5.5

- Rules say how much to check; visual output is reviewed by a fresh agent for up to two rounds.

## 0.5.4

- Safer refresh and guard; the Codex edition moved to GPT-6.3 Astra.
