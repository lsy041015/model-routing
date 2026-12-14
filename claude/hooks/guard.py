#!/usr/bin/env python3
"""PreToolUse guard for the Claude Code model-routing plugin.

1. Blocks Agent calls that request effort="max" (never picked automatically per RULES.md).
2. In subagents (agent_type or agent_id present), blocks Bash commands that touch
   remote machines (ssh/scp/sftp/rsync remote) or local hardware buses (/dev/ttyUSB*,
   /dev/ttyACM*, /dev/spidev*, /dev/i2c-*, cansend/candump/cangen).
Main-session Bash calls are never blocked so the user/main can still run deploys.
"""
import json, re, sys

REMOTE_OR_DEVICE_PATTERNS = (
    (re.compile(r'(?:^|[;&|]\s*|\$\(|\s)(?:ssh|scp|sftp)\s+'), 'remote shell/transfer (ssh/scp/sftp)'),
    (re.compile(r'(?:^|[;&|]\s*|\s)rsync\s+[^\n]*\S+:\S'), 'remote rsync'),
    (re.compile(r'(?:^|[;&|]\s*|\s)(?:cansend|candump|cangen|canplayer|slcand)\b'), 'CAN bus utility'),
    (re.compile(r'/dev/(?:ttyUSB|ttyACM|ttyAMA|ttyS\d|spidev|i2c-|can\d)'), 'hardware device node'),
)


def evaluate(payload):
    """Return a deny reason string, or None to allow."""
    if not isinstance(payload, dict):
        return None
    tool = payload.get('tool_name')
    inp = payload.get('tool_input') or {}
    if not isinstance(inp, dict):
        return None

    if tool == 'Agent':
        effort = inp.get('effort')
        if isinstance(effort, str) and effort.strip().lower() == 'max':
            return ('model-routing: effort "max" is blocked by default (never picked automatically '
                    'per RULES.md). Escalate through xhigh / fable high instead.')
        return None

    if tool == 'Bash':
        is_subagent = bool(payload.get('agent_type') or payload.get('agent_id'))
        if not is_subagent:
            return None
        cmd = inp.get('command') or ''
        if not isinstance(cmd, str):
            return None
        for pat, label in REMOTE_OR_DEVICE_PATTERNS:
            if pat.search(cmd):
                return (f'model-routing safety guard: subagents may not run {label}. '
                        'Stop and report the command for the user or main session.')
    return None


def main():
    raw = sys.stdin.read()
    if not raw.strip():
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    reason = evaluate(payload)
    if reason:
        out = {
            'hookSpecificOutput': {
                'hookEventName': 'PreToolUse',
                'permissionDecision': 'deny',
                'permissionDecisionReason': reason,
            }
        }
        sys.stdout.write(json.dumps(out) + '\n')


if __name__ == '__main__':
    main()
