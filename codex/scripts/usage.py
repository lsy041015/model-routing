#!/usr/bin/env python3
"""Count Codex subagent runs by role, model and effort.

Usage: python3 -I codex/scripts/usage.py SINCE_ISO [CUTOFF_ISO] [--home DIR]
       python3 -I codex/scripts/usage.py --tokens [DAYS=7] [--home DIR]
  SINCE     only runs that started at or after this time, UTC (e.g. 2026-11-18)
  CUTOFF    optional: split the counts into before/after (e.g. a rule change)
  --home    Codex home (default $CODEX_HOME or ~/.codex)
  --tokens  where the tokens went in the last DAYS, per role (main session included);
            read from the per-call token_count events in the rollout files
            (older ones are compressed; reading those needs the `zstd` command)
Reads the newest state_<n>.sqlite: every thread that is the child of a
thread_spawn_edges row is one spawned subagent, with its agent_role, model,
reasoning_effort and tokens_used (input + output, as Codex records it).
Codex before the state DB kept this only in rollout files; those are read as a
fallback when no state DB exists.
"""
import collections, datetime, glob, json, os, re, shutil, sqlite3, subprocess, sys

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'gpt_rows.json')
STANDARD = 'implementer'  # the Standard-tier role; zero runs means Standard work lands on main or a bigger model
UTC = datetime.timezone.utc


def parse_ts(s):
    """Parse an ISO-8601 timestamp to a UTC-aware datetime, or None on failure."""
    try:
        dt = datetime.datetime.fromisoformat(re.sub(r'Z$', '+00:00', s.strip()))
    except (AttributeError, ValueError):
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def rollouts(*folders):
    """Every rollout file under the folders; compressed ones only when they can be read."""
    files = [p for d in folders for p in glob.glob(os.path.join(glob.escape(d), '**', 'rollout-*.jsonl*'), recursive=True)
             if p.endswith(('.jsonl', '.jsonl.zst'))]
    if shutil.which('zstd'):
        return files
    plain = [p for p in files if not p.endswith('.zst')]
    if len(plain) < len(files):
        print(f'WARNING: skipped {len(files) - len(plain)} compressed rollout files; install zstd to include them')
    return plain


def events(path):
    """(event, its payload) for every readable line of a rollout file."""
    if path.endswith('.zst'):
        lines = subprocess.run(['zstd', '-dcq', path], stdout=subprocess.PIPE).stdout.decode('utf-8', 'ignore').splitlines()
    else:
        with open(path, encoding='utf-8', errors='ignore') as f:
            lines = f.readlines()
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            yield d, d['payload'] if isinstance(d.get('payload'), dict) else {}


def tokens(days, home, db_path=DB):
    """Per role: calls, input-side tokens, share, average context, calls over 200K, output, est. API cost."""
    cut = datetime.datetime.now(UTC) - datetime.timedelta(days=days)
    with open(db_path, encoding='utf-8') as f:
        price = {v['model']: (v['price_in'], v['price_out']) for v in json.load(f)['models'].values()
                 if v.get('price_in') is not None}
    agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0.0])  # calls, input-side, output, >200K, $
    sess, unpriced = collections.Counter(), collections.Counter()
    for path in rollouts(os.path.join(home, 'sessions'), os.path.join(home, 'archived_sessions')):
        if os.path.getmtime(path) < cut.timestamp():
            continue
        role, sid, model, last_total = 'main', os.path.basename(path), None, None
        for d, p in events(path):
            if d.get('type') == 'session_meta':
                sid = p.get('session_id') or p.get('id') or sid  # subagents share the parent's session_id
                role = p.get('agent_role') or role
            elif d.get('type') == 'turn_context':
                model = p.get('model') or model
            elif d.get('type') == 'event_msg' and p.get('type') == 'token_count' and p.get('info'):
                total = (p['info'].get('total_token_usage') or {}).get('total_tokens') or 0
                repeated, last_total = total == last_total, total  # rate-limit updates carry the same totals
                when = parse_ts(d.get('timestamp'))
                if repeated or when is None or when < cut:
                    continue
                u = p['info'].get('last_token_usage') or {}
                i, c, o = (u.get(k) or 0 for k in ('input_tokens', 'cached_input_tokens', 'output_tokens'))
                known = price.get((model or '').replace('.', '-'))
                if known is None:
                    unpriced[model or '?'] += 1
                pi, po = known or (0, 0)
                a = agg[role]
                a[0] += 1; a[1] += i; a[2] += o; a[3] += i > 200000
                a[4] += ((i - c) * pi + c * 0.1 * pi + o * po) / 1e6  # shortcut: cached input at 0.1x list price, no Codex costs table to cite; add per-model rates when one exists
                sess[sid] += i
    if not agg:
        print(f'no token_count events in the last {days} days under {home}')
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
    if unpriced:
        detail = ', '.join(f'{m} ({c})' for m, c in unpriced.most_common())
        print(f'WARNING: {sum(unpriced.values())} calls on unpriced models counted as $0: {detail}')


def from_db(path):
    db = sqlite3.connect('file:%s?mode=ro' % path, uri=True)
    try:
        rows = db.execute(
            'select t.created_at, t.agent_role, t.model, t.reasoning_effort, t.tokens_used '
            'from threads t join thread_spawn_edges e on e.child_thread_id = t.id').fetchall()
    except sqlite3.DatabaseError as e:  # missing tables, or not a Codex state DB at all
        sys.exit(f'{path}: not a readable Codex state DB ({e}); expected tables threads and thread_spawn_edges')
    return [(datetime.datetime.fromtimestamp(int(c), UTC), r or '?', m or '?', e or '?', tok or 0) for c, r, m, e, tok in rows]


def from_rollouts(root):
    out = []
    for path in rollouts(root):
        start = role = model = effort = None
        total = 0
        for i, (d, p) in enumerate(events(path)):
            if i == 0:
                src = p.get('source') if isinstance(p.get('source'), dict) else {}
                spawn = (src.get('subagent') or {}).get('thread_spawn') if isinstance(src.get('subagent'), dict) else None
                if not spawn:
                    break
                start, role = parse_ts(p.get('timestamp') or d.get('timestamp')), spawn.get('agent_role')
            elif d.get('type') == 'turn_context' and model is None:
                model, effort = p.get('model'), p.get('effort')
            elif d.get('type') == 'event_msg' and p.get('type') == 'token_count':
                total = ((p.get('info') or {}).get('total_token_usage') or {}).get('total_tokens') or total  # null: keep the last total
        if start:
            out.append((start, role or '?', model or '?', effort or '?', total))
    return out


def count_runs(since_str, cut_str, home):
    since, cut = parse_ts(since_str), parse_ts(cut_str) if cut_str else None
    if since is None:
        sys.exit(f'invalid SINCE timestamp: {since_str} (use e.g. 2026-11-18)')
    if cut_str and cut is None:
        sys.exit(f'invalid CUTOFF timestamp: {cut_str} (use e.g. 2026-11-18)')
    dbs = sorted((p for p in glob.glob(os.path.join(home, 'state_*.sqlite')) if re.search(r'state_\d+\.sqlite$', p)),
                 key=lambda p: int(re.search(r'state_(\d+)\.sqlite$', p).group(1)))
    runs, tok = collections.Counter(), collections.Counter()
    for start, role, model, effort, total in from_db(dbs[-1]) if dbs else from_rollouts(os.path.join(home, 'sessions')):
        if start < since:
            continue
        key = ('' if cut is None else 'after' if start >= cut else 'before', role, model, effort)
        runs[key] += 1
        tok[key] += total
    print('source:', os.path.basename(dbs[-1]) if dbs else 'rollout files')
    if not runs:
        print(f'no subagent runs since {since_str} under {home}')
    for side in sorted({k[0] for k in runs}, reverse=True):
        keys = [k for k in runs if k[0] == side]
        part = sum(tok[k] for k in keys)
        print(f"== {side or 'all'} since {since_str}: {sum(runs[k] for k in keys)} runs, {part} tokens")
        for k in sorted(keys, key=lambda k: -tok[k]):
            print(f'  {runs[k]:4} runs {tok[k]:>11} tok {100 * tok[k] / (part or 1):5.1f}%  {k[1]}  {k[2]}  {k[3]}')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    home, days, dates = os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex'), None, []
    while argv:
        arg = argv.pop(0)
        if arg in ('-h', '--help'):
            print(__doc__.strip())
            return
        if arg == '--home':
            if not argv or argv[0].startswith('--'):
                sys.exit('--home needs a folder, e.g. --home ~/.codex')
            home = argv.pop(0)
        elif arg == '--tokens':
            days = argv.pop(0) if argv and not argv[0].startswith('--') else '7'
            if not re.match(r'0*[1-9]\d*$', days):
                sys.exit(f'--tokens expects a positive integer number of days, got: {days}')
        elif arg.startswith('-'):
            sys.exit(f'unknown option: {arg}')
        else:
            dates.append(arg)
    extra = dates if days else dates[2:]
    if extra:
        sys.exit(f'unexpected argument: {" ".join(extra)}')
    if days:
        tokens(int(days), home)
    elif dates:
        count_runs(dates[0], dates[1] if len(dates) > 1 else None, home)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
