#!/usr/bin/env python3
"""Tests for the Codex installer and usage script."""
import contextlib, datetime, glob, importlib.util, io, json, os, re, shutil, sqlite3, subprocess, tempfile, unittest
from unittest import mock

CODEX_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'codex')
ROLES = sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(CODEX_DIR, 'agents', '*.toml')))

spec = importlib.util.spec_from_file_location('codex_usage', os.path.join(CODEX_DIR, 'scripts', 'usage.py'))
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


def _read(*path):
    with open(os.path.join(*path), encoding='utf-8') as f:
        return f.read()


def _write(text, *path):
    os.makedirs(os.path.dirname(os.path.join(*path)), exist_ok=True)
    with open(os.path.join(*path), 'w', encoding='utf-8') as f:
        f.write(text)


@unittest.skipUnless(shutil.which('sh'), 'needs a POSIX shell')
class TestInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='codex home ')
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name

    def install(self, *args, code=0):
        run = subprocess.run(['sh', os.path.join(CODEX_DIR, 'install.sh'), *args], capture_output=True, text=True,
                             env={**os.environ, 'CODEX_HOME': self.home, 'CDPATH': CODEX_DIR})
        self.assertEqual(run.returncode, code, run.stderr)
        return run.stdout

    def test_fresh_install_prints_every_table_once(self):
        out = self.install()
        self.assertEqual(sorted(re.findall(r'^\[agents\.(.+)\]$', out, re.M)), ROLES)
        self.assertEqual(out.count('\n[agents]\n'), 1)
        for role in ROLES:
            self.assertEqual(_read(self.home, 'agents', role + '.toml'), _read(CODEX_DIR, 'agents', role + '.toml'))
        _write(out[out.index('\n[agents]\n'):], self.home, 'config.toml')
        self.assertIn('nothing to change', self.install())

    def test_own_roles_and_settings_are_left_alone(self):
        config = '[agents]\nmax_threads = 9\n\n[agents.db-expert]\ndescription = "mine"\n\n[agents.implementer-xhigh]\nx = 1\n\n[agents."scout"]\ndescription = "old"\n'
        _write(config, self.home, 'config.toml')
        _write('mine', self.home, 'agents', 'db-expert.toml')
        _write('old', self.home, 'agents', 'implementer-xhigh.toml')
        out = self.install()
        self.assertNotIn('db-expert', out)
        self.assertNotIn('\n[agents]\n', out)      # a second [agents] header would stop Codex from starting
        self.assertNotIn('max_threads', out)
        self.assertIn('- Remove: [agents.implementer-xhigh]\n', out)
        self.assertRegex(out, r'- Replace .*: scout\n')
        self.assertIn(os.path.join('agents', 'implementer-xhigh.toml'), out)
        self.assertEqual(_read(self.home, 'config.toml'), config)

    def test_role_table_without_agents_table(self):
        _write('[agents.reviewer]\ndescription = "old"\n', self.home, 'config.toml')
        out = self.install()
        self.assertRegex(out, r'- Replace .*: reviewer\n')
        self.assertEqual(out.count('\n[agents]\n'), 1)

    def test_agents_set_on_one_line(self):
        for line, note in (('agents.max_threads = 3', False), ('agents = { max_threads = 3 }', True), ('agents.scout.description = "x"', True)):
            _write(line + '\n[profiles.x]\nagents = "no"\n', self.home, 'config.toml')
            out = self.install()
            self.assertNotIn('\n[agents]\n', out, line)
            self.assertEqual('First rewrite' in out, note, line)
        _write('agents.max_depth = 1\n', self.home, 'config.toml')
        self.assertIn('set agents.max_threads = 5', self.install())

    def test_comments_do_not_count_as_changes(self):
        out = self.install()
        _write(out[out.index('\n[agents]\n'):].rstrip() + '\n\n# my settings\n[profiles.x]\n', self.home, 'config.toml')
        self.assertIn('nothing to change', self.install())

    def test_force_keeps_a_backup(self):
        _write('edited', self.home, 'agents', 'scout.toml')
        self.assertIn('kept existing', self.install())
        self.assertEqual(_read(self.home, 'agents', 'scout.toml'), 'edited')
        self.install('--force')
        self.assertEqual(_read(self.home, 'agents', 'scout.toml'), _read(CODEX_DIR, 'agents', 'scout.toml'))
        backup, = glob.glob(os.path.join(glob.escape(self.home), 'agents', '*.bak-*'))
        self.assertEqual(_read(backup), 'edited')

    def test_other_options_install_nothing(self):
        self.install('--froce', code=2)
        self.assertIn('--force', self.install('--help'))
        self.assertEqual(os.listdir(self.home), [])

    def test_retired_roles_are_not_shipped(self):
        retired = re.search(r'^retired="(.*?)"', _read(CODEX_DIR, 'install.sh'), re.M).group(1).split()
        self.assertFalse(set(retired) & set(ROLES))


class TestUsage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name

    def run_usage(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            usage.main([*args, '--home', self.home])
        return buf.getvalue()

    def test_runs_split_at_the_cutoff(self):
        db = sqlite3.connect(os.path.join(self.home, 'state_5.sqlite'))
        db.execute('create table threads (id, created_at, agent_role, model, reasoning_effort, tokens_used)')
        db.execute('create table thread_spawn_edges (child_thread_id)')
        for i, (day, role, tokens) in enumerate(((1, 'scout', 100), (5, 'scout', 300), (5, 'reviewer', 100))):
            at = datetime.datetime(2026, 12, day, 12, tzinfo=datetime.timezone.utc).timestamp()
            db.execute('insert into threads values (?, ?, ?, ?, ?, ?)', (i, int(at), role, 'gpt-6.1-terra', 'low', tokens))
            db.execute('insert into thread_spawn_edges values (?)', (i,))
        db.commit()
        db.close()
        out = self.run_usage('2026-12-01', '2026-12-03')
        for want in ('100 tok 100.0%  scout', '300 tok  75.0%  scout', '100 tok  25.0%  reviewer'):  # per section
            self.assertIn(want, out)
        self.assertLess(out.index('== before'), out.index('== after'))
        self.assertIn('no subagent runs', self.run_usage('2026-12-09'))

    def test_tokens_names_models_without_a_price(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        info = lambda total: {'total_token_usage': {'total_tokens': total}, 'last_token_usage': {'input_tokens': 1000, 'output_tokens': 10}}
        lines = [{'type': 'session_meta', 'payload': {'id': 's1'}}, ['not an object'],
                 {'type': 'turn_context', 'payload': {'model': 'gpt-9-new'}},
                 {'type': 'event_msg', 'timestamp': now, 'payload': {'type': 'token_count', 'info': info(1)}},
                 {'type': 'event_msg', 'timestamp': now, 'payload': {'type': 'token_count', 'info': info(1)}}]  # repeated
        _write(''.join(json.dumps(x) + '\n' for x in lines), self.home, 'sessions', 'rollout-1.jsonl')
        self.assertIn('WARNING: 1 calls on unpriced models counted as $0: gpt-9-new (1)', self.run_usage('--tokens', '7'))

    def test_compressed_rollouts_are_read_or_named(self):
        _write('', self.home, 'sessions', 'rollout-1.jsonl.zst')
        with mock.patch.object(usage.shutil, 'which', return_value=None):
            self.assertIn('skipped 1 compressed', self.run_usage('--tokens', '7'))
        if shutil.which('zstd'):
            now = datetime.datetime.now(datetime.timezone.utc).isoformat()
            _write(json.dumps({'type': 'event_msg', 'timestamp': now, 'payload': {'type': 'token_count', 'info': {
                'total_token_usage': {'total_tokens': 5}, 'last_token_usage': {'input_tokens': 5}}}}), self.home, 'sessions', 'rollout-2.jsonl')
            subprocess.run(['zstd', '-q', '--rm', os.path.join(self.home, 'sessions', 'rollout-2.jsonl')], check=True)
            self.assertRegex(self.run_usage('--tokens', '7'), r'main +1 ')

    def test_bad_arguments_stop(self):
        for args in (['11/01/2026'], ['yesterday'], ['2026-12-01', 'soon'], ['--token', '7'], ['--tokens', 'abc'], ['--tokens', '0'], ['--tokens', '7', 'x'],
                     ['2026-12-01', '2026-12-02', 'x'], []):
            with self.assertRaises(SystemExit, msg=args):
                self.run_usage(*args)


if __name__ == '__main__':
    unittest.main()
