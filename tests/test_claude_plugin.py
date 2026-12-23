#!/usr/bin/env python3
"""Consistency and unit tests for the model-routing plugins (Claude Code, plus the Codex role files and data)."""
import contextlib, datetime, io, json, os, re, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLAUDE_DIR = os.path.join(ROOT, 'claude')
CODEX_DIR = os.path.join(ROOT, 'codex')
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

    def _db(self, *rel):
        with open(os.path.join(ROOT, *rel)) as f:
            return json.load(f)

    def test_stored_picks_match_aa_pick(self):
        for rel in (('claude', 'routing', 'routing.json'), ('codex', 'routing', 'gpt_rows.json')):
            db = self._db(*rel)
            picks = aa.pick(db['models'], aa.tiers_from_db(db))
            self.assertEqual(set(picks), {'standard', 'hard', 'architecture', 'critical'}, rel)
            for tier, chosen in picks.items():
                self.assertEqual(db['tiers'][tier]['pick'], chosen, f'{rel} tier {tier} pick mismatch')

    def _assigned(self, db):
        """{agent: (model, effort)} from the tier picks and other_agents."""
        out = {a: db['tiers'][t]['pick'] for t in db['tiers'] for a in db['tiers'][t]['agents']}
        out.update({a: v.split(' ')[0] for a, v in db['other_agents'].items()})
        return {a: (db['models'][k]['model'], db['models'][k]['effort']) for a, k in out.items()}

    def test_claude_agent_files_match_routing_json(self):
        db = self._db('claude', 'routing', 'routing.json')
        # Critical reuses the Hard agents and passes effort in the Agent call.
        self.assertEqual(db['tiers'].pop('critical')['agents'], ['implementer-hard', 'reviewer'])
        assigned = self._assigned(db)
        files = {fn[:-3] for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents'))}
        self.assertEqual(set(assigned), files)
        for name, (model, effort) in assigned.items():
            meta, _ = _parse_frontmatter(os.path.join(CLAUDE_DIR, 'agents', f'{name}.md'))
            self.assertEqual((meta['model'], meta['effort']), (model.split('-')[1], effort), name)

    def test_docs_match_roles_and_floors(self):
        def read(*rel):
            with open(os.path.join(ROOT, *rel)) as f:
                return f.read()
        dbs = self._db('claude', 'routing', 'routing.json'), self._db('codex', 'routing', 'gpt_rows.json')
        rows = [f"| `{fn[:-3]}` | {meta['model']} | {meta['effort']}"
                for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents'))
                for meta in [_parse_frontmatter(os.path.join(CLAUDE_DIR, 'agents', fn))[0]]]
        rows += [f"| `{name}` | {re.sub(r'(?<=[0-9])-(?=[0-9])', '.', model)} | {effort} |"
                 for name, (model, effort) in self._assigned(dbs[1]).items()]
        for readme in ('README.md', 'README.en.md'):
            text = read(readme)
            self.assertEqual([r for r in rows if r not in text], [], readme)
        floors = [{t: f'{f:g}' if k == 'intelligence' else f'{f:.2f}' for t, k, f in aa.tiers_from_db(db)} for db in dbs]
        for plugin, f in zip(('claude', 'codex'), floors):
            self.assertIn(f"Standard Terminal-Bench >= {f['standard']}, Hard >= {f['hard']}, Architecture Intelligence Index "
                          f">= {f['architecture']}, Critical Terminal-Bench >= {f['critical']}",
                          read(plugin, 'skills', 'model-routing', 'SKILL.md'))
        for tier in floors[0]:
            self.assertRegex(read('core', 'RULES.md'),
                             rf'\| {tier.capitalize()} \| [\w -]+ >= {floors[0][tier]}; {floors[1][tier]} \|')

    def test_codex_track_covers_stored_rows(self):
        with open(os.path.join(CODEX_DIR, 'scripts', 'refresh.py')) as f:
            track = set(re.findall(r"'(gpt-[a-z0-9-]+)'", f.read()))
        self.assertEqual(track, {v['model'] for v in self._db('codex', 'routing', 'gpt_rows.json')['models'].values()})

    def test_codex_role_files_match_gpt_rows(self):
        assigned = self._assigned(self._db('codex', 'routing', 'gpt_rows.json'))
        with open(os.path.join(CODEX_DIR, 'agents.toml')) as f:
            registered = dict(re.findall(r'\[agents\.([\w-]+)\]\ndescription = "[^"]* (\S+ \w+)\."', f.read()))
        self.assertEqual(set(assigned), {fn[:-5] for fn in os.listdir(os.path.join(CODEX_DIR, 'agents'))})
        self.assertEqual(set(assigned), set(registered))
        for name, (model, effort) in assigned.items():
            with open(os.path.join(CODEX_DIR, 'agents', f'{name}.toml')) as f:
                got = dict(re.findall(r'^(model|model_reasoning_effort) = "([^"]+)"', f.read(), re.M))
            self.assertEqual((got['model'].replace('.', '-'), got['model_reasoning_effort']), (model, effort), name)
            self.assertEqual(registered[name], f"{got['model']} {effort}", name)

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


class TestRefresh(unittest.TestCase):
    """refresh() must not overwrite good rows with gaps or with scores on another scale."""
    REC = {'release': {'slug': 'claude-a'}, 'intelligenceIndex': 50, 'terminalBench41': 0.6, 'scicode': 0.4,
           'lcr': 0.7, 'automationbenchPartialScore': 0.5, 'gdpval': 1300, 'hle': 0.2, 'critpt': 0.1,
           'omniscienceHallucinationRate': 0.4, 'price1mInputTokens': 2, 'price1mOutputTokens': 10,
           'intelligenceIndexCostPerTask': {'cost': {'total': 1.0}}, 'intelligenceIndexTimePerTask': 100,
           'intelligenceIndexOutputTokensPerTask': {'output': 5000},
           'timescaleData': {'medianOutputSpeed': 80, 'medianTimeToFirstChunk': 1.5}}
    real_fetch = staticmethod(aa.fetch)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, 'routing.json')
        self.recs = {f'claude-a-{e}': {**self.REC, 'effort': {'slug': e}} for e in ('low', 'medium')}
        self.scale = 'Index v1'
        self.addCleanup(setattr, aa, 'fetch', self.real_fetch)
        aa.fetch = lambda track, prefix: (self.recs, self.scale)
        self.assertIsNone(self.run_refresh())

    def run_refresh(self, *argv):
        """The refusal message, or None when the file was written."""
        self.out = io.StringIO()
        try:
            with contextlib.redirect_stdout(self.out):
                aa.refresh(self.path, ('claude-a',), 'claude-', list(argv))
        except SystemExit as e:
            return str(e)

    def stored(self):
        with open(self.path) as f:
            return json.load(f)

    def assert_refused(self, reason):
        before = self.stored()
        self.assertIn('left untouched', self.run_refresh() or '')
        self.assertIn(reason, self.out.getvalue())
        self.assertEqual(self.stored(), before)
        self.assertIsNone(self.run_refresh('--force'))
        self.assertNotEqual(self.stored(), before)

    def test_row_reads_every_field(self):
        row = self.stored()['models']['claude-a-low']
        self.assertEqual([k for k, v in row.items() if v is None], [])
        self.assertEqual((row['terminal_bench'], row['automation'], row['gdpval']), (0.6, 0.5, 1300))

    def test_refuses_metric_missing_for_every_variant(self):
        for rec in self.recs.values():
            del rec['terminalBench41']
        self.assert_refused('terminal_bench now empty')

    def test_refuses_metric_missing_for_one_variant(self):
        del self.recs['claude-a-low']['terminalBench41']
        self.assert_refused('terminal_bench now empty (field renamed, or no longer published): claude-a-low')

    def test_refuses_missing_variant(self):
        del self.recs['claude-a-low']
        self.assert_refused('missing variants: claude-a-low')

    def test_dry_run_writes_nothing(self):
        before = self.stored()
        self.recs['claude-a-low']['hle'] = 0.9
        self.assertIsNone(self.run_refresh('--dry-run'))
        self.assertEqual(self.stored(), before)

    def test_refuses_to_change_or_lose_a_pick(self):
        db = self.stored()
        db['tiers'] = {'hard': {'floor': 'terminal_bench >= 0.5', 'pick': 'claude-a-low'}}
        with open(self.path, 'w') as f:
            json.dump(db, f)
        self.recs['claude-a-low']['terminalBench41'] = 0.4
        self.assert_refused('hard pick changes from claude-a-low to claude-a-medium')
        self.recs['claude-a-medium']['terminalBench41'] = 0
        self.assert_refused('hard pick changes from claude-a-medium to none')
        self.assertIsNone(self.stored()['tiers']['hard']['pick'])

    def test_refuses_another_scoring_version(self):
        self.scale = 'Index v2'
        self.assert_refused('scoring changed from Index v1 to Index v2')

    def test_new_variant_without_scores_is_named_and_written(self):
        self.recs['claude-a-high'] = {'release': {'slug': 'claude-a'}, 'effort': {'slug': 'high'}}
        self.assertIsNone(self.run_refresh())
        self.assertIn('not ranked, a score, cost or time is missing: claude-a-high', self.out.getvalue())

    def test_fetch_names_the_version_most_pages_mention(self):
        rec = json.dumps({'id': '0' * 36, 'slug': 'claude-a', **self.REC}, separators=(',', ':'))
        page = f'{rec} Intelligence Index v5.0.2 → v5.1. ' + 'Intelligence Index v5.1. ' * 2
        self.addCleanup(setattr, aa, 'get', aa.get)
        aa.get = lambda url: page
        recs, scale = self.real_fetch(('claude-a',), 'claude-')
        self.assertEqual((list(recs), scale), (['claude-a'], 'Intelligence Index v5.1, Terminal-Bench 4.1'))

    def test_pick_skips_max_persistent_and_unranked(self):
        rows = {e: {'effort': e, 'cost_per_task': c, 'sec_per_task': 1, 'terminal_bench': 0.9}
                for e, c in (('max', 1), ('persistent', 1), (None, 1), ('high', 3), ('xhigh', None))}
        self.assertEqual(aa.pick(rows, (('hard', 'terminal_bench', 0.5),)), {'hard': 'high'})

    def test_unreadable_floor_stops(self):
        for floor in ('terminal-bench > 0.5', 'terminal_bnch >= 0.5'):
            with self.assertRaises(SystemExit):
                aa.tiers_from_db({'tiers': {'hard': {'floor': floor}}})

    def test_unknown_option_stops_before_fetching(self):
        # The dead proxy keeps a broken check from fetching and overwriting the repo's data files.
        env = {**os.environ, 'https_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}
        for plugin, data in ((CLAUDE_DIR, 'routing.json'), (CODEX_DIR, 'gpt_rows.json')):
            def run(*args):
                r = subprocess.run([sys.executable, '-I', os.path.join(plugin, 'scripts', 'refresh.py'), *args],
                                   env=env, capture_output=True, text=True, timeout=60)
                return r.returncode, r.stdout, r.stderr
            path = os.path.join(plugin, 'routing', data)
            with open(path) as f:
                before = f.read()
            for args in (['--dryrun'], ['dry-run'], ['--dry-run', '--forse'], ['--pick', '--track=claude-a'],
                         ['--track', 'claude-a', 'claude-b']):
                code, _, err = run(*args)
                self.assertEqual(code, 1, args)
                self.assertTrue(err.startswith('unknown option: '), (args, err))
            for args in (['--help'], ['-h'], ['--dry-run', '--help']):
                code, out, _ = run(*args)
                self.assertEqual((code, 'Usage: ' in out), (0, True), args)
            self.assertEqual(run('--pick')[0], 0)
            known = ['--dry-run', '--force'] + (['--track', 'claude-a'] if plugin == CLAUDE_DIR else [])
            self.assertNotIn('unknown option', run(*known)[2])
            with open(path) as f:
                self.assertEqual(f.read(), before)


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


# Reads that only mention a blocked command, and the real thing next to a read.
ALLOWED = (
    'sed -n 1,20p claude/skills/model-routing/SKILL.md', 'rg ssh README.md', 'cd a && rg "ssh |scp " f 2>&1 | head -3',
    'rg -n "git push" README.md', 'grep -rn rm docs/', 'git log --grep ssh -- f', 'sed -n 1p f | grep -i foo',
    'rg "\\"ssh h\\"" f', '(rg ssh f)',
)
BLOCKED = (
    'rg foo f; ssh h ls', 'rg foo f | ssh h tee x', 'rg foo f\nssh h ls', 'rg "$(ssh h ls)" f', 'cat <(ssh h cat f)',
    'timeout 5 ssh h ls', 'bash -c "cd x && ssh h ls"', 'echo "cd x; ssh h ls" | sh', 'rg a \\" ; ssh h ls',
    "cat <<E\nit's\nE\nssh h ls", "rg foo # 'x\nssh h ls\n# y'", 'grep -m1 x /dev/ttyACM0',
    'rg "= \\"" f; ssh h "ls"', 'git log --format="%h %s " ; ssh h "ls"', 'rg $\'\\\'\' f; ssh h \'a\' \'b\'',
    'rg foo # path C:\\\ntimeout 5 ssh h ls', 'cat "$(cat "f f"; ssh h "ls")"', "cat <<< 'cd . ; ssh h ls' | bash",
    "cat f  # what's here\nrg 'foo bar' f; ssh h 'ls'  # what's there", 'cat f | xargs -n1 ssh ', 'rsync -av $(pwd)/ h:/x', 'rsync -av a $(cat V):/x',
    'sed s/x/$(date +%s)/ -i f', "sed -Ee's/(a|b)/c/' -i f",
    'rg x f > out.py', 'rg -l x | xargs rm -f', 'git log | tee f', 'sed -i.bak s/a/b/ f', 'sed -n -Ei s/a/b/ f',
    'sed --in-place s/a/b/ f', "sed -e 's/a/b/;s/c/d/' -i f", 'perl -0777pi -e s/a/b/ f',
)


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
        for name, tools in (('reviewer', 'Read, Grep, Glob, Bash'), ('reviewer-lite', 'Read, Grep, Glob, Bash'),
                            ('researcher', 'Read, Grep, Glob, Bash, WebFetch, WebSearch')):
            meta, _ = _parse_frontmatter(os.path.join(agents, f'{name}.md'))
            self.assertEqual(meta.get('tools'), tools, name)
            self.assertIn(name, guard.READONLY_BASH_AGENTS)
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
        for cmd in BLOCKED:
            self.assertEqual(guard.evaluate({'tool_name': 'Bash', 'agent_type': 'reviewer', 'tool_input': {'command': cmd}})[0],
                             'deny', cmd)
        for cmd in ALLOWED:
            self.assertEqual(guard.evaluate({'tool_name': 'Bash', 'agent_type': 'reviewer', 'tool_input': {'command': cmd}}),
                             (None, None), cmd)
        # Write-capable implementer can run mutating commands locally
        self.assertEqual(guard.evaluate({
            'tool_name': 'Bash', 'agent_type': 'implementer', 'tool_input': {'command': 'sed -i s/a/b/ foo.py'},
        }), (None, None))


if __name__ == '__main__':
    unittest.main()
