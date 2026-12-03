#!/usr/bin/env python3
"""Count Claude Code subagent runs by agent, model and effort from local transcripts.

Usage: python3 -I claude/scripts/usage.py SINCE_ISO [CUTOFF_ISO] [--root DIR]
       python3 -I claude/scripts/usage.py --tokens [DAYS=7] [--root DIR]
  SINCE   only runs that started at or after this time (e.g. 2026-11-18)
  CUTOFF  optional: split the counts into before/after (e.g. a rule change)
  --root  transcripts folder (default ~/.claude/projects)
  --tokens  where the tokens went in the last DAYS, per agent (main session included)
Each run is counted by its own start time, so long sessions spanning SINCE are included.
"""
import collections, datetime, glob, json, os, sys

if '--root' in sys.argv and (sys.argv.index('--root') + 1 >= len(sys.argv) or sys.argv[sys.argv.index('--root') + 1].startswith('--')):
    sys.exit('--root needs a folder, e.g. --root ~/.claude/projects')
ROOT = sys.argv[sys.argv.index('--root') + 1] if '--root' in sys.argv else os.path.expanduser('~/.claude/projects')
DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'routing.json')
STANDARD = 'implementer'  # the Standard-tier agent; zero runs means Standard work lands on main or Opus
# Cache-read price as a fraction of list input price, per references/costs.md "Cache read" column
# (Haiku $0.01 of $0.10, Sonnet $0.10 of $2, Opus $0.20 of $4, Fable $0.20 of $8).
CACHE_READ = {'haiku': 0.1, 'sonnet': 0.05, 'opus': 0.05, 'fable': 0.025}


def tokens(days):
    """Per agent: calls, input-side tokens, share, average context, calls over 200K, output, est. API cost."""
    cut = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat()
    cut_z = cut[:19]  # transcript timestamps end in Z, so compare the common prefix
    price = {v['model']: (v['price_in'], v['price_out']) for v in json.load(open(DB))['models'].values()
             if v.get('price_in') is not None}
    agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0.0])  # calls, input-side, output, >200K, $
    sess = collections.Counter()
    for path in glob.glob(os.path.join(ROOT, '*', '*.jsonl')) + glob.glob(os.path.join(ROOT, '*', '*', 'subagents', '*.jsonl')):
        if os.path.getmtime(path) < datetime.datetime.fromisoformat(cut).timestamp():
            continue
        sub = os.sep + 'subagents' + os.sep in path
        meta = path[:-6] + '.meta.json'
        agent = ((json.load(open(meta)).get('agentType') or '?') if os.path.exists(meta) else '?') if sub else 'main'
        sid = path.split(os.sep)[-3] if sub else os.path.basename(path)[:-6]
        seen = {}
        for line in open(path, errors='ignore'):
            if '"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get('message') or {}
            if isinstance(m, dict) and m.get('usage') and (d.get('timestamp') or '')[:19] >= cut_z:
                seen[m.get('id')] = (m.get('model'), m['usage'])  # one message spans several lines
        for model, u in seen.values():
            cr, cw, i, o = (u.get(k) or 0 for k in ('cache_read_input_tokens', 'cache_creation_input_tokens',
                                                     'input_tokens', 'output_tokens'))
            pi, po = price.get(model, (0, 0))  # shortcut: flat list price, ignores Haiku's >100K rate
            crx = next((v for f, v in CACHE_READ.items() if f in (model or '')), 0.1)
            a = agg[agent]
            a[0] += 1; a[1] += cr + cw + i; a[2] += o; a[3] += cr + cw + i > 200000
            # shortcut: cache write at a flat 1.25x (costs.md lists no write price); add it there to refine
            a[4] += (cr * crx * pi + cw * 1.25 * pi + i * pi + o * po) / 1e6
            sess[sid] += cr + cw + i
    if not agg:
        print(f'no assistant messages in the last {days} days under {ROOT}')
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


if '--tokens' in sys.argv:
    i = sys.argv.index('--tokens') + 1
    tokens(int(sys.argv[i]) if i < len(sys.argv) and sys.argv[i].isdigit() else 7)
    sys.exit()

args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith('--') and sys.argv[i - 1] != '--root']
if not args:
    sys.exit(__doc__)
SINCE, CUT = args[0], (args[1] if len(args) > 1 else None)


def read(path):
    """(start timestamp, model, effort, output tokens) of one subagent transcript."""
    first, model, best, effort = None, None, {}, '?'
    for line in open(path, errors='ignore'):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        first = first or d.get('timestamp')
        if d.get('type') == 'assistant':
            m = d.get('message') or {}
            model = model or m.get('model')
            out = (m.get('usage') or {}).get('output_tokens') or 0
            best[m.get('id')] = max(best.get(m.get('id'), 0), out)
        if effort == '?' and '"effort":"' in line:  # effort sits in a nested field
            i = line.find('"effort":"') + 10
            effort = line[i:line.find('"', i)]
    return first, model, effort, sum(best.values())


runs, out = collections.Counter(), collections.Counter()
for s in glob.glob(os.path.join(ROOT, '*', '*', 'subagents', '*.jsonl')):
    t0, model, effort, tokens = read(s)
    if not t0 or t0 < SINCE:
        continue
    meta = s[:-6] + '.meta.json'
    agent = (json.load(open(meta)).get('agentType') or '?') if os.path.exists(meta) else '?'
    side = '' if not CUT else ('after' if t0 >= CUT else 'before')
    key = (side, agent, model or '?', effort)
    runs[key] += 1
    out[key] += tokens

if not runs:
    print(f'no subagent runs since {SINCE} under {ROOT}')
total = sum(out.values()) or 1
for side in sorted({k[0] for k in runs}):
    keys = [k for k in runs if k[0] == side]
    part = sum(out[k] for k in keys)
    print(f"== {side or 'all'} since {SINCE}{' cutoff ' + CUT if CUT else ''}: "
          f"{sum(runs[k] for k in keys)} runs, {part} output tokens")
    for k in sorted(keys, key=lambda k: -out[k]):
        print(f'  {runs[k]:4} runs {out[k]:>10} tok {100 * out[k] / total:5.1f}%  {k[1]}  {k[2]}  {k[3]}')
