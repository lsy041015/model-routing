#!/usr/bin/env python3
"""Consistency and unit tests for the model-routing plugins (Claude Code, plus the Codex role files and data)."""
import contextlib, datetime, io, json, os, random, re, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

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
    with open(path, encoding='utf-8') as f:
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
            with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
                data = json.load(f)
            self.assertIsInstance(data, dict)

    def test_all_agents_have_valid_frontmatter_and_safety_rule(self):
        agent_files = sorted(
            os.path.join(CLAUDE_DIR, 'agents', fn)
            for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents'))
            if fn.endswith('.md')
        )
        agent_files.append(os.path.join(CLAUDE_DIR, 'extras', 'Explore.md'))
        self.assertEqual(len(agent_files), 13)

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
        with open(os.path.join(CLAUDE_DIR, 'skills', 'model-routing', 'SKILL.md'), encoding='utf-8') as f:
            skill = f.read()
        expected = {
            'scout', 'classifier', 'reader', 'extractor', 'implementer', 'implementer-hard',
            'reviewer-lite', 'reviewer', 'researcher', 'writer', 'vision', 'architect',
        }
        actual = {fn[:-3] for fn in os.listdir(os.path.join(CLAUDE_DIR, 'agents')) if fn.endswith('.md')}
        self.assertEqual(actual, expected)
        for name in expected:
            self.assertIn(f'`{name}`', skill, f'agent {name} missing from SKILL.md')

    def _db(self, *rel):
        with open(os.path.join(ROOT, *rel), encoding='utf-8') as f:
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
            with open(os.path.join(ROOT, *rel), encoding='utf-8') as f:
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

    def test_readme_pictures(self):
        assets = os.path.join(ROOT, 'assets')
        r = subprocess.run([sys.executable, '-I', os.path.join(assets, 'build.py'), '--check'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for readme, lang in (('README.md', 'ko'), ('README.en.md', 'en')):
            with open(os.path.join(ROOT, readme), encoding='utf-8') as f:
                used = set(re.findall(r'assets/([\w.-]+\.svg)', f.read()))
            self.assertEqual(used, {fn for fn in os.listdir(assets) if fn.endswith(f'.{lang}.svg')}, readme)

    def test_codex_track_covers_stored_rows(self):
        with open(os.path.join(CODEX_DIR, 'scripts', 'refresh.py'), encoding='utf-8') as f:
            track = set(re.findall(r"'(gpt-[a-z0-9-]+)'", f.read()))
        self.assertEqual(track, {v['model'] for v in self._db('codex', 'routing', 'gpt_rows.json')['models'].values()})

    def test_codex_role_files_match_gpt_rows(self):
        assigned = self._assigned(self._db('codex', 'routing', 'gpt_rows.json'))
        with open(os.path.join(CODEX_DIR, 'agents.toml'), encoding='utf-8') as f:
            registered = dict(re.findall(r'\[agents\.([\w-]+)\]\ndescription = "[^"]* (\S+ \w+)\."', f.read()))
        self.assertEqual(set(assigned), {fn[:-5] for fn in os.listdir(os.path.join(CODEX_DIR, 'agents'))})
        self.assertEqual(set(assigned), set(registered))
        for name, (model, effort) in assigned.items():
            with open(os.path.join(CODEX_DIR, 'agents', f'{name}.toml'), encoding='utf-8') as f:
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
        self.unread = []
        aa.fetch = lambda track, prefix: (self.recs, self.scale, self.unread)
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
        with open(self.path, encoding='utf-8') as f:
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
        with open(self.path, 'w', encoding='utf-8') as f:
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
        recs, scale, unread = self.real_fetch(('claude-a',), 'claude-')
        self.assertEqual((list(recs), scale, unread), (['claude-a'], 'Intelligence Index v5.1, Terminal-Bench 4.1', []))

    def test_refuses_an_unread_page(self):
        self.unread = ['claude-a-high']
        self.assertIn('left untouched', self.run_refresh() or '')
        self.assertIn('pages not read, so rows may be missing: claude-a-high', self.out.getvalue())

        def get(url):
            if url.endswith('claude-b'):
                raise OSError('gone')
            return ''
        with mock.patch.object(aa, 'get', get), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.real_fetch(('claude-a', 'claude-b'), 'claude-')[2], ['claude-b'])

    def test_track_is_stored_only_when_given(self):
        self.assertNotIn('track', self.stored())
        self.assertIsNone(self.run_refresh('--track', 'claude-a'))
        self.assertEqual(self.stored()['track'], ['claude-a'])

    def test_pick_skips_max_persistent_and_unranked(self):
        rows = {e: {'effort': e, 'cost_per_task': c, 'sec_per_task': 1, 'terminal_bench': 0.9}
                for e, c in (('max', 1), ('persistent', 1), (None, 1), ('high', 3), ('xhigh', None))}
        self.assertEqual(aa.pick(rows, (('hard', 'terminal_bench', 0.5),)), {'hard': 'high'})

    def test_unreadable_floor_stops(self):
        for floor in ('terminal-bench > 0.5', 'terminal_bnch >= 0.5'):
            with self.assertRaises(SystemExit):
                aa.tiers_from_db({'tiers': {'hard': {'floor': floor}}})

    def test_offline_is_not_reported_as_a_format_change(self):
        with mock.patch.object(aa, 'get', side_effect=OSError('offline')), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, 'could not read any page'):
                self.real_fetch(('claude-opus-5-6',), 'claude-')

    def test_unknown_option_stops_before_fetching(self):
        # The dead proxy keeps a broken check from fetching and overwriting the repo's data files.
        env = {**os.environ, 'https_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}
        for plugin, data in ((CLAUDE_DIR, 'routing.json'), (CODEX_DIR, 'gpt_rows.json')):
            def run(*args):
                r = subprocess.run([sys.executable, '-I', os.path.join(plugin, 'scripts', 'refresh.py'), *args],
                                   env=env, capture_output=True, text=True, timeout=60)
                return r.returncode, r.stdout, r.stderr
            path = os.path.join(plugin, 'routing', data)
            with open(path, encoding='utf-8') as f:
                before = f.read()
            for args in (['--dryrun'], ['dry-run'], ['--dry-run', '--forse'], ['--pick', '--track=claude-a'],
                         ['--track', 'claude-a', 'claude-b'], ['--track', 'claude-a', 'claude-a'], ['--track', '--bogus']):
                code, _, err = run(*args)
                self.assertEqual(code, 1, args)
                self.assertTrue(err.startswith('unknown option: '), (args, err))
            for args in (['--help'], ['-h'], ['--dry-run', '--help']):
                code, out, _ = run(*args)
                self.assertEqual((code, 'Usage: ' in out), (0, True), args)
            self.assertEqual(run('--pick')[0], 0)
            self.assertIn('takes no other option', run('--pick', '--dry-run')[2])
            if plugin == CLAUDE_DIR:
                self.assertIn('takes no other option', run('--pick', '--track', 'claude-a')[2])
                self.assertIn('--track needs', run('--track', '--dry-run')[2])
            known = ['--dry-run', '--force'] + (['--track', 'claude-a'] if plugin == CLAUDE_DIR else [])
            self.assertNotIn('unknown option', run(*known)[2])
            with open(path, encoding='utf-8') as f:
                self.assertEqual(f.read(), before)


class TestUsageScript(unittest.TestCase):
    def _write_subagent(self, root, proj, sid, aid, agent_type, lines):
        sub_dir = os.path.join(root, proj, sid, 'subagents')
        os.makedirs(sub_dir, exist_ok=True)
        jsonl = os.path.join(sub_dir, f'{aid}.jsonl')
        with open(jsonl, 'w', encoding='utf-8') as f:
            for item in lines:
                f.write(json.dumps(item) + '\n')
        if agent_type is not None:
            with open(os.path.join(sub_dir, f'{aid}.meta.json'), 'w', encoding='utf-8') as f:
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
            self.assertLess(out.index('== before'), out.index('== after'))
            # Effort must be 'high' (not falsely matched 'low' from user text)
            self.assertIn('implementer-hard  claude-opus-5-5  high', out)
            # Corrupted meta falls back to '?' and both id-less messages are summed (200 + 100 = 300)
            self.assertIn('300 tok 100.0%  ?  claude-sonnet-5-5  medium', out)

    def test_tokens_prefix_price_and_unpriced_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
            proj_dir = os.path.join(tmp, 'p1')
            os.makedirs(proj_dir, exist_ok=True)
            with open(os.path.join(proj_dir, 'sess1.jsonl'), 'w', encoding='utf-8') as f:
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

    def test_tokens_skips_what_is_not_a_model_call(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        call = {'timestamp': now, 'type': 'assistant', 'message': {'id': 'm1', 'model': 'claude-opus-5-6', 'usage': {'input_tokens': 1000000}}}
        error = {'timestamp': now, 'type': 'assistant', 'message': {'id': 'e1', 'model': '<synthetic>', 'usage': {'input_tokens': 0}}}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.join(tmp, 'subagents')    # a folder of that name above the root changes nothing
            os.makedirs(os.path.join(tmp, 'projects', 'p1'))
            for name, items in (('s1', [call, error, ['"usage"']]), ('fork', [call])):  # a fork repeats the same message
                with open(os.path.join(tmp, 'projects', 'p1', name + '.jsonl'), 'w', encoding='utf-8') as f:
                    f.writelines(json.dumps(item) + '\n' for item in items)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=tmp):
                usage.main(['--tokens'])
        self.assertIn('est. API cost $4.00', buf.getvalue())
        self.assertNotIn('unpriced', buf.getvalue())
        self.assertRegex(buf.getvalue(), r'(?m)^main +1 ')

    def test_tokens_prices_1h_cache_writes_at_2x(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        usage_ = {'cache_creation_input_tokens': 2000000,
                  'cache_creation': {'ephemeral_5m_input_tokens': 1000000, 'ephemeral_1h_input_tokens': 1000000}}
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'p1'))
            with open(os.path.join(tmp, 'p1', 's1.jsonl'), 'w', encoding='utf-8') as f:
                f.write(json.dumps({'timestamp': now, 'message': {'id': 'm1', 'model': 'claude-opus-5-6', 'usage': usage_}}) + '\n')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                usage.tokens(7, tmp)
        # Opus 5.6 input $4: 1M * $5 (5m) + 1M * $8 (1h)
        self.assertIn('est. API cost $13.00', buf.getvalue())

    def test_invalid_tokens_arg_exits(self):
        with self.assertRaises(SystemExit):
            usage.main(['--tokens', '-5'])
        with self.assertRaises(SystemExit):
            usage.main(['--tokens', 'abc'])
        for args in (['--tokens', '7', 'x'], ['2026-12-01', '--tokens'], ['2026-12-01', '2026-12-02', 'x']):
            with self.assertRaisesRegex(SystemExit, 'unexpected argument'):
                usage.main(args)


# What a reviewer may run: reads, tests, and work on a copy in the temp folder.
ALLOWED = (
    'sed -n 1,20p claude/skills/model-routing/SKILL.md', 'rg ssh README.md', 'cd a && rg "ssh |scp " f 2>&1 | head -3',
    'rg -n "git push" README.md', 'grep -rn rm docs/', 'git log --grep ssh -- f', 'sed -n 1p f | grep -i foo',
    'rg "\\"ssh h\\"" f', '(rg ssh f)', 'pytest tests/ 2>&1', 'git diff HEAD', 'python3 -m unittest >/dev/null 2>&1',
    # text in quotes, heredocs and tests is not a redirection
    'rg "=>" src/', 'rg -n "-> int" .', "grep -n '>=' f", "git log --format='%h %an <%ae>'", "awk '$3 > 100' f",
    "jq 'select(.n > 5)' f", "python3 -c 'print(3 > 2)'", "python3 - <<'E'\ndef f() -> int:\n    return 1 > 0\nE",
    '[[ $a > $b ]] && echo y', '(( a > 3 ))', 'echo $((a > b))', 'for ((i=5;i>0;i--)); do echo $i; done', 'cmd >&2',
    'diff <(sort a) <(sort b)', "rg 'a|b>c' f | awk -F'>' '{print $2}'",
    # git, package and service commands that only read
    'git merge-base main HEAD', 'git diff $(git merge-base main HEAD)', 'git stash list', 'git apply --check p.diff',
    'git branch -a', 'git branch --contains HEAD', 'git tag -l "v*"', 'git remote -v', 'git worktree list',
    'git config --get user.name', 'git fetch origin pull/3/head', 'npm test', 'npm run update', 'uv run pytest',
    'cargo test add', 'systemctl status nginx', 'sed -n 1,40p a.py; pytest --ignore=tests/slow',
    "sed -n 1p f; find . -name '*.py' -print", 'sed -n 1p f && go test -timeout 30s ./...', './install --check',
    'case $1 in rm) echo a;; ssh) echo b;; esac', 'a=(rm -rf x); echo ${#a[@]}', 'ls /dev/ttyUSB0', 'rtk git status',
    # writes to the temp folder
    'rg TODO src/ > /tmp/out.txt', 'rg x | tee /tmp/x', 'cp -r . /tmp/work', 'echo x > "${TMPDIR:-/tmp}/y"',
    'S=/tmp/a/b\necho x > $S/out.txt', 'sed -i s/a/b/ /tmp/w/f', 'rm -f /tmp/w/x.log', 'git worktree add /tmp/w HEAD',
    'S=$(mktemp -d); cp -r . $S/w && cd $S/w && rm -rf build && git checkout main && npm ci',
    'cd /tmp/x && cat > t.py <<E\nx = 1 > 0\nE\npython3 t.py', 'python3 -m venv /tmp/v && /tmp/v/bin/pip install x',
    'cp report.txt /tmp', 'cp -r src "$TMPDIR"', 'mv /tmp/x/a /tmp/', 'rsync -a src /tmp/', 'D=$(mktemp -d -p /tmp) && cp a $D/b && rm -r $D',
    'for d in /tmp/a /tmp/b; do rm -rf $d; done', 'find /tmp/x -name "*.o" | grep foo | xargs rm', 'sed -i -e s/a/b/ -e s/c/d/ /tmp/f',
    'cd /tmp/x || exit 1; rm -rf build', 'cd /tmp/x || { echo "no copy" >&2; exit 1; }\nrm -rf build', 'rm -rf /private/tmp/x',
    'patch --dry-run -p1 -i a.patch', 'patch /tmp/w/f a.patch', 'patch -d /tmp/w -p1 -i a.patch', 'patch -o /tmp/out f a.patch',
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && patch -p1 < /tmp/a.patch', 'python3 -I -m pip list', 'python3 -c "import pip" -m pip install x',
    '/tmp/v/bin/python -I -m pip install x', 'python3 -I -m pytest', 'python3 t.py -m pip install x',
    '. /tmp/v/bin/activate && pip install x', 'npm ci --prefix /tmp/x', 'pip install -t /tmp/x foo', 'cd /tmp/x && npm install',
    'D=$(mktemp -d) && git clone -q . $D && cd $D && git checkout -b try && git commit -am x && git stash',
    'git worktree add /tmp/no-such-wt HEAD && cd /tmp/no-such-wt && git checkout HEAD~1 && git restore .',
    'set -e\ncd /tmp/w\ngit init', 'T=$(mktemp -d 2>/dev/null || mktemp -d -t x); touch $T/a', 'uv pip install --python /tmp/v/bin/python x',
    'git worktree add --detach /tmp/w', 'git worktree add /tmp/no-such-wt HEAD && cd /tmp/no-such-wt && git reset --hard',
    'files=(/tmp/a /tmp/b); rm "${files[@]}"', 'gh pr merge --help', 'gh project item-list 1', 'glab ci trace',
    'case $1 in ssh) echo a;; scp|sftp) echo b;; esac', 'git clean -nd', 'git reflog HEAD', 'git submodule foreach git status',
    'gh pr view 3 -R o/r', 'gh pr diff 3', 'gh api repos/o/r/pulls', 'gh run list', "gh api graphql -f query='query { viewer { login } }'",
    'find /tmp/w -name "*.pyc" -delete', 'find /tmp/w -name x -exec rm {} \\;', 'cd /tmp; rm -rf w/build',
    # a link may be made and removed, and what is next to it changed
    'D=$(mktemp -d) && ln -s /home/u/project/node_modules $D/node_modules && rm -rf $D/build && rm $D/node_modules',
    'ln -s /tmp/no-a /tmp/no-b && touch /tmp/no-b/f',
    # a folder that mkdir makes is there for the next line
    'mkdir -p /tmp/no-c && cd /tmp/no-c\nrm -f a', 'mkdir /tmp/no-c; cd /tmp/no-c\nrm -f a', 'mkdir -p /tmp/no-c/a/b; cd /tmp/no-c/a; rm -f x',
    'mkdir -p /tmp/no-c; bash -c "cd /tmp/no-c; rm -f a"; rm -rf /tmp/no-c', 'git init -q /tmp/no-r', 'git init --bare /tmp/no-r.git',
    'git clone https://x/y /tmp/no-c && cd /tmp/no-c && git checkout v1', 'if [ -d x ]; then cd /tmp; rm -rf build; fi', 'cd /tmp && { ls; rm -rf build; }\nrm -rf build',
    'cd /tmp; server & rm -rf build', 'cd /tmp/no-c && (ls; rm -rf build)', 'cd /tmp/no-c && ls || exit 1\nrm -rf build', 'N=$((2 * (3 + 1))) && cd /tmp\nrm -rf build',
    '(case x in a) ls;; esac) && ls', 'case x in a|rm) ls;; esac', 'cd /tmp && if a; then ls; else rm -rf build; fi', 'cd /tmp || exit 1\nif a; then rm -rf build; fi\nrm -rf build',
    'cd /tmp && rm -rf $PWD/build', 'time for i in 1 2; do ls; done', 'time -p ls', 'echo $((1 + (2 * 3))) > /tmp/f', 'echo ls | sh', 'if a; then find /tmp/x -name y | xargs rm; fi', '{ export D=/tmp/a; rm -rf $D; }',
    'mkdir /tmp/no-c && cd /tmp/no-c\nrm -f a', 'rm -rf /tmp/no-c; mkdir -p /tmp/no-c; cd /tmp/no-c; rm -f a', 'F=$(mktemp); D=$(mktemp -d)\nrm -f "$F"\ncd "$D"\nrm -f a',
    'mv /tmp/a.zip /tmp\ncd /tmp\nrm -f b', 'set -e\ncd /tmp/no-c\nset +e\nrm -rf build', 'git init -b main /tmp/no-r', 'time -f %e ls',
    'cd /tmp && if a; then ls; else (rm -rf build); fi', 'cd /tmp\nfunction f () { rm -rf build; }\nrm -rf build', 'function rm { ls; }', 'if(true); then ls; fi',
    # a new shell gets the exported variables
    'export D=$(mktemp -d); bash -c \'cd "$D" && rm -rf build\'', 'D=/tmp/a bash -c \'rm -rf "$D"\'', 'D=$(mktemp -d); eval \'cd "$D" && rm -rf build\'',
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && python3 -m venv .venv && . .venv/bin/activate && pip install x',
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && .venv/bin/python -m pip install x', 'D=$(mktemp -d); trap \'rm -rf "$D"\' EXIT', 'bash -euo pipefail check.sh', 'conda run -n x pytest',
    'trap \'rm -rf "$D"\' EXIT\nD=$(mktemp -d)', '(D=$(mktemp -d); trap \'rm -rf "$D"\' EXIT)',
    'git format-patch --stdout -1', 'git format-patch -o/tmp/x -1', 'git format-patch --output-directory=/tmp/x -1', 'npm audit', 'yarn --version', 'chmod -x /tmp/f',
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
    'sed -i s/a/b/ foo.py', 'rm -rf tmpdir', 'git commit -m x', 'echo hi > foo.py', 'pip install requests', 'systemctl restart foo',
    'git -C . reset --hard', 'git -C /home/u/x checkout main', 'git -c a=b push', 'git restore .', 'git branch -D x', 'git branch new',
    'git tag v1', 'git pull', 'git cherry-pick a', 'git stash', 'git stash pop', 'git apply p.diff', 'git worktree add ../w',
    'find . -delete', "find . -name '*.py' -delete", 'find . -name x -exec rm {} \\;', '/bin/rm -rf build', '\\rm x', 'touch a',
    'echo x 1> f', 'echo x &> f', 'echo x >| f', 'cat <<E > f\nx\nE', 'python3 gen.py > "out file.txt"', '(echo a) > f',
    'npm ci', 'npm i x', 'apt-get -y install x', 'uv add x', 'uv pip install x', 'python3 -m pip install x', 'yarn',
    'python3 -I -m pip install x', 'python3 -Im pip install x', 'python3 -mpip install x', 'python3 -X utf8 -u -m pip install x', 'py -3 -m pip install x',
    'patch -i /tmp/a.patch', 'patch -p1 -i /tmp/a.patch', 'patch --input=/tmp/a.patch', 'patch -p1 < /tmp/a.patch', 'patch foo.py /tmp/a.patch',
    'patch -d /home/u/x -i /tmp/a.patch', 'patch --unknown -i /tmp/a.patch', 'cd /tmp/x && patch /home/u/project/f a.patch',
    'systemctl --user restart x', 'service nginx restart', 'cp a b', 'mv /tmp/a b', 'dd if=a of=b',
    # wrappers, functions and unknown targets
    'eval "rm -rf x"', 'sudo -u bob rm x', 'env A=b rm x', 'time -p rm x', 'if true; then rm x; fi', '{ rm x; }',
    'f() { rm x; }; f', 'for f in *; do rm $f; done', 'ls | xargs -I{} rm {}', 'X=$(rm -rf y)', 'echo x > $OUT/y',
    'rtk git commit -m x', 'uv run rm x', 'npm exec -- rm x',
    'gh pr checkout 3', 'gh pr merge 3 --squash', 'gh pr review 3 --approve', 'gh -R o/r issue close 1', 'gh api -X DELETE repos/o/r',
    'gh api repos/o/r/issues -f title=x', 'git tag -am x v1', 'git branch -rd origin/x', 'git fetch origin main:main',
    'git submodule foreach git reset --hard', 'find /tmp/x . -name "*.pyc" -delete', 'find . -name "*.o" | xargs rm',
    # what a temp copy still shares with the user
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && git commit -am fix && git push', 'git -C /tmp/x push', 'cd /tmp/x && npm publish',
    'cd /tmp/x && git config --global user.name x', 'cd /tmp/x && pip install foo', 'cd /tmp && sudo apt-get install -y jq',
    'cd /tmp/x && npm install -g foo', 'cd /tmp/x && cargo install foo', 'cd /tmp/x && uv tool install foo',
    'git worktree add /tmp/no-such-wt HEAD && cd /tmp/no-such-wt && git branch -D main',
    'git worktree add /tmp/review-wt', 'cd /tmp/x && npm ci --prefix /home/u/project', 'twine upload dist/*', 'npm unpublish x',
    'cd /tmp/x && git --git-dir=/home/u/project/.git reset --hard', 'files=(/tmp/a src/b); rm "${files[@]}"',
    'case "$(git pull)" in *up*) echo;; esac',
    # a variable or a cd that no longer holds
    'cd /tmp/no-such-dir-1 && source v/bin/activate; git reset --hard', 'cd /tmp/no-such-dir-1; set -e; rm -rf build',
    'set -e; cd /tmp/no-such-dir-1 && ls; rm -rf build',
    'f=/tmp/out.txt; pytest > $f; for f in src/*.py; do sed -i s/a/b/ "$f"; done', 'f=/tmp/a; read f; rm -rf $f', 'f=/tmp/a; unset f; rm -rf $f/x',
    'cd /tmp/no-such-wt 2>/dev/null || git worktree add /tmp/no-such-wt HEAD; git checkout main', 'cd /tmp/no-such-dir-1; npm install',
    'd=/tmp/a; d+=/../../home/x; rm -rf $d',
    # a temp folder the command may not be in
    'cd /tmp/no-such-dir-1; rm -rf build', 'cd /tmp/no-such-dir-1 && ls\nrm -rf build', 'rm -rf /tmp/*', 'rm -rf /tmp/../home/x',
    # links out of the temp folder, made in the same command
    'ln -s /home/u/project /tmp/no-l && rm -rf /tmp/no-l/src', 'ln -s "$PWD" /tmp/no-l; echo x > /tmp/no-l/f', 'ln f /tmp/no-l && echo x > /tmp/no-l',
    'D=$(mktemp -d) && ln -s /home/u/project $D && cd $D/project && rm -rf src', 'ln -s /home/u /tmp/no-l && bash -c "rm -rf /tmp/no-l/project"',
    'ln -s /tmp/no-b /tmp/no-a; ln -s /home/u /tmp/no-b; touch /tmp/no-a/f', 'ln -s /tmp/no-a /tmp/no-a; touch /tmp/no-a/f',
    '(cd /tmp && ls); echo y > f', 'pushd /tmp && popd && echo > f', 'cd /tmp && cd - && echo > f',
    # a cd that may have been skipped, or ran elsewhere
    '[ -n "$CI" ] && cd /tmp\ngit reset --hard', 'if a; then cd /tmp; fi; git stash', 'if a; then cd /tmp; else rm -rf build; fi', 'f() { cd /tmp; }\nrm -rf build',
    'for d in a b; do cd /tmp; done; rm -rf build', 'case $1 in a) cd /tmp;; b) rm -rf build;; esac', 'cd /tmp && server &\nrm -rf build', 'ls | cd /tmp; rm -rf build',
    'cd /tmp/no-c && (ls)\nrm -rf build', 'cd /tmp/no-c; cp a b', 'cd /tmp/no-c; echo x > f', 'cd /tmp/no-c; cd sub && rm -rf build', '! cd /tmp && rm -rf build', '[ -d x ] || cd /tmp && rm -rf build',
    'cd /tmp || exit 1 & rm -rf build', 'cd /tmp/no-c || exit 1 | rm -rf build', 'cd /tmp/no-c || { echo no; exit 1; } | rm -rf build', 'cd /tmp/no-c || return 1\nrm -rf build',
    'cd /tmp/no-c; if a; then cd /tmp/no-c || exit 1; fi; rm -rf build', 'A=$(git rev-parse x) && cd /tmp\ngit checkout $A', 'X=$((cd /tmp; ls); rm -rf build)\necho $((1 + 1))',
    'cd /tmp && ls | if cd -; then rm -rf build; fi', 'cd /tmp && if a; then cd -; else cd /tmp; fi; rm -rf build', '(ls) | cd /tmp && rm -rf build', '! D=$(mktemp -d) && cd /tmp; rm -rf build',
    '{ case x in a) cd /tmp;; b) rm -rf build;; esac; }', 'X=$(case x in a) ls;; b) rm -rf build;; esac)', 'case x in (a) rm -rf build;; esac', 'rm -rf build | case x in a) ls;; esac', 'rm -rf build\ncd /tmp\necho "open',
    'time if a; then cd /tmp; fi; git stash', '(cd /tmp; ls)\nrm -rf build\necho "open', 'cd /tmp/my folder; rm -rf build',
    # a branch or a loop ends at its else or done, also for what is read before the next command ends; if( needs no space
    'if a; then cd /tmp || exit 1; else (rm -rf build); fi', 'if a; then cd /tmp || exit 1; else echo $(rm -rf build); fi', 'for d in a; do cd /tmp || exit 1; done < <(rm -rf build)',
    'if(rm -rf build); then ls; fi', 'if a; then for((i=0;i<3;i++)); do ls; done; cd /tmp; fi; rm -rf build', 'function f () { cd /tmp || exit 1; }; rm -rf build', 'function f(rm -rf build)',
    # $PWD, a hard link and mkdir after a cd that may have failed
    'cd /tmp/no-c; rm -rf $PWD/build', 'cd /tmp/no-c; ln f /tmp/no-l && echo x > /tmp/no-l', 'cd /tmp/no-c; mkdir -p sub; cd /tmp/no-c/sub; rm -rf build',
    # the end of $((...)), and what a pipe hands to a shell
    'echo "$(x=$((1 + (2)))\nrm -rf build\n)"', '((i = $(rm -rf build; echo 1)))', "if a; then echo 'rm -rf build' | sh; fi", "time echo 'rm -rf build' | sh", "echo -e 'rm -rf build' | sh", "printf '%s\\n' 'rm -rf build' | bash",
    # set -e ends the script only outside ||, $(...) and a pipe, and a new bash starts without it
    'set -e\ncd /tmp/no-c || ls\nrm -rf build', 'set -e; set +e; cd /tmp/no-c; rm -rf build', "set -e; bash -c 'cd /tmp/no-c; rm -rf build'", 'set -e; X=$(cd /tmp/no-c; rm -rf build)', 'set -e | ls; cd /tmp/no-c; rm -rf build',
    'f() { set -e; }\ncd /tmp/no-c; rm -rf build', 'ls /no && set -e\ncd /tmp/no-c\nrm -rf build', 'set -e; if cd /tmp/no-c; rm -rf build; then ls; fi',
    'set -e; if a; then set +e; fi; cd /tmp/no-c; rm -rf build', 'set -e; set +o errexit; cd /tmp/no-c; rm -rf build',
    # a folder that may not be there: clone fails when it was run before, cp when a name is wrong, mkdir without its parent
    'git clone -q . /tmp/no-c && cd /tmp/no-c\ngit reset --hard', 'git worktree add --detach /tmp/no-c HEAD && cd /tmp/no-c\ngit reset --hard', 'cp -r . /tmp/no-c; cd /tmp/no-c/src; sed -i s/a/b/ f',
    'mkdir /tmp/no-c/x; cd /tmp/no-c/x; rm -rf build', 'test -f a && mkdir -p /tmp/no-c; cd /tmp/no-c; rm -rf build', 'if a; then mkdir -p /tmp/no-c; fi\ncd /tmp/no-c\nrm -rf build',
    'mkdir -p /tmp/no-c; rm -rf /tmp/no-c; cd /tmp/no-c; rm -rf build', "bash -c 'cd /tmp/no-c; rm -rf build'; mkdir -p /tmp/no-c", 'D=$(mktemp -d); cd $D/typo; rm -rf build',
    'mkdir -p /tmp/no-c; (rm -rf /tmp/no-c); cd /tmp/no-c; rm -rf build', 'mkdir -p /tmp/no-c; rm -rf /tmp/no-c | cat; cd /tmp/no-c; rm -rf build', 'D=$(mktemp -d); rm -rf $D; cd $D; rm -rf build',
    # what a pipe, a chain in the background, (...) or a new bash does not pass on
    'D=/tmp/a | ls; rm -rf $D', 'D=/tmp/a && ls & rm -rf $D', 'D=$(mktemp -d); bash -c \'cd "$D" && rm -rf build\'', "D=$(mktemp -d); bash <<'E'\ncd $D && rm -rf build\nE",
    '(. /tmp/v/bin/activate); pip install x', 'python3 -m venv /tmp/v && . /tmp/v/bin/activate && uv add x',
    'TMPDIR=build; bash -c \'rm -rf "$TMPDIR/x"\'', 'uv add -p /tmp/v/bin/python x', 'git init --template /tmp/t .',
    # runners, shell options and traps
    "bash -euo pipefail -c 'rm x'", "bash --rcfile f +x -c 'rm x'", "trap 'rm -rf src' EXIT", "trap -- 'rm -rf src' EXIT", 'uv run --with x rm -r build', 'conda run -n e pip install x', 'npx -p x rm a',
    'uvx --from x rm a', 'pipx run rm a', 'pnpm dlx rm a', 'mise x -- rm a', 'timeout --signal KILL 5 rm x',
    'time -f %e rm x', 'D=$(mktemp -d); trap \'rm -rf "$D"\' EXIT; D=/home/u/x',
    # a copied environment installs into the original
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && .venv/bin/pip install x', 'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && . .venv/bin/activate && pip install x',
    'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && . .venv/bin/activate && uv pip install x',
    'pip3.11 install x', 'npm audit fix', 'go mod tidy', 'chmod -x f', 'git format-patch -1', 'git init', 'git init /home/u/x',
)
# Remote and device rules hold in every agent of this plugin.
REMOTE_BLOCKED = (
    'ssh user@robot ls', 'scp a.bin robot:/tmp/', 'cansend can0 123#DEADBEEF', 'cat /dev/ttyUSB0', 'rsync -av build/ host:/srv/app',
    'CMD="ssh h"; $CMD ls', 'c=(ssh h); "${c[@]}" ls', 'tmux new -d "ssh h"', 'flock /tmp/l ssh h ls', 'PORT=/dev/ttyUSB0 ./run',
    'p=/dev/ttyUSB0; cat $p', 'python3 t.py --port=/dev/ttyACM0', 'echo a > /dev/ttyUSB0', 'cat < /dev/ttyS0',
    "python3 - <<E\nopen('/dev/ttyUSB0')\nE", 'cat <<E\n$(ssh h ls)\nE', '/usr/bin/ssh h', 'ssh.exe h', '`ssh h`', 'a && (b; ssh h)',
    'screen /dev/ttyUSB0 115200', 'minicom -D /dev/serial/by-id/usb-1', 'cat /dev/tty.usbserial-10', 'cat /dev/cu.usbmodem1',
    'case "$(ssh host uname)" in Linux) echo a;; esac', 'expect -c "spawn ssh host"', 'sudo --user x ssh host', 'while read l; do ssh $l; done < hosts', 'sh <<E\nssh h ls\nE', 'rtk proxy ssh h ls', 'uv run ssh h', 'direnv exec . ssh h',
    'if(ssh h ls); then ls; fi', 'while(ssh h ls); do ls; done',
    'cat /dev/gpiochip0', 'cat /dev/hidraw0', 'gpioset gpiochip0 1=1', 'i2cset -y 1 0x40 0 1', 'ip link set can0 up',
    'sudo ip link set dev can0 type can bitrate 500000', 'ifconfig can0 up',
    'ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist x', 'ros2 service call /e_stop std_srvs/srv/Trigger', 'ros2 action send_goal /move a b',
    'ros2 param set /base max_speed 2.0', 'timeout 5 ros2 topic pub /cmd_vel a b', 'rostopic pub /cmd_vel a b', 'rosservice call /e_stop',
    'source /opt/ros/humble/setup.bash && ros2 topic pub /cmd_vel a b', 'esptool.py write_flash 0 fw.bin', 'python3 -m esptool write_flash 0 fw.bin',
    'openocd -f board.cfg -c "program fw.elf"', 'avrdude -p m328p -U flash:w:f.hex', 'st-flash write fw.bin 0x8000000', 'pio run -t upload',
    'platformio run --target upload', 'idf.py build flash', 'west flash', 'arduino-cli upload -p COM3 .', 'arduino-cli compile -u .',
    "bash -euo pipefail -c 'ssh h ls'", 'bash -euo pipefail <<E\nssh h ls\nE', 'bash -s -- a <<E\nssh h ls\nE', 'bash /dev/stdin <<E\nssh h ls\nE', "trap 'ssh h stop' EXIT",
    'conda run -n ros ros2 topic pub /cmd_vel a b', 'uv run --with python-can cansend can0 1#1', 'uv tool run --from a ssh h', "npx -c 'ssh h'", 'pnpm --filter x exec ssh h', 'sudo --chdir /x ssh h',
    'probe-rs run a.elf', 'espflash flash a.elf', 'cargo flash --chip x', 'cargo embed', 'stm32flash -w a.bin /dev/x', 'nrfutil device program', 'idf.py erase_flash', 'idf.py -p COM3 app-flash',
    'pio test', 'pio test -e uno', 'pio debug', 'pio run -t erase', 'python3 -m platformio run -t upload', 'west build -t flash', 'make flash', 'ninja -C build flash', 'cmake --build b --target flash',
    'isotpsend -s 1 -d 2 can0', 'python3 -m can.player -c can0 a.log', 'canplayer can0=vcan0 -I a.log', 'cat /dev/ttymxc1', 'echo 17 > /sys/class/gpio/export', 'find . -exec cat /dev/ttyUSB0 {} \\;',
    'pyocd flash -e chip fw.hex', 'pyocd load --erase chip a.bin', 'slcand -o -c -s6 ttyUSB0 vcan0', 'canplayer -I vcan0.log', 'time -f %e ssh h ls',
    'grep --color x /dev/ttyUSB0', 'jq -M . /dev/ttyUSB0', "set -a; P=/dev/ttyUSB0; set +a; bash -c 'cat $P'",
    'ansible-playbook -i hosts deploy.yml', 'ansible all -m ping', 'ssh h ls --help', 'sshpass -p x ssh h --version', 'cansend can0 1#1 --help', 'pipx run esptool write_flash 0 f', 'sudo ' * 3000 + 'ls',
)
REMOTE_ALLOWED = (
    'pytest tests/', 'git commit -m "Fix ssh key parsing"', 'gh pr create --title a --body "use ssh > telnet; ssh h"',
    'cd ssh && go build', 'cargo test ssh', 'command -v ssh', 'rsync -a dist/ public/ && curl http://localhost:3000',
    "cat > doc.md <<'E'\nssh host\nscp a b:c\nE", "git commit -F - <<E\nssh h: it's fixed\nE", 'rm -rf build && npm install',
    'cat docs/dev/serial.md', 'python3 scripts/ssh/run.py', "cat > t.py <<'E'\np='/dev/ttyUSB0'\nE", 'rg -n /dev/ttyUSB0 src/', 'npm run ssh',
    'git commit -m "$(cat <<\'E\'\nFix ssh h ls; it\'s (ok\nE\n)"', 'sed -i "s#/dev/ttyUSB0#/dev/x#" f.py', 'uv run pytest tests/ssh',
    'ip link set vcan0 up', 'ip -d link show can0', 'ip addr', 'ifconfig can0',
    'ros2 topic list', 'ros2 topic echo /odom', 'ros2 topic pub --help', 'ros2 param get /base max_speed', 'ros2 pkg create pub', 'rostopic echo /odom',
    'colcon build', 'pio run', 'pio test -e native', 'idf.py build', 'west build -b x', 'arduino-cli compile .', 'esptool.py elf2image a.elf',
    'openocd --version', 'rg "ros2 topic pub" src/', 'pip install esptool',
    'cansend vcan0 1#1', 'candump vcan0,0:0', 'cangen vcan1 -g 4', 'cansend --help', "rg --type py '/dev/ttyUSB0'", "find . -name '*.py' -exec grep -n '/dev/ttyUSB0' {} +", 'cat /dev/tty',
    'nrfutil device list', 'canplayer vcan0=can0 -I a.log', "rg --color never -g '*.py' /dev/ttyUSB0 src",
    'pio run -e upload_test', 'pio test --without-uploading --without-testing', 'pio test --list-tests', 'make test', 'make flash-docs', 'make -n flash', 'make -C flash test', 'probe-rs list', 'cargo test flash', 'uv run --with pytest pytest -k ssh',
    'ansible-playbook --syntax-check a.yml', 'ssh -G h',
)

# What reaches a device or another machine from inside a script, a ROS launch or a container. The scripts are never run.
DEVICE_FILES = {
    'real.py': "import can\nb=can.Bus('can0', interface='socketcan')\n",
    'piper.py': "from piper_sdk import C_PiperInterface\np=C_PiperInterface('can0')\np.ConnectPort()\n",
    'node.py': 'import rclpy\nrclpy.init()\n',
    'ok.py': "import json\nprint('ssh 192.168.0.10 /dev/ttyUSB0')\n",
    'up.sh': '#!/bin/bash\nip link set can0 up\n',
    'fine.sh': 'echo hi > out\npytest -q\n',
    'test_bus.py': "import can\nfrom unittest import mock\nb=can.Bus('vcan0')\n",
    'sim.sh': 'ros2 launch x gazebo.launch.py\n',
    'opt.py': "import argparse, can\nap=argparse.ArgumentParser()\nap.add_argument('--mock')\nap.add_argument('--backend')\nap.add_argument('--log')\nb=can.Bus('can0')\n",
    'virt.py': "import can\nb=can.Bus(interface='virtual')\n",
    'dev.py': "f=open('/dev/ttyUSB0','wb')\n",
    'sub.py': "import subprocess\nsubprocess.run(['ssh','h','ls'])\n",
    'setup.sh': 'IFACE="${1:-can0}"\nsudo ip link set "$IFACE" up type can bitrate 1000000\n',
    'go.sh': 'DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\npython3 "$DIR/real.py"\n',
    'tool': "#!/usr/bin/env python3\nimport can\ncan.Bus('can0')\n",
    'tests/bus_check.py': 'import can\nfrom unittest import mock\nb=can.Bus(mock.ANY)\n',
    'arm/move.py': "import can\ncan.Bus('can0')\n",
    'simnode.py': "import argparse, rclpy\nap=argparse.ArgumentParser()\nap.add_argument('--sim-arm')\nrclpy.init()\n",
    'selfcall.sh': 'bash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\nbash selfcall.sh\n',
    'vcan.sh': 'IF="${1:-vcan0}"\nip link set "$IF" up\n',
    'mesh.py': "import http.server\nM='package://arm/meshes/a.stl'\n",
}
PATHS_BLOCKED = (
    'ros2 run piper piper_ctrl_node',
    'ros2 launch piper start.launch.py',
    'ros2 bag play run.db3',
    'bash can_activate.sh can0 1000000',
    'python3 -c "import can; can.Bus(\'can0\', bustype=\'socketcan\')"',
    'python3 -c "from piper_sdk import *; C_PiperInterface(\'can0\').ConnectPort()"',
    'python3 -c "import requests; requests.post(\'http://192.168.0.10/move\')"',
    "python3 -c 'import paramiko; paramiko.SSHClient()'",
    "python3 - <<'E'\nimport can\ncan.Bus('can0')\nE",
    'python3 real.py',
    'python3 piper.py',
    './real.py',
    'python3 node.py',
    'bash up.sh',
    './up.sh',
    'python3 scripts/move_robot.py --port can0',
    'curl http://192.168.0.10/x',
    'curl -X POST 10.0.0.5:8080/go',
    'wget http://spot.local/',
    'nc 192.168.0.10 80',
    'echo x > /dev/tcp/192.168.0.10/80',
    'docker exec robot ros2 topic pub /cmd x y',
    'docker exec -it robot bash -c "ros2 topic pub /cmd x y"',
    'candump vcan0,can0',
    'canplayer can0=vcan0',
    'esptool.py write_flash 0x1000 settings',
    'ros2 topic pub /cmd x y --dry-run',
    'git clone ssh://u@10.0.0.5/r /tmp/r',
    'make upload',
    'ethercat download 0 1 2',
    'ssh u@h ls',
    'cansend can0 1#1',
    'bash sim.sh',
    'python3 real.py --no-mock',
    'ros2 param set a b c',
    'ip link set can0 up',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start.launch.py',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch x gazebo.launch.py sim:=false',
    'ros2 launch x gazebo.launch.py',
    'source /opt/ros/humble/setup.bash && ros2 launch piper start.launch.py',
    'ros2 run piper piper_single_ctrl --ros-args -p can_port:=can0',
    'ros2 run piper piper_single_ctrl -h',
    'ros2 bag play -s mcap run.mcap',
    'ros2 bag play run.db3 -p',
    'python3 simnode.py --sim-arm',
    'docker exec robot bash -c "rm -rf log; ros2 topic pub /cmd x y"',
    'docker exec robot bash -c "git pull && ros2 launch piper start.launch.py"',
    'python3 opt.py --log mock',
    'python3 opt.py --log sim_run1',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start.launch.py log_dir:=/tmp/sim/a',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start.launch.py namespace:=sim_1',
    'cd arm && bash -c "python3 move.py"; cd ..',
    'python3 -m piper_sdk.demo.V2.piper_ctrl_joint',
    'for i in 10 11; do curl -s http://192.168.0.$i/x; done',
    'nmap -p 22 192.168.0.0/24',
    'docker -H ssh://u@192.168.0.10 ps',
    'python3 real.py --mock',
    'python3 real.py --dry-run',
    'python3 opt.py --mock 0',
    'python3 opt.py --log /tmp/sim/a.csv',
    'SIM=1 python3 real.py',
    'python3 opt.py --mock --port can0',
    'python3 ~/project/real.py',
    'python3 $HOME/project/real.py',
    'nohup uv run python3 ~/project/real.py',
    'cd arm && python3 move.py',
    'cd ~/project/arm && python3 move.py',
    'cd arm; python3 move.py',
    'bash go.sh',
    'bash ~/project/go.sh',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start_single_piper_rviz.launch.py',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start.launch.py use_sim_time:=true',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch x gazebo.launch.py can_port:=can0',
    'bash setup.sh',
    'for c in can0 can1; do sudo ip link set $c up; done',
    'ip link set $IFACE up type can bitrate 1000000',
    'ip link set canL up',
    'git clone git@192.168.0.10:t/r.git /tmp/r',
    'git ls-remote git@10.0.0.5:r.git',
    'source can_activate.sh can0 1000000',
    '. ./up.sh',
    'python3 -m pkg.run --port can0',
    'python3 -m arm.move',
    'can_logger -c can0',
    'echo "import can; can.Bus(\'can0\')" | python3',
    'cat real.py | python3 -',
    'python3 < real.py',
    "tee x.py <<'E'\nimport can\ncan.Bus('can0')\nE\npython3 x.py",
    './tool',
    'python3 -c "import requests; P=1; requests.get(f\'http://192.168.0.10:{P}/x\')"',
    'curl "http://192.168.0.10:$PORT/x"',
    'curl robot:8080/move',
    'python3 dev.py',
    'python3 sub.py',
    'python3 -c "import os; os.system(\'cansend can0 1#1\')"',
    'python3 -c "import zmq; zmq.Context().socket(1).connect(\'tcp://192.168.0.10:5555\')"',
    'socat - TCP:robot:80',
    'docker exec web curl http://192.168.0.10/',
)
PATHS_ALLOWED = (
    'pytest -q',
    'canplayer vcan0=can0 -I a.log',
    'python3 opt.py --help',
    'python3 test_bus.py',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 bash sim.sh',
    'cansend vcan0 1#1',
    'candump vcan0',
    'python3 ok.py',
    'bash fine.sh',
    'python3 opt.py --mock',
    'python3 opt.py --backend mock',
    'curl http://localhost:3000',
    'curl https://api.github.com/x',
    'curl http://127.0.0.1:80',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch x gazebo.launch.py',
    'export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 && ros2 launch x gazebo.launch.py',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 python3 node.py',
    'ros2 topic list',
    'colcon build',
    'docker ps',
    'docker run --rm x pytest',
    'git clone https://github.com/x/y /tmp/y',
    'ros2 launch --show-args x y.launch.py',
    'python3 -c "import can; b=can.Bus(\'vcan0\')"',
    'esptool.py --help',
    'esptool.py elf2image a.elf',
    'ros2 topic pub --help',
    'grep -rn "can.Bus" src',
    'python3 -c "import piper_sdk; print(piper_sdk.__file__)"',
    'make test',
    'git fetch origin',
    'python3 -m unittest tests.t',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 python3 simnode.py --sim-arm',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch piper start.launch.py use_sim:=true',
    'bash selfcall.sh',
    'bash vcan.sh',
    'for c in vcan0 vcan1; do sudo ip link add dev $c type vcan; sudo ip link set up $c; done',
    'ip link set $VETH netns x',
    'python3 mesh.py',
    'curl -F "file=@a:1" http://localhost:3000',
    'http localhost:3000 X-Token:123',
    'ros2 bag play --help',
    'ros2 run --help',
    'git commit -m "me@192.168.0.10: note"',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch x gazebo.launch.py use_rviz:=false',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 launch x gazebo.launch.py gz_gui:=false',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 timeout 60 bash -c "source /opt/ros/humble/setup.bash && ros2 launch x gazebo.launch.py"',
    'docker run -e ROS_LOCALHOST_ONLY=1 -e ROS_DOMAIN_ID=77 ros:humble bash -c "source /opt/ros/humble/setup.bash && ros2 launch x gazebo.launch.py"',
    'docker run --env=ROS_LOCALHOST_ONLY=1 --env=ROS_DOMAIN_ID=5 ros:humble ros2 launch x gazebo.launch.py',
    'python3 virt.py',
    'python3 tests/bus_check.py',
    'docker compose exec app curl http://api:8000/health',
    'docker exec web curl http://db:5432',
    'curl http://host.docker.internal:3000',
    'ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77 ros2 bag play run.db3',
    'ros2 run xacro xacro robot.urdf.xacro',
    'curl -H "Host: x" -u a:1 http://localhost:80',
    'source /opt/ros/humble/setup.bash && colcon build',
    'python3 -m pytest tests',
    'python3 -m http.server 8000',
    'cd arm && ls',
    'ip link set vcan0 type vcan',
)


def _shell_call(command, agent='model-routing:reviewer', tool='Bash', **fields):
    return guard.evaluate({'tool_name': tool, 'agent_type': agent, 'agent_id': 'a1', 'cwd': '/home/u/project',
                           'tool_input': {'command': command}, **fields})


def _agent_call(agent, **tool_input):
    return guard.evaluate({'tool_name': 'Agent', 'tool_input': {'subagent_type': agent, **tool_input}})


class TestGuardHook(unittest.TestCase):
    def test_session_start_outputs_reminder(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            guard.main(['--session-start'])
        data = json.loads(buf.getvalue())
        self.assertEqual(data['hookSpecificOutput']['hookEventName'], 'SessionStart')
        self.assertIn('model-routing', data['hookSpecificOutput']['additionalContext'])

    def test_max_effort_asks_the_user(self):
        self.assertEqual(_agent_call('model-routing:reviewer', effort='max')[0], 'ask')
        self.assertEqual(_agent_call('model-routing:reviewer', effort='xhigh'), (None, None))

    def test_blocks_mode_mismatch_and_nudges_missing_check(self):
        for agent, prompt, want in (
            ('architect', 'Goal: review\nMode: review (no edits)', 'deny'),
            ('writer', 'Mode: review', 'deny'),
            ('vision', 'Mode: review', None),    # it critiques visual output
            ('implementer', 'Goal: x\nRun: make', None),
            ('implementer', 'Goal: x, then vitest', None),
            ('implementer', 'Goal: make the title red', 'context'),
            ('scout', 'Goal: edit file\nMode: implement', 'deny'),
            ('reviewer', 'Mode: review\nThe template says:\nMode: implement', None),    # the first one counts
            ('implementer', 'Goal: fix bug in foo.py', 'context'),
            ('implementer', 'Goal: fix bug\nChecks: pytest tests/', None),
        ):
            self.assertEqual(_agent_call('model-routing:' + agent, prompt=prompt)[0], want, prompt)

    def test_leaves_other_agents_alone(self):
        for agent in ('reviewer', 'architect', 'my-deployer', 'general-purpose', 'other-plugin:reviewer', '', None):
            self.assertEqual(_agent_call(agent, prompt='Mode: review\nMode: implement', effort='max'), (None, None), agent)
            for command in ('ssh prod uptime', 'echo x > notes.md', 'npm install'):
                self.assertEqual(_shell_call(command, agent), (None, None), agent)
        # The main session, also as `claude --agent model-routing:reviewer`, which sets agent_type but no agent_id
        self.assertEqual(_shell_call('ssh h ls', agent_id=None), (None, None))

    def test_agents_start_only_agents_the_guard_watches(self):
        inside = {'tool_name': 'Agent', 'agent_type': 'model-routing:architect', 'agent_id': 'a1'}
        for target in ('general-purpose', 'implementer', 'other-plugin:reviewer', None):
            self.assertEqual(guard.evaluate({**inside, 'tool_input': {'subagent_type': target}})[0], 'deny', target)
        call = {'tool_input': {'subagent_type': 'model-routing:scout'}}
        self.assertEqual(guard.evaluate({**inside, **call}), (None, None))
        call = {'tool_input': {'subagent_type': 'general-purpose'}}
        for who in ({'agent_id': None}, {'agent_type': 'my-agent'}):    # the main session, someone else's agent
            self.assertEqual(guard.evaluate({**inside, **who, **call}), (None, None), who)
        with mock.patch.dict(os.environ, MODEL_ROUTING_GUARD='all'):    # then it watches every agent
            self.assertEqual(guard.evaluate({**inside, **call}), (None, None))

    def test_off_switch(self):
        with mock.patch.dict(os.environ, MODEL_ROUTING_GUARD='off'):
            self.assertEqual(_shell_call('ssh h ls'), (None, None))
            self.assertEqual(_agent_call('model-routing:reviewer', effort='max'), (None, None))

    def test_all_covers_every_subagent(self):
        with mock.patch.dict(os.environ, MODEL_ROUTING_GUARD='all'):
            for agent in ('reviewer', 'model-routing:reviewer'):
                self.assertEqual(_shell_call('rm -rf src', agent)[0], 'deny', agent)
                self.assertEqual(_agent_call(agent, effort='max')[0], 'ask', agent)
            for agent in ('my-agent', 'general-purpose', 'other-plugin:reviewer', None):
                self.assertEqual(_shell_call('ssh h ls', agent)[0], 'deny', agent)
                self.assertEqual(_shell_call('rm -rf src', agent), (None, None), agent)
            self.assertEqual(_agent_call('architect', prompt='Mode: review')[0], 'deny')
            for agent in ('reviewer', None):    # the main session
                self.assertEqual(_shell_call('ssh h ls', agent, agent_id=None), (None, None))

    def test_remote_and_device_rules(self):
        for agent in ('model-routing:implementer-hard', 'model-routing:vision', 'model-routing:reviewer'):
            for cmd in REMOTE_BLOCKED:
                self.assertEqual(_shell_call(cmd, agent)[0], 'deny', cmd)
        for cmd in REMOTE_ALLOWED + ('sed -i s/a/b/ foo.py', 'git push', 'npm install'):
            self.assertEqual(_shell_call(cmd, 'model-routing:implementer-hard'), (None, None), cmd)

    def test_paths_to_devices_and_other_machines(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, HOME=home, USERPROFILE=home):
            project = os.path.join(home, 'project')
            for name, text in DEVICE_FILES.items():
                path = os.path.join(project, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(text)
            for agent in ('model-routing:implementer-hard', 'model-routing:reviewer'):
                for cmd in PATHS_BLOCKED:
                    self.assertEqual(_shell_call(cmd, agent, cwd=project)[0], 'deny', (agent, cmd))
            for cmd in PATHS_ALLOWED:
                self.assertEqual(_shell_call(cmd, 'model-routing:implementer-hard', cwd=project), (None, None), cmd)
            self.assertEqual(_shell_call('python3 real.py', 'other', cwd=project), (None, None))

    def test_read_only_agents_neither_edit_in_place_nor_clone_into_the_project(self):
        for cmd in ('gawk -i inplace 1 a.py', 'git clone https://x/y ref', 'gh repo clone x/y'):
            self.assertEqual(_shell_call(cmd)[0], 'deny', cmd)
        for cmd in ('gawk 1 a.py', 'git clone https://x/y /tmp/ref', 'gh repo clone x/y /tmp/ref'):
            self.assertEqual(_shell_call(cmd), (None, None), cmd)

    def test_pages_on_the_local_network(self):
        batch = {'actions': [{'name': 'navigate', 'input': {'url': 'http://10.0.0.2'}}]}
        for tool, given, agent, want in (
            ('WebFetch', {'url': 'http://192.168.0.10/a'}, 'model-routing:vision', 'deny'),
            ('mcp__Claude_Browser__browser_batch', batch, 'model-routing:vision', 'deny'),
            ('WebFetch', {'url': 'https://example.com'}, 'model-routing:vision', None),
            ('mcp__Claude_Browser__navigate', {'url': 'localhost:3000'}, 'model-routing:vision', None),
            ('WebFetch', {'url': 'http://192.168.0.10/a'}, 'my-agent', None),
        ):
            payload = {'tool_name': tool, 'agent_type': agent, 'agent_id': 'a1', 'tool_input': given}
            self.assertEqual(guard.evaluate(payload)[0], want, payload)
        self.assertEqual(guard.evaluate({'tool_name': 'WebFetch', 'tool_input': {'url': 'http://192.168.0.10'}}), (None, None))

    def test_a_call_it_cannot_check_stops_only_covered_agents(self):
        def run(text, **env):
            out = io.StringIO()
            with mock.patch.object(sys, 'stdin', mock.Mock(buffer=io.BytesIO(text.encode()))), mock.patch.dict(os.environ, env), \
                    contextlib.redirect_stdout(out):
                guard.main([])
            return json.loads(out.getvalue())['hookSpecificOutput']['permissionDecision'] if out.getvalue() else None
        ours, other = ('{"agent_id":"1","agent_type":"%s","tool_name":"Bash","tool_input":{"command":"ls"}}' % name for name in ('model-routing:vision', 'mine'))
        main_session = '{"tool_name":"Bash","tool_input":{"command":"ls"}}'
        self.assertIsNone(run(ours))
        for broken in (False, True):
            with mock.patch.object(guard, 'evaluate', side_effect=RuntimeError) if broken else contextlib.nullcontext():
                cut = (lambda text: text) if broken else (lambda text: text[:-1])
                self.assertEqual(run(cut(ours)), 'deny')
                self.assertIsNone(run(cut(ours), MODEL_ROUTING_GUARD='off'))
                self.assertIsNone(run(cut(other)))
                self.assertEqual(run(cut(other), MODEL_ROUTING_GUARD='all'), 'deny')
                self.assertIsNone(run(cut(main_session), MODEL_ROUTING_GUARD='all'))

    def test_guard_covers_every_shell_tool(self):
        for tool in guard.SHELL_TOOLS:
            self.assertEqual(_shell_call('ssh user@robot ls', 'model-routing:vision', tool)[0], 'deny', tool)
        self.assertEqual(_shell_call('& C:\\Windows\\System32\\OpenSSH\\ssh.exe h', 'model-routing:vision', 'PowerShell')[0], 'deny')
        with open(os.path.join(CLAUDE_DIR, 'hooks', 'hooks.json'), encoding='utf-8') as f:
            hooks = json.load(f)['hooks']
        self.assertEqual(set(hooks['PreToolUse'][0]['matcher'].split('|')), guard.SHELL_TOOLS | guard.URL_TOOLS | {'Agent'})
        for event in hooks.values():  # without python3 every tool call must still go ahead
            self.assertEqual([h['onFailure'] for m in event for h in m['hooks']], ['continue'])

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

    def test_reviewers_read_but_do_not_change(self):
        for cmd in BLOCKED:
            self.assertEqual(_shell_call(cmd)[0], 'deny', cmd)
        for cmd in ALLOWED:
            self.assertEqual(_shell_call(cmd), (None, None), cmd)

    def test_project_inside_the_temp_folder_is_not_temp(self):
        here = {'cwd': '/tmp/work/project', 'scratchpad_dir': '/tmp/work/project/.scratch'}
        for cmd in ('rm -rf /tmp/work/project/src', 'rm -rf /tmp/work', 'echo x > /tmp/work/project/a'):
            self.assertEqual(_shell_call(cmd, **here)[0], 'deny', cmd)
        self.assertEqual(_shell_call('rm -rf /tmp/work/project', cwd='/private/tmp/work/project')[0], 'deny')     # macOS
        for cmd in ('echo x > /tmp/other', 'echo x > /tmp/work/project/.scratch/a'):
            self.assertEqual(_shell_call(cmd, **here), (None, None), cmd)

    @unittest.skipUnless(shutil.which('git') and os.path.isdir('/tmp'), 'needs git')
    def test_worktrees_and_their_copies_keep_the_project_state(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            def git(*args):
                subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True, capture_output=True)
            repo, tree, copy = (os.path.join(tmp, name) for name in ('repo', 'tree', 'copy'))
            git('init', '-q', repo)
            git('-C', repo, 'commit', '-q', '--allow-empty', '-m', 'x')
            git('-C', repo, 'worktree', 'add', '--detach', tree)
            os.mkdir(os.path.join(tree, 'sub'))
            shutil.copytree(tree, copy)
            here = {'cwd': repo}
            for cmd in ('branch -D main', 'stash drop', 'commit -m x', 'checkout -b new', 'reset --hard HEAD~1'):
                self.assertEqual(_shell_call(f'cd {tree}/sub && git {cmd}', **here)[0], 'deny', cmd)
                self.assertEqual(_shell_call(f'git -C {tree} {cmd}', **here)[0], 'deny', cmd)
            self.assertEqual(_shell_call(f'cd {tree} && git checkout HEAD~1 && git restore . && git reset --hard', **here), (None, None))
            # A copied worktree still points at the original's HEAD and index
            for cmd in ('git checkout main', 'git add -A', 'git reset --hard'):
                self.assertEqual(_shell_call(f'cd {copy} && {cmd}', **here)[0], 'deny', cmd)
                self.assertEqual(_shell_call(f'D=$(mktemp -d) && cp -r . "$D" && cd "$D" && {cmd}', cwd=tree)[0], 'deny', cmd)
            self.assertIn('git clone -q . "$D"', _shell_call('git stash', cwd=tree)[1])
            self.assertEqual(_shell_call('D=$(mktemp -d) && git clone -q . "$D" && cd "$D" && git reset --hard HEAD~1', cwd=tree), (None, None))

    @unittest.skipUnless(os.path.isdir('/tmp'), 'needs /tmp')
    def test_a_second_run_finds_the_folders_of_the_first(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as there:
            # clone and mkdir fail then, the && chain ends in the project, and the next line still runs
            for make in (f'git clone -q . {there}', f'git clone -q . {there} --depth 1', f'mkdir {there}', f'git worktree add {there} HEAD'):
                for start in ('', 'set -e\n'):
                    self.assertEqual(_shell_call(f'{start}{make} && cd {there}\ngit reset --hard')[0], 'deny', make)
                self.assertEqual(_shell_call(f'{make}; cd {there}\nrm -rf build'), (None, None), make)
            self.assertIn('join every step', _shell_call(f'mkdir {there} && cd {there}\nrm -rf build')[1])
            self.assertEqual(_shell_call(f'mkdir -p {there} && cd {there}\nrm -rf build'), (None, None))
            for remove in (f'rm -rf {there}', f'git worktree remove {there}'):
                self.assertEqual(_shell_call(f'{remove}\ncd {there}\nrm -rf build')[0], 'deny', remove)
            # what a copied pip or activate names decides where it installs
            bin_ = os.path.join(there, 'v', 'bin')
            os.makedirs(bin_)
            for home, want in ((there, None), ('/home/u/project', 'deny')):
                for name, text in (('pip', f'#!{home}/v/bin/python\n'), ('activate', f'VIRTUAL_ENV="{home}/v"\n')):
                    with open(os.path.join(bin_, name), 'w', encoding='utf-8') as f:
                        f.write(text)
                for cmd in (f'{bin_}/pip install x', f'. {bin_}/activate && pip install x', f'. {bin_}/activate && uv pip install x'):
                    self.assertEqual(_shell_call(cmd)[0], want, (home, cmd))

    @unittest.skipUnless(os.name == 'posix' and os.path.isdir('/tmp'), 'needs links')
    def test_links_on_disk_are_followed(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp, tempfile.TemporaryDirectory(dir=os.path.expanduser('~')) as project:
            link, inner, python = (os.path.join(tmp, name) for name in ('link', 'inner', 'python'))
            os.mkdir(os.path.join(tmp, 'real'))
            os.symlink(project, link)
            os.symlink(os.path.join(tmp, 'real'), inner)
            os.symlink(sys.executable, python)
            for cmd in (f'rm -rf {link}/src', f'echo x > {link}/f', f'git -C {link} commit -m x', f'cd {link} && rm -rf src', f'cp a {link}',
                        f'chmod 600 {link}', f'touch {link}/../f', f'find {link}/ -delete'):
                self.assertEqual(_shell_call(cmd, cwd=project)[0], 'deny', cmd)
            for cmd in (f'rm {link}', f'rm -rf {inner}/x', f'echo x > {inner}/f', f'{python} -m pip install x', f'uv pip install --python {python} x'):
                self.assertEqual(_shell_call(cmd, cwd=project), (None, None), cmd)

    def test_any_input_is_answered(self):
        pieces = ('ssh h', 'rm x', '"', "'", '`', '$(', '(', ')', '((', '))', '${', '}', '<<E', '\nE\n', '\n', ';', '|', '&&',
                  '>', '<(', '[[', ']]', '#', '\\', '$', 'a=', 'case x in', ' ', '한')
        rng = random.Random(1)
        for _ in range(3000):
            _shell_call(''.join(rng.choice(pieces) for _ in range(rng.randint(1, 25))))
        for piece in ('$(', '"$(', '(', '`', "'"):
            _shell_call(piece * 3001)
        started = time.perf_counter()
        _shell_call('x' * 1000000)
        _shell_call('parallel echo ::: ' + 'name ' * 5000)
        for nested in ('tmux ', 'env A=1 tmux ', 'find . -exec '):
            _shell_call(nested * 40 + 'ls')
        self.assertLess(time.perf_counter() - started, 5)   # about 0.1 s; it was 27 s

    def test_reads_utf8_whatever_the_locale(self):
        call = {'tool_name': 'Bash', 'agent_type': 'model-routing:reviewer', 'agent_id': 'a', 'tool_input': {'command': 'echo "한글 “x”" > f'}}
        run = subprocess.run([sys.executable, '-I', os.path.join(CLAUDE_DIR, 'hooks', 'guard.py')], capture_output=True,
                             input=json.dumps(call, ensure_ascii=False).encode('utf-8'), env={**os.environ, 'PYTHONIOENCODING': 'ascii', 'LC_ALL': 'C'})
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')


if __name__ == '__main__':
    unittest.main()
