#!/usr/bin/env python3
"""Hooks for the Claude Code model-routing plugin.

1. SessionStart (--session-start): injects a compact routing reminder so users do not
   need a manual ~/.claude/CLAUDE.md line to activate the skill.
2. PreToolUse(Agent):
   - Blocks effort="max" (never picked automatically per RULES.md).
   - Blocks Mode: review on write-capable agents (architect, critical, implementer*).
   - Blocks Mode: implement on read-only agents (scout, classifier, reader, reviewer*, researcher, extractor, Explore).
   - Nudges via additionalContext when a write-agent brief omits a runnable check.
3. PreToolUse(SHELL_TOOLS) in subagents (agent_type or agent_id present; main session untouched):
   - Blocks remote shell/transfer (ssh/scp/sftp/rsync remote) and hardware bus/device nodes.
   - In read-only Bash-capable agents (reviewer, reviewer-lite, researcher), also blocks
     file-mutating, git-mutating, package-install, and service-control shell commands.
"""
import json, re, sys

SESSION_REMINDER = (
    'model-routing plugin active: before any Agent call, follow the model-routing skill. '
    'Stay in main (do not delegate) for 1-2 file easy tasks or single lookups; reuse a warm '
    'subagent via SendMessage for same-scope follow-ups; never pass effort="max"; keep '
    'reviews on reviewer/reviewer-lite and read-only planning/research on researcher.'
)

WRITE_AGENTS = {'implementer', 'implementer-hard', 'architect', 'critical'}
READONLY_AGENTS = {'scout', 'classifier', 'reader', 'extractor', 'reviewer-lite', 'reviewer', 'researcher', 'Explore'}
READONLY_BASH_AGENTS = {'reviewer', 'reviewer-lite', 'researcher'}
# Every tool that takes a shell `command`; keep the PreToolUse matcher in hooks.json in step.
SHELL_TOOLS = {'Bash', 'Monitor', 'mcp__terminal__run_in_terminal'}

REMOTE_OR_DEVICE_PATTERNS = (
    (re.compile(r'(?:^|[;&|]\s*|\$\(|\s)(?:ssh|scp|sftp)\s+'), 'remote shell/transfer (ssh/scp/sftp)'),
    (re.compile(r'(?:^|[;&|]\s*|\s)rsync\s+[^\n]*\S+:\S'), 'remote rsync'),
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:cansend|candump|cangen|canplayer|slcand)\b'), 'CAN bus utility'),
    (re.compile(r'/dev/(?:ttyUSB|ttyACM|ttyAMA|ttyS\d|spidev|i2c-|can\d)'), 'hardware device node'),
)

READONLY_MUTATION_PATTERNS = (
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:sed|perl)\s+[^\n]*-[a-zA-Z]*i'), 'in-place file edit (sed/perl -i)'),
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:rm|mv|cp|chmod|chown|truncate|patch|tee)\s+'), 'file-mutating command'),
    (re.compile(r'(?:^|[;&|]\s*|\s)git\s+(?:commit|push|checkout|switch|reset|revert|apply|am|merge|rebase|stash|clean|add|rm|mv)\b'), 'git-mutating command'),
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:pip|pip3|npm|pnpm|yarn|apt|apt-get|brew|cargo)\s+(?:install|uninstall|add|remove|upgrade)\b'), 'package install/remove'),
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:systemctl|service)\s+(?:start|stop|restart|reload|enable|disable)\b'), 'service control'),
    # Output redirection > or >> to a non-/dev/null, non-/tmp, non-fd target (ignore 2>&1, >&2, >/dev/null, >/tmp/...)
    (re.compile(r'(?<![0-9&])>>?(?!\s*(?:/dev/null\b|/tmp/|&\d))'), 'shell output redirection'),
)

MODE_REVIEW_RE = re.compile(r'(?im)^\s*mode\s*:\s*review\b')
MODE_IMPLEMENT_RE = re.compile(r'(?im)^\s*mode\s*:\s*implement\b')
CHECK_HINT_RE = re.compile(r'(?i)\b(checks?|test|pytest|unittest|verify|build|lint|mypy|ruff|cargo\s+test|npm\s+test|go\s+test)\b')


def _norm_agent(name):
    if not isinstance(name, str):
        return ''
    return name.strip().split(':')[-1]


def evaluate(payload):
    """Return (decision, text) where decision is 'deny', 'context', or None."""
    if not isinstance(payload, dict):
        return None, None
    tool = payload.get('tool_name')
    inp = payload.get('tool_input') or {}
    if not isinstance(inp, dict):
        return None, None

    if tool == 'Agent':
        effort = inp.get('effort')
        if isinstance(effort, str) and effort.strip().lower() == 'max':
            return 'deny', (
                'model-routing: effort "max" is blocked by default (never picked automatically '
                'per RULES.md). Escalate through xhigh / fable high instead.'
            )
        agent = _norm_agent(inp.get('subagent_type') or '')
        prompt = inp.get('prompt') or ''
        if isinstance(prompt, str):
            if agent in WRITE_AGENTS and MODE_REVIEW_RE.search(prompt):
                return 'deny', (
                    f'model-routing: reviews never go to write-capable agent "{agent}". '
                    'Use read-only reviewer (or reviewer-lite for Standard; reviewer with model="fable" for Architecture).'
                )
            if agent in READONLY_AGENTS and MODE_IMPLEMENT_RE.search(prompt):
                return 'deny', (
                    f'model-routing: code implementation never goes to read-only agent "{agent}". '
                    'Route to implementer, implementer-hard, architect, or critical.'
                )
            if agent in WRITE_AGENTS and prompt.strip() and not CHECK_HINT_RE.search(prompt):
                return 'context', (
                    'model-routing reminder: brief appears to lack a runnable check command. '
                    'Ensure the worker has a check to run, and verify git diff + checks yourself after it returns.'
                )
        return None, None

    if tool in SHELL_TOOLS:
        is_subagent = bool(payload.get('agent_type') or payload.get('agent_id'))
        if not is_subagent:
            return None, None
        cmd = inp.get('command') or ''
        if not isinstance(cmd, str):
            return None, None
        for pat, label in REMOTE_OR_DEVICE_PATTERNS:
            if pat.search(cmd):
                return 'deny', (
                    f'model-routing safety guard: subagents may not run {label}. '
                    'Stop and report the command for the user or main session.'
                )
        agent = _norm_agent(payload.get('agent_type') or '')
        if agent in READONLY_BASH_AGENTS:
            for pat, label in READONLY_MUTATION_PATTERNS:
                if pat.search(cmd):
                    return 'deny', (
                        f'model-routing read-only guard: "{agent}" may not run {label}. '
                        'Reproduce or inspect using read-only commands and local tests only.'
                    )
    return None, None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--session-start' in argv:
        out = {
            'hookSpecificOutput': {
                'hookEventName': 'SessionStart',
                'additionalContext': SESSION_REMINDER,
            }
        }
        sys.stdout.write(json.dumps(out) + '\n')
        return

    raw = sys.stdin.read()
    if not raw.strip():
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    decision, text = evaluate(payload)
    if decision == 'deny':
        out = {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'permissionDecision': 'deny',
                'permissionDecisionReason': text,
            }
        }
        sys.stdout.write(json.dumps(out) + '\n')
    elif decision == 'context':
        out = {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'additionalContext': text,
            }
        }
        sys.stdout.write(json.dumps(out) + '\n')


if __name__ == '__main__':
    main()
