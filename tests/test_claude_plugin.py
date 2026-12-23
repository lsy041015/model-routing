#!/usr/bin/env python3
"""Consistency and unit tests for the Claude Code model-routing plugin."""
import contextlib, datetime, io, json, os, re, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLAUDE_DIR = os.path.join(ROOT, 'claude')
sys.path.insert(0, os.path.join(CLAUDE_DIR, 'scripts'))
sys.path.insert(0, os.path.join(CLAUDE_DIR, 'hooks'))

import aa
import guard
import refresh
import usage

SAFETY_BASE = 'Never send commands to a real device, robot or device bus'
SAFETY_OVERRIDE = 'This rule wins over any other permission in this file or the brief.'


def _parse_frontmatter(path):
    with open(path) as f:
        text = f.read()
    m = re.match(r'^---\n(.*?)\n---\n(.*)$', text, re.S)
    assert m, f'missing YAML frontmatter in {path}'
    meta = {}
    for line in m.group(1).splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


class TestPluginConsistency(unittest.TestCase):
    def test_core_sync_check(self):
        proc = subprocess.run(
            [sys.executable, '-I', os.path.join(ROOT, 'core', 'sync.py'), '--check'],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_manifests_valid_json(self):
        for rel in ('.claude-plugin/marketplace.json', 'claude/.claude-plugin/plugin.json',
                    'claude/hooks/hooks.json', 'claude/routing/routing.json'):
            with open(os.path.join(ROOT, rel)) as f:
                data = json.load(f)
            self.assertIsInstance(data, dict)

    def test_all_agents_have_valid_frontmatter_and_safety_rule(self):
        agent_files = sorted(
            os.path.join(CLAUDE_DIR, 'agents', fn)
            for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents'))
            if fn.endswith('.md')
        )
        agent_files.append(os.path.join(CLAUDE_DIR, 'extras', 'Explore.md'))
        self.assertEqual(len(agent_files), 14)

        for path in agent_files:
            meta, body = _parse_frontmatter(path)
            name = os.path.basename(path)[:-3]
            self.assertEqual(meta.get('name'), name, path)
            self.assertIn(meta.get('model'), {'haiku', 'sonnet', 'opus', 'fable'}, path)
            self.assertIn(meta.get('effort'), {'low', 'medium', 'high'}, path)
            self.assertIn(SAFETY_BASE, body, f'missing safety rule in {path}')

            # Any agent that can run Bash or edit files must carry the override sentence.
            tools = meta.get('tools', '')
            disallowed = {t.strip() for t in meta.get('disallowedTools', '').split(',') if t.strip()}
            strict_readonly = bool(tools) and 'Bash' not in tools and 'Edit' not in tools and 'Write' not in tools
            bash_and_edit_blocked = {'Bash', 'Edit', 'Write'}.issubset(disallowed)
            if not (strict_readonly or bash_and_edit_blocked):
                self.assertIn(SAFETY_OVERRIDE, body, f'command/write-capable agent missing override clause: {path}')

    def test_skill_agents_exist_on_disk(self):
        with open(os.path.join(CLAUDE_DIR, 'skills', 'model-routing', 'SKILL.md')) as f:
            skill = f.read()
        expected = {
            'scout', 'classifier', 'reader', 'extractor', 'implementer', 'implementer-hard',
            'reviewer-lite', 'reviewer', 'researcher', 'writer', 'vision', 'architect', 'critical',
        }
        actual = {fn[:-3] for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents')) if fn.endswith('.md')}
        self.assertEqual(actual, expected)
        for name in expected:
            self.assertIn(f'`{name}`', skill, f'agent {name} missing from SKILL.md')

    def test_routing_json_picks_match_aa_pick(self):
        db_path = os.path.join(CLAUDE_DIR, 'routing', 'routing.json')
        with open(db_path) as f:
            db = json.load(f)
        picks = aa.pick(db['models'], aa.tiers_from_db(db))
        for tier, chosen in picks.items():
            self.assertEqual(db['tiers'][tier]['pick'], chosen, f'tier {tier} pick mismatch')

    def test_refresh_resolve_track_from_db_and_cli(self):
        db_path = os.path.join(CLAUDE_DIR, 'routing', 'routing.json')
        self.assertEqual(
            refresh.resolve_track(['refresh.py'], db_path),
            ('claude-sonnet-5-6', 'claude-opus-5-6', 'claude-haiku-5-5', 'claude-fable-5-2',
             'claude-sonnet-5-5', 'claude-opus-5-5'),
        )
        self.assertEqual(
            refresh.resolve_track(['refresh.py', '--track', 'claude-a,claude-b'], db_path),
            ('claude-a', 'claude-b'),
        )


    def test_refresh_warns_when_a_metric_is_empty_for_every_variant(self):
        rec = {'release': {'slug': 'claude-a'}, 'effort': {'slug': 'low'}, 'intelligenceIndex': 50}
        buf, fetch = io.StringIO(), aa.fetch
        aa.fetch = lambda track, prefix: {'claude-a-low': rec}
        try:
            with contextlib.redirect_stdout(buf):
                aa.refresh('/nonexistent/routing.json', ('claude-a',), 'claude-', ['--dry-run'])
        finally:
            aa.fetch = fetch
        warning = buf.getvalue().splitlines()[0]
        self.assertIn('empty for every variant', warning)
        self.assertIn('terminal_bench', warning)
        self.assertNotIn('intelligence', warning)


class TestUsageScript(unittest.TestCase):
    def _write_subagent(self, root, proj, sid, aid, agent_type, lines):
        sub_dir = os.path.join(root, proj, sid, 'subagents')
        os.makedirs(sub_dir, exist_ok=True)
        jsonl = os.path.join(sub_dir, f'{aid}.jsonl')
        with open(jsonl, 'w') as f:
            for item in lines:
                f.write(json.dumps(item) + '\n')
        if agent_type is not None:
            with open(os.path.join(sub_dir, f'{aid}.meta.json'), 'w') as f:
                if agent_type == '__CORRUPT__':
                    f.write('{bad json')
                else:
                    json.dump({'agentType': agent_type}, f)

    def test_cutoff_percentages_sum_per_section_and_effort_no_false_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Before cutoff: 100 tokens, effort=high, plus a tool result containing '"effort":"low"'
            self._write_subagent(tmp, 'p1', 's1', 'a1', 'model-routing:implementer-hard', [
                {'timestamp': '2026-12-01T10:00:00Z', 'type': 'user',
                 'message': {'content': 'reading file with "effort":"low" inside text'}},
                {'timestamp': '2026-12-01T10:00:01Z', 'type': 'assistant', 'effort': 'high',
                 'message': {'id': 'm1', 'model': 'claude-opus-5-5', 'usage': {'output_tokens': 100}}},
            ])
            # After cutoff: 300 tokens, corrupted meta.json, no message id
            self._write_subagent(tmp, 'p1', 's2', 'a2', '__CORRUPT__', [
                {'timestamp': '2026-12-05T10:00:00Z', 'type': 'assistant', 'effort': 'medium',
                 'message': {'model': 'claude-sonnet-5-5', 'usage': {'output_tokens': 200}}},
                {'timestamp': '2026-12-05T10:00:05Z', 'type': 'assistant',
                 'message': {'model': 'claude-sonnet-5-5', 'usage': {'output_tokens': 100}}},
            ])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                usage.count_runs('2026-12-01', '2026-12-03', tmp, normalize=True)
            out = buf.getvalue()
            # Each section must show 100.0% for its single entry (not 25% / 75% of combined total)
            self.assertEqual(out.count('100.0%'), 2, out)
            # Effort must be 'high' (not falsely matched 'low' from user text)
            self.assertIn('implementer-hard  claude-opus-5-5  high', out)
            # Corrupted meta falls back to '?' and both id-less messages are summed (200 + 100 = 300)
            self.assertIn('300 tok 100.0%  ?  claude-sonnet-5-5  medium', out)

    def test_tokens_prefix_price_and_unpriced_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
            proj_dir = os.path.join(tmp, 'p1')
            os.makedirs(proj_dir, exist_ok=True)
            with open(os.path.join(proj_dir, 'sess1.jsonl'), 'w') as f:
                # Dated model ID should match claude-opus-5-5 via prefix/substring lookup
                f.write(json.dumps({
                    'timestamp': now, 'type': 'assistant',
                    'message': {'id': 'm1', 'model': 'claude-opus-5-5-20261101',
                                'usage': {'input_tokens': 100000, 'output_tokens': 10000}},
                }) + '\n')
                # Streaming update with smaller usage must not overwrite larger usage
                f.write(json.dumps({
                    'timestamp': now, 'type': 'assistant',
                    'message': {'id': 'm1', 'model': 'claude-opus-5-5-20261101',
                                'usage': {'input_tokens': 0, 'output_tokens': 0}},
                }) + '\n')
                # Unknown model triggers unpriced warning
                f.write(json.dumps({
                    'timestamp': now, 'type': 'assistant',
                    'message': {'id': 'm2', 'model': 'claude-unknown-9-9',
                                'usage': {'input_tokens': 50000, 'output_tokens': 5000}},
                }) + '\n')

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                usage.tokens(7, tmp)
            out = buf.getvalue()
            # Opus 5.5: 0.1M * $4 + 0.01M * $20 = $0.60
            self.assertIn('est. API cost $0.60', out)
            self.assertIn('WARNING: 1 calls on unpriced models counted as $0: claude-unknown-9-9 (1)', out)

    def test_invalid_tokens_arg_exits(self):
        with self.assertRaises(SystemExit):
            usage.main(['--tokens', '-5'])
        with self.assertRaises(SystemExit):
            usage.main(['--tokens', 'abc'])


class TestGuardHook(unittest.TestCase):
    def test_session_start_outputs_reminder(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            guard.main(['--session-start'])
        data = json.loads(buf.getvalue())
        self.assertEqual(data['hookSpecificOutput']['hookEventName'], 'SessionStart')
        self.assertIn('model-routing', data['hookSpecificOutput']['additionalContext'])

    def test_blocks_max_effort_on_agent(self):
        self.assertEqual(guard.evaluate({'tool_name': 'Agent', 'tool_input': {'effort': 'max'}})[0], 'deny')
        self.assertEqual(guard.evaluate({'tool_name': 'Agent', 'tool_input': {'effort': 'xhigh'}}), (None, None))

    def test_blocks_mode_mismatch_and_nudges_missing_check(self):
        self.assertEqual(
            guard.evaluate({'tool_name': 'Agent', 'tool_input': {
                'subagent_type': 'model-routing:architect', 'prompt': 'Goal: review\nMode: review (no edits)',
            }})[0],
            'deny',
        )
        self.assertEqual(
            guard.evaluate({'tool_name': 'Agent', 'tool_input': {
                'subagent_type': 'model-routing:scout', 'prompt': 'Goal: edit file\nMode: implement',
            }})[0],
            'deny',
        )
        self.assertEqual(
            guard.evaluate({'tool_name': 'Agent', 'tool_input': {
                'subagent_type': 'model-routing:implementer', 'prompt': 'Goal: fix bug in foo.py',
            }})[0],
            'context',
        )
        self.assertEqual(
            guard.evaluate({'tool_name': 'Agent', 'tool_input': {
                'subagent_type': 'model-routing:implementer', 'prompt': 'Goal: fix bug\nChecks: pytest tests/',
            }}),
            (None, None),
        )

    def test_blocks_remote_and_device_in_subagent_only(self):
        for cmd in ('ssh user@robot ls', 'scp a.bin robot:/tmp/', 'cansend can0 123#DEADBEEF',
                    'cat /dev/ttyUSB0', 'rsync -av build/ host:/srv/app'):
            self.assertEqual(
                guard.evaluate({'tool_name': 'Bash', 'agent_type': 'implementer-hard', 'tool_input': {'command': cmd}})[0],
                'deny', cmd,
            )
            # Main session (no agent_type / agent_id) is allowed
            self.assertEqual(
                guard.evaluate({'tool_name': 'Bash', 'tool_input': {'command': cmd}}),
                (None, None), cmd,
            )
        # Normal local commands in subagent are allowed
        self.assertEqual(guard.evaluate({
            'tool_name': 'Bash', 'agent_type': 'implementer-hard', 'tool_input': {'command': 'pytest tests/'},
        }), (None, None))

    def test_guard_covers_every_shell_tool(self):
        for tool in ('Bash', 'Monitor', 'mcp__terminal__run_in_terminal'):
            call = {'tool_name': tool, 'tool_input': {'command': 'ssh user@robot ls'}}
            self.assertEqual(guard.evaluate({**call, 'agent_type': 'vision'})[0], 'deny', tool)
            self.assertEqual(guard.evaluate(call), (None, None), tool)
        with open(os.path.join(CLAUDE_DIR, 'hooks', 'hooks.json')) as f:
            matcher = json.load(f)['hooks']['PreToolUse'][0]['matcher']
        self.assertEqual(set(matcher.split('|')), guard.SHELL_TOOLS | {'Agent'})

    def test_readonly_agents_have_no_unguarded_shell(self):
        agents = os.path.join(CLAUDE_DIR, 'agents')
        for name in ('reviewer', 'reviewer-lite'):
            meta, _ = _parse_frontmatter(os.path.join(agents, f'{name}.md'))
            self.assertEqual(meta.get('tools'), 'Read, Grep, Glob, Bash', name)
        meta, _ = _parse_frontmatter(os.path.join(agents, 'extractor.md'))
        denied = {t.strip() for t in meta['disallowedTools'].split(',')}
        self.assertLessEqual(guard.SHELL_TOOLS | {'Edit', 'Write'}, denied)

    def test_blocks_mutations_in_readonly_bash_agents(self):
        for agent in ('reviewer', 'model-routing:reviewer-lite', 'model-routing:researcher'):
            for cmd in ('sed -i s/a/b/ foo.py', 'rm -rf tmpdir', 'git commit -m x',
                        'echo hi > foo.py', 'pip install requests', 'systemctl restart foo'):
                self.assertEqual(
                    guard.evaluate({'tool_name': 'Bash', 'agent_type': agent, 'tool_input': {'command': cmd}})[0],
                    'deny', f'{agent}: {cmd}',
                )
            for ok_cmd in ('pytest tests/ 2>&1', 'git diff HEAD', 'python3 -m unittest >/dev/null 2>&1',
                           'rg TODO src/ > /tmp/out.txt'):
                self.assertEqual(
                    guard.evaluate({'tool_name': 'Bash', 'agent_type': agent, 'tool_input': {'command': ok_cmd}}),
                    (None, None), f'{agent}: {ok_cmd}',
                )
        # Write-capable implementer can run mutating commands locally
        self.assertEqual(guard.evaluate({
            'tool_name': 'Bash', 'agent_type': 'implementer', 'tool_input': {'command': 'sed -i s/a/b/ foo.py'},
        }), (None, None))


if __name__ == '__main__':
    unittest.main()
