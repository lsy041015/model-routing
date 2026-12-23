"""Shared Artificial Analysis (AA) scraper for the model-routing plugins.

Edit only core/aa.py; `python3 core/sync.py` copies it into each plugin's scripts/.
AA has no public API: the data sits in an escaped RSC payload in each model page,
so a page-format change shows up as "no records found", and a renamed metric as an
"empty for every variant" warning (pick() would read the gap as 0).
"""
import json, re, urllib.request

BASE = 'https://artificialanalysis.ai/models/'
EFFORT = {None: 0, 'minimal': 0, 'low': 1, 'medium': 2, 'high': 3, 'xhigh': 4, 'max': 5}


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    s = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'ignore')
    return s.replace('\\"', '"')


def fetch(track, prefix):
    """Records for every variant of the release slugs in `track` (all starting with `prefix`).

    A page embeds full metrics only for base releases and its own variant, and AA
    redirects some variant pages to the base page, so every base and variant page is read.
    """
    alt = '|'.join(map(re.escape, track))
    pages, slugs = {}, set(track)
    for slug in track:
        try:
            pages[slug] = get(BASE + slug)
        except OSError as e:
            print('skip', slug, e)
            continue
        slugs |= set(re.findall(r'"slug":"(%s[a-z0-9.-]+)","name":"[^"]*","releaseSlug":"(?:%s)"'
                                % (re.escape(prefix), alt), pages[slug]))
    for slug in sorted(slugs - set(pages)):
        try:
            pages[slug] = get(BASE + slug)
        except OSError as e:
            print('skip', slug, e)
    dec, recs = json.JSONDecoder(), {}
    for s in pages.values():
        for m in re.finditer(r'\{"id":"[0-9a-f-]{36}","slug":"%s' % re.escape(prefix), s):
            try:
                o, _ = dec.raw_decode(s, m.start())
            except ValueError:
                continue
            if (o.get('release') or {}).get('slug') in track and 'intelligenceIndex' in o:
                if len(o) > len(recs.get(o['slug'], {})):
                    recs[o['slug']] = o
    return recs


def headline(x):
    """First nested 'headline' speed block."""
    if isinstance(x, dict):
        h = x.get('headline')
        if isinstance(h, dict) and 'outputSpeed' in h:
            return h
        x = x.values()
    if isinstance(x, (list, type({}.values()))):
        for v in x:
            h = headline(v)
            if h:
                return h
    return None


def row(o):
    g = o.get
    r = lambda x, n=3: None if x is None else round(x, n)
    cost = (g('intelligenceIndexCostPerTask') or {}).get('cost') or {}
    ts = g('timescaleData') or {}
    hl = headline(o) or {}
    return {
        'model': o['release']['slug'], 'effort': (g('effort') or {}).get('slug'),
        'intelligence': r(g('intelligenceIndex'), 1),
        'terminal_bench': r(g('terminalBench41')), 'scicode': r(g('scicode')),
        'long_context': r(g('lcr')), 'automation': r(g('automationbenchPartialScore')),
        'gdpval': r(g('gdpval'), 0), 'hle': r(g('hle')), 'critpt': r(g('critpt')),
        'hallucination': r(g('omniscienceHallucinationRate')),
        'price_in': g('price1mInputTokens'), 'price_out': g('price1mOutputTokens'),
        'cost_per_task': r(cost.get('total')),
        'sec_per_task': r(g('intelligenceIndexTimePerTask'), 0),
        'out_tokens_per_task': r((g('intelligenceIndexOutputTokensPerTask') or {}).get('output'), 0),
        'tok_per_sec': r(ts.get('medianOutputSpeed') or hl.get('outputSpeed'), 0),
        'ttft_sec': r(ts.get('medianTimeToFirstChunk') or hl.get('timeToFirstToken'), 1),
    }


def mark_dominated(rows):
    """B dominates A: no worse on cost, time, terminal_bench, intelligence; better on one."""
    keys = ('cost_per_task', 'sec_per_task', 'terminal_bench', 'intelligence')
    full = {k: v for k, v in rows.items() if all(v[x] is not None for x in keys)}
    for a, ra in full.items():
        ka = tuple(ra[x] for x in keys)
        ra['dominated_by'] = sorted(
            b for b, rb in full.items() if b != a
            and rb['cost_per_task'] <= ra['cost_per_task'] and rb['sec_per_task'] <= ra['sec_per_task']
            and rb['terminal_bench'] >= ra['terminal_bench'] and rb['intelligence'] >= ra['intelligence']
            and tuple(rb[x] for x in keys) != ka)


def _write_json_atomic(path, data):
    import os, tempfile
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.tmp_', suffix='.json')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write('\n')
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def refresh(db_path, track, prefix, argv):
    """Fetch, print a table, and write the "models" key of db_path (other keys kept).

    --dry-run prints only; refuses to drop known variants unless --force.
    """
    import datetime, os, sys
    recs = fetch(track, prefix)
    if not recs:
        sys.exit('no records found; AA page format changed, %s left untouched' % db_path)
    rows = {k: row(o) for k, o in recs.items()}
    empty = [c for c in next(iter(rows.values())) if all(v[c] is None for v in rows.values())]
    if empty:
        print('WARNING: empty for every variant, AA may have renamed the field:', ', '.join(empty))
    mark_dominated(rows)
    rows = dict(sorted(rows.items(), key=lambda kv: (kv[1]['model'], EFFORT.get(kv[1]['effort'], 9))))
    print(f"{'variant':30} II    TB    $/task s/task hallu dominated_by")
    for k, v in rows.items():
        print(f"{k:30} {v['intelligence']!s:5} {v['terminal_bench']!s:5} {v['cost_per_task']!s:6} "
              f"{v['sec_per_task']!s:6} {v['hallucination']!s:5} {','.join(v.get('dominated_by') or [])}")
    if os.path.exists(db_path):
        with open(db_path) as f:
            db = json.load(f)
    else:
        db = {}
    lost = sorted(set(db.get('models', {})) - set(rows))
    if lost:
        print('missing vs db:', ', '.join(lost))
    if '--dry-run' in argv:
        return rows
    if lost and '--force' not in argv:
        sys.exit('%s left untouched; pass --force to drop the missing variants' % db_path)
    db.setdefault('source', {}).update(url=BASE + track[0], fetched=datetime.date.today().isoformat())
    db['models'] = rows
    if isinstance(db.get('tiers'), dict):
        picks = pick(rows, tiers_from_db(db))
        for tier, chosen in picks.items():
            if chosen and isinstance(db['tiers'].get(tier), dict):
                db['tiers'][tier]['pick'] = chosen
    _write_json_atomic(db_path, db)
    print(f'wrote {len(rows)} variants to {db_path}')
    return rows


# Quality floor per tier: the pick is the cheapest variant at or above it (see core/RULES.md).
TIERS = (('standard', 'terminal_bench', 0.40), ('hard', 'terminal_bench', 0.50),
         ('architecture', 'intelligence', 54), ('critical', 'terminal_bench', 0.59))


def tiers_from_db(db):
    """Read tier floors from db['tiers'] if present, falling back to TIERS."""
    tiers = db.get('tiers') if isinstance(db, dict) else None
    if not isinstance(tiers, dict):
        return TIERS
    out = []
    for tier, default_key, default_floor in TIERS:
        spec = tiers.get(tier)
        floor_str = spec.get('floor') if isinstance(spec, dict) else None
        m = re.fullmatch(r'\s*([a-z_]+)\s*>=\s*([0-9.]+)\s*', floor_str or '')
        if m:
            out.append((tier, m.group(1), float(m.group(2))))
        else:
            out.append((tier, default_key, default_floor))
    return tuple(out)


def pick(rows, tiers=TIERS):
    """{tier: variant}: cheapest non-max reasoning variant meeting the tier's floor (ties: faster)."""
    out = {}
    for tier, key, floor in tiers:
        ok = [(v['cost_per_task'], v['sec_per_task'], k) for k, v in rows.items()
              if v.get('effort') not in (None, 'max') and v.get('cost_per_task') is not None
              and v.get('sec_per_task') is not None and (v.get(key) or 0) >= floor]
        out[tier] = min(ok)[2] if ok else None
    return out


def print_picks(db_path):
    """--pick: print each tier's pick from the stored rows in db_path (no network)."""
    with open(db_path) as f:
        db = json.load(f)
    rows = db['models']
    tiers = tiers_from_db(db)
    picks = pick(rows, tiers)
    for tier, key, floor in tiers:
        k = picks[tier]
        v = rows.get(k) or {}
        print(f"{tier:13} {key}>={floor:<5} {k or 'none: keep current allocation'!s:30} "
              f"${v.get('cost_per_task')} {v.get('sec_per_task')}s TB {v.get('terminal_bench')} II {v.get('intelligence')}")
    return picks
