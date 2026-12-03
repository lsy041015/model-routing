#!/usr/bin/env python3
"""Count Codex subagent runs by role, model and effort.

Usage: python3 -I codex/scripts/usage.py SINCE_ISO [CUTOFF_ISO] [--home DIR]
       python3 -I codex/scripts/usage.py --tokens [DAYS=7] [--home DIR]
  --home    Codex home (default $CODEX_HOME or ~/.codex)
  --tokens  where the tokens went in the last DAYS, per role (main session included);
            read from the per-call token_count events in the rollout files
Reads the newest state_<n>.sqlite: every thread that is the child of a
thread_spawn_edges row is one spawned subagent, with its agent_role, model,
reasoning_effort and tokens_used (input + output, as Codex records it).
Codex before the state DB kept this only in rollout files; those are read as a
fallback when no state DB exists.
"""
import collections, datetime, glob, json, os, re, sqlite3, sys

if '--home' in sys.argv and (sys.argv.index('--home') + 1 >= len(sys.argv) or sys.argv[sys.argv.index('--home') + 1].startswith('--')):
    sys.exit('--home needs a folder, e.g. --home ~/.codex')
HOME = sys.argv[sys.argv.index('--home') + 1] if '--home' in sys.argv else \
    os.environ.get('CODEX_HOME', os.path.expanduser('~/.codex'))
DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'gpt_rows.json')
STANDARD = 'implementer'  # the Standard-tier role; zero runs means Standard work lands on main or a bigger model


def tokens(days):
    """Per role: calls, input-side tokens, share, average context, calls over 200K, output, est. API cost."""
    cut = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%S')
    price = {v['model']: (v['price_in'], v['price_out']) for v in json.load(open(DB))['models'].values()
             if v.get('price_in') is not None}
    agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0.0])  # calls, input-side, output, >200K, $
    sess = collections.Counter()
    files = glob.glob(os.path.join(HOME, 'sessions', '**', 'rollout-*.jsonl'), recursive=True) + \
        glob.glob(os.path.join(HOME, 'archived_sessions', '**', 'rollout-*.jsonl'), recursive=True)
    for f in files:
        if os.path.getmtime(f) < time_cut(days):
            continue
        role, sid, model, last_total = 'main', os.path.basename(f), None, None
        for line in open(f, errors='ignore'):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p = d.get('payload') or {}
            if d.get('type') == 'session_meta':
                sid = p.get('session_id') or p.get('id') or sid  # subagents share the parent's session_id
                if p.get('agent_role'):
                    role = p['agent_role']
            elif d.get('type') == 'turn_context':
                model = p.get('model') or model
            elif d.get('type') == 'event_msg' and p.get('type') == 'token_count' and p.get('info'):
                total = (p['info'].get('total_token_usage') or {}).get('total_tokens') or 0
                if total == last_total or (d.get('timestamp') or '')[:19] < cut:
                    last_total = total  # repeated events (rate-limit updates) carry the same totals
                    continue
                last_total = total
                u = p['info'].get('last_token_usage') or {}
                i, c, o = (u.get(k) or 0 for k in ('input_tokens', 'cached_input_tokens', 'output_tokens'))
                pi, po = price.get((model or '').replace('.', '-'), (0, 0))
                a = agg[role]
                a[0] += 1; a[1] += i; a[2] += o; a[3] += i > 200000
                a[4] += ((i - c) * pi + c * 0.1 * pi + o * po) / 1e6  # shortcut: cached input at 0.1x list price, no Codex costs table to cite; add per-model rates when one exists
                sess[sid] += i
    if not agg:
        print(f'no token_count events in the last {days} days under {HOME}')
        return
    tot = sum(a[1] for a in agg.values()) or 1
    print(f'last {days} days: input-side {tot / 1e6:.1f}M tokens, est. API cost ${sum(a[4] for a in agg.values()):.2f}')
    print(f"{'role':20} calls  input-M share avg-ctx-K >200K  out-M  est-$")
    for k, a in sorted(agg.items(), key=lambda kv: -kv[1][1]):
        print(f'{k:20} {a[0]:5} {a[1] / 1e6:8.1f} {100 * a[1] / tot:4.0f}% {a[1] / a[0] / 1e3:9.0f} '
              f'{a[3]:5} {a[2] / 1e6:6.2f} {a[4]:7.2f}')
    sid, n = sess.most_common(1)[0]
    print(f'heaviest session {sid[:8]} (main + its subagents): {100 * n / tot:.0f}% of input-side tokens')
    if n > 0.5 * tot:
        print('WARNING: one session holds over half the tokens - hand it off and start a fresh session')
    if STANDARD not in agg:
        print(f'WARNING: no {STANDARD} (Standard tier) runs - Standard work is going to main or to a bigger model')


def time_cut(days):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).timestamp()


if '--tokens' in sys.argv:
    i = sys.argv.index('--tokens') + 1
    tokens(int(sys.argv[i]) if i < len(sys.argv) and sys.argv[i].isdigit() else 7)
    sys.exit()

args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith('--') and sys.argv[i - 1] != '--home']
if not args:
    sys.exit(__doc__)
SINCE, CUT = args[0], (args[1] if len(args) > 1 else None)


def iso(epoch):
    return datetime.datetime.fromtimestamp(int(epoch), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def from_db(path):
    db = sqlite3.connect('file:%s?mode=ro' % path, uri=True)
    try:
        rows = db.execute(
            'select t.created_at, t.agent_role, t.model, t.reasoning_effort, t.tokens_used '
            'from threads t join thread_spawn_edges e on e.child_thread_id = t.id').fetchall()
    except sqlite3.DatabaseError as e:  # missing tables, or not a Codex state DB at all
        sys.exit(f'{path}: not a readable Codex state DB ({e}); expected tables threads and thread_spawn_edges')
    return [(iso(c), r or '?', m or '?', e or '?', tok or 0) for c, r, m, e, tok in rows]


def from_rollouts(root):
    out = []
    for f in glob.glob(os.path.join(root, '**', 'rollout-*.jsonl'), recursive=True):
        start = role = model = effort = None
        tokens = 0
        for i, line in enumerate(open(f, errors='ignore')):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p = d.get('payload') or {}
            if i == 0:
                src = p.get('source') if isinstance(p.get('source'), dict) else {}
                spawn = (src.get('subagent') or {}).get('thread_spawn') if isinstance(src.get('subagent'), dict) else None
                if not spawn:
                    break
                start, role = p.get('timestamp') or d.get('timestamp'), spawn.get('agent_role')
            elif d.get('type') == 'turn_context' and model is None:
                model, effort = p.get('model'), p.get('effort')
            elif d.get('type') == 'event_msg' and p.get('type') == 'token_count':
                tokens = ((p.get('info') or {}).get('total_token_usage') or {}).get('total_tokens') or tokens  # null: keep the last total
        if start:
            out.append((start, role or '?', model or '?', effort or '?', tokens))
    return out


dbs = sorted(glob.glob(os.path.join(HOME, 'state_*.sqlite')),
             key=lambda p: int(re.search(r'state_(\d+)', p).group(1)))
records = from_db(dbs[-1]) if dbs else from_rollouts(os.path.join(HOME, 'sessions'))
runs, tok = collections.Counter(), collections.Counter()
for start, role, model, effort, tokens in records:
    if start < SINCE:
        continue
    key = ('' if not CUT else ('after' if start >= CUT else 'before'), role, model, effort)
    runs[key] += 1
    tok[key] += tokens

print('source:', os.path.basename(dbs[-1]) if dbs else 'rollout files')
if not runs:
    print('no subagent runs since', SINCE)
total = sum(tok.values()) or 1
for side in sorted({k[0] for k in runs}):
    keys = [k for k in runs if k[0] == side]
    print(f"== {side or 'all'} since {SINCE}: {sum(runs[k] for k in keys)} runs, {sum(tok[k] for k in keys)} tokens")
    for k in sorted(keys, key=lambda k: -tok[k]):
        print(f'  {runs[k]:4} runs {tok[k]:>11} tok {100 * tok[k] / total:5.1f}%  {k[1]}  {k[2]}  {k[3]}')
