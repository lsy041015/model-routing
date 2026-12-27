#!/usr/bin/env python3
"""Count Claude Code subagent runs by agent, model and effort from local transcripts.

Usage: python3 -I claude/scripts/usage.py SINCE_ISO [CUTOFF_ISO] [--root DIR] [--normalize]
       python3 -I claude/scripts/usage.py --tokens [DAYS=7] [--root DIR] [--normalize]
  SINCE        only runs that started at or after this time (e.g. 2026-11-18)
  CUTOFF       optional: split the counts into before/after (e.g. a rule change)
  --root       transcripts folder (default $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects)
  --tokens     where the tokens went in the last DAYS, per agent (main session included)
  --normalize  strip plugin namespace prefix (e.g. model-routing:scout -> scout)
Each run is counted by its own start time, so long sessions spanning SINCE are included.
"""
import collections, datetime, glob, json, os, sys

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'routing.json')
STANDARD = 'implementer'  # the Standard-tier agent; zero runs means Standard work lands on main or Opus
# Cache-read price as a fraction of list input price, per references/costs.md "Cache read" column
# (Haiku $0.01 of $0.10, Sonnet $0.10 of $2, Opus $0.20 of $4, Fable $0.20 of $8).
CACHE_READ = {'haiku': 0.1, 'sonnet': 0.05, 'opus': 0.05, 'fable': 0.025}
SYNTHETIC = '<synthetic>'  # Claude Code's own error messages, not a model call
VALID_EFFORTS = {'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}


def parse_ts(s):
    """Parse an ISO-8601 timestamp to a UTC-aware datetime, or None on failure."""
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def read_agent_type(meta_path, normalize=False):
    if not os.path.exists(meta_path):
        return '?'
    try:
        with open(meta_path, encoding='utf-8', errors='ignore') as f:
            agent = json.load(f).get('agentType') or '?'
    except (OSError, ValueError):
        return '?'
    return agent.split(':')[-1] if normalize and ':' in agent else agent


def load_prices(db_path=DB):
    with open(db_path, encoding='utf-8') as f:
        models = json.load(f)['models']
    return {v['model']: (v['price_in'], v['price_out']) for v in models.values()
            if v.get('price_in') is not None}


def lookup_price(model, prices):
    """Match exact slug, or longest known slug contained in model ID (e.g. dated/Bedrock IDs)."""
    if not model:
        return None
    if model in prices:
        return prices[model]
    matches = [slug for slug in prices if slug in model]
    if matches:
        return prices[max(matches, key=len)]
    return None


def _usage_total(u):
    return sum((u.get(k) or 0) for k in ('cache_read_input_tokens', 'cache_creation_input_tokens',
                                         'input_tokens', 'output_tokens'))


def _merge_usage(old_u, new_u):
    if old_u is None:
        return new_u
    return new_u if _usage_total(new_u) >= _usage_total(old_u) else old_u


def _find_effort(obj):
    """Extract a valid effort value from structured JSON fields (never raw tool/prompt text)."""
    if not isinstance(obj, dict):
        return None
    for key in ('effort', 'reasoning_effort', 'effortLevel'):
        val = obj.get(key)
        if isinstance(val, str) and val in VALID_EFFORTS:
            return val
    for key in ('message', 'metadata', 'request', 'config', 'options', 'data'):
        sub = obj.get(key)
        if isinstance(sub, dict):
            found = _find_effort(sub)
            if found:
                return found
    return None


def tokens(days, root, normalize=False, db_path=DB):
    """Per agent: calls, input-side tokens, share, average context, calls over 200K, output, est. API cost."""
    cut_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    cut_epoch = cut_dt.timestamp()
    prices = load_prices(db_path)
    agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0.0])  # calls, input-side, output, >200K, $
    sess = collections.Counter()
    unpriced = collections.Counter()
    counted = set()  # a forked session copies the messages before the fork
    paths = (glob.glob(os.path.join(root, '*', '*.jsonl'))
             + glob.glob(os.path.join(root, '*', '*', 'subagents', '*.jsonl')))
    for path in paths:
        try:
            if os.path.getmtime(path) < cut_epoch:
                continue
        except OSError:
            continue
        sub = os.path.basename(os.path.dirname(path)) == 'subagents'
        meta = path[:-6] + '.meta.json'
        agent = read_agent_type(meta, normalize=normalize) if sub else 'main'
        sid = path.split(os.sep)[-3] if sub else os.path.basename(path)[:-6]
        seen = {}
        try:
            with open(path, encoding='utf-8', errors='ignore') as f:
                for idx, line in enumerate(f):
                    if '"usage"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    m = d.get('message') if isinstance(d, dict) else None
                    if not (isinstance(m, dict) and isinstance(m.get('usage'), dict)) or m.get('model') == SYNTHETIC:
                        continue
                    ts = parse_ts(d.get('timestamp'))
                    if ts is None or ts < cut_dt:
                        continue
                    mid = m.get('id') or (path, idx)
                    prev_model, prev_u = seen.get(mid, (None, None))
                    seen[mid] = (m.get('model') or prev_model, _merge_usage(prev_u, m['usage']))
        except OSError:
            continue
        for mid, (model, u) in seen.items():
            if mid in counted:
                continue
            counted.add(mid)
            cr, cw, i, o = (u.get(k) or 0 for k in ('cache_read_input_tokens', 'cache_creation_input_tokens',
                                                     'input_tokens', 'output_tokens'))
            p = lookup_price(model, prices)
            if p is None:
                unpriced[model or '?'] += 1
                pi, po = (0, 0)
            else:
                pi, po = p
            crx = next((v for f, v in CACHE_READ.items() if f in (model or '')), 0.1)
            a = agg[agent]
            a[0] += 1; a[1] += cr + cw + i; a[2] += o; a[3] += cr + cw + i > 200000
            # cache writes: 1.25x input for 5 minutes, 2x for 1 hour; records without the split count as 5 minutes
            cw1h = (u.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0
            a[4] += (cr * crx * pi + (cw * 1.25 + cw1h * 0.75) * pi + i * pi + o * po) / 1e6
            sess[sid] += cr + cw + i
    if not agg:
        print(f'no assistant messages in the last {days} days under {root}')
        return
    tot = sum(a[1] for a in agg.values()) or 1
    print(f'last {days} days: input-side {tot / 1e6:.1f}M tokens, est. API cost ${sum(a[4] for a in agg.values()):.2f}')
    print(f"{'agent':32} calls  input-M share avg-ctx-K >200K  out-M  est-$")
    for k, a in sorted(agg.items(), key=lambda kv: -kv[1][1]):
        print(f'{k:32} {a[0]:5} {a[1] / 1e6:8.1f} {100 * a[1] / tot:4.0f}% {a[1] / a[0] / 1e3:9.0f} '
              f'{a[3]:5} {a[2] / 1e6:6.2f} {a[4]:7.2f}')
    sid, n = sess.most_common(1)[0]
    print(f'heaviest session {sid[:8]} (main + its subagents): {100 * n / tot:.0f}% of input-side tokens')
    if n > 0.5 * tot:
        print('WARNING: one session holds over half the tokens - hand it off and start a fresh session')
    if not any(k.split(':')[-1] == STANDARD for k in agg):
        print(f'WARNING: no {STANDARD} (Standard tier) runs - Standard work is going to main or to a bigger model')
    if unpriced:
        detail = ', '.join(f'{m} ({c})' for m, c in unpriced.most_common())
        print(f'WARNING: {sum(unpriced.values())} calls on unpriced models counted as $0: {detail}')


def read_run(path):
    """(start datetime, model, effort, output tokens) of one subagent transcript."""
    first, model, best, effort = None, None, {}, '?'
    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            for idx, line in enumerate(f):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if first is None:
                    first = parse_ts(d.get('timestamp'))
                if d.get('type') == 'assistant':
                    m = d.get('message') or {}
                    if isinstance(m, dict) and m.get('model') != SYNTHETIC:
                        model = model or m.get('model')
                        out = (m.get('usage') or {}).get('output_tokens') or 0
                        mid = m.get('id') or f'_noid_{idx}'
                        best[mid] = max(best.get(mid, 0), out)
                if effort == '?':
                    found = _find_effort(d)
                    if found:
                        effort = found
    except OSError:
        return None, None, '?', 0
    return first, model, effort, sum(best.values())


def count_runs(since_str, cut_str, root, normalize=False):
    since_dt = parse_ts(since_str)
    if since_dt is None:
        sys.exit(f'invalid SINCE timestamp: {since_str}')
    cut_dt = parse_ts(cut_str) if cut_str else None
    if cut_str and cut_dt is None:
        sys.exit(f'invalid CUTOFF timestamp: {cut_str}')

    runs, out = collections.Counter(), collections.Counter()
    for s in glob.glob(os.path.join(root, '*', '*', 'subagents', '*.jsonl')):
        t0, model, effort, tok = read_run(s)
        if not t0 or t0 < since_dt:
            continue
        meta = s[:-6] + '.meta.json'
        agent = read_agent_type(meta, normalize=normalize)
        side = '' if not cut_dt else ('after' if t0 >= cut_dt else 'before')
        key = (side, agent, model or '?', effort)
        runs[key] += 1
        out[key] += tok

    if not runs:
        print(f'no subagent runs since {since_str} under {root}')
        return
    for side in sorted({k[0] for k in runs}, reverse=True):
        keys = [k for k in runs if k[0] == side]
        part = sum(out[k] for k in keys)
        denom = part or 1
        print(f"== {side or 'all'} since {since_str}{' cutoff ' + cut_str if cut_str else ''}: "
              f"{sum(runs[k] for k in keys)} runs, {part} output tokens")
        for k in sorted(keys, key=lambda k: -out[k]):
            print(f'  {runs[k]:4} runs {out[k]:>10} tok {100 * out[k] / denom:5.1f}%  {k[1]}  {k[2]}  {k[3]}')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = os.path.join(os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude'), 'projects')
    normalize = False
    use_tokens = False
    days = None
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('-h', '--help'):
            print(__doc__.strip())
            return
        if a == '--root':
            if i + 1 >= len(argv) or argv[i + 1].startswith('--'):
                sys.exit('--root needs a folder, e.g. --root ~/.claude/projects')
            root = os.path.expanduser(argv[i + 1])
            i += 2
        elif a == '--normalize':
            normalize = True
            i += 1
        elif a == '--tokens':
            use_tokens = True
            if i + 1 < len(argv) and not argv[i + 1].startswith('--'):
                try:
                    days = int(argv[i + 1])
                except ValueError:
                    sys.exit(f'--tokens expects a positive integer number of days, got: {argv[i + 1]}')
                if days <= 0:
                    sys.exit(f'--tokens expects a positive integer number of days, got: {days}')
                i += 2
            else:
                days = 7
                i += 1
        elif a.startswith('-'):
            sys.exit(f'unknown option: {a}')
        else:
            pos.append(a)
            i += 1

    extra = pos if use_tokens else pos[2:]
    if extra:
        sys.exit(f'unexpected argument: {" ".join(extra)}')
    if use_tokens:
        tokens(days, root, normalize=normalize)
        return
    if not pos:
        sys.exit(__doc__)
    count_runs(pos[0], pos[1] if len(pos) > 1 else None, root, normalize=normalize)


if __name__ == '__main__':
    main()
