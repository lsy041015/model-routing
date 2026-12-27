"""Shared Artificial Analysis (AA) scraper for the model-routing plugins.

Edit only core/aa.py; `python3 core/sync.py` copies it into each plugin's scripts/.
AA's free API has no per-evaluation scores (Terminal-Bench), so this reads the data
from an escaped RSC payload in each model page: a page-format change shows up as "no records found". A renamed metric or a new
scoring version leaves the stored rows untouched unless --force: pick() would read
a gap as 0 and compare new scores with floors set on the old scale.
"""
import collections, json, re, sys, urllib.request

BASE = 'https://artificialanalysis.ai/models/'
EFFORT = {None: 0, 'minimal': 0, 'low': 1, 'medium': 2, 'high': 3, 'xhigh': 4, 'max': 5}
RANKED = ('cost_per_task', 'sec_per_task', 'terminal_bench', 'intelligence')  # what pick() and mark_dominated() need
TERMINAL_BENCH = 'Terminal-Bench 4.1'  # row() reads terminalBench41; change both together


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    s = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'ignore')
    return s.replace('\\"', '"')


def fetch(track, prefix):
    """(records, scale, unread pages) for every variant of the release slugs in `track` (all starting with `prefix`).

    A page embeds full metrics only for base releases and its own variant, and AA
    redirects some variant pages to the base page, so every base and variant page is read.
    `scale` names the scoring versions; the index one is the version the pages mention most.
    """
    alt = '|'.join(map(re.escape, track))
    pages, slugs, unread = {}, set(track), set()
    for slug in track:
        try:
            pages[slug] = get(BASE + slug)
        except OSError as e:
            print('skip', slug, e)
            unread.add(slug)
            continue
        slugs |= set(re.findall(r'"slug":"(%s[a-z0-9.-]+)","name":"[^"]*","releaseSlug":"(?:%s)"'
                                % (re.escape(prefix), alt), pages[slug]))
    if not pages:
        sys.exit('could not read any page from artificialanalysis.ai (offline or blocked?); nothing was changed')
    for slug in sorted(slugs - set(pages)):
        try:
            pages[slug] = get(BASE + slug)
            unread.discard(slug)
        except OSError as e:
            print('skip', slug, e)
            unread.add(slug)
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
    seen = collections.Counter(v for s in pages.values()
                               for v in re.findall(r'Intelligence Index v(\d+(?:\.\d+)*)', s))
    index = seen.most_common(1)[0][0] if seen else '?'
    return recs, f'Intelligence Index v{index}, {TERMINAL_BENCH}', sorted(unread)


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
    keys = RANKED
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
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write('\n')
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def check_args(args, known, doc):
    """Stop on --help or an unknown argument, so a mistyped --dry-run never writes."""
    if '--help' in args or '-h' in args:
        print(doc.strip())
        sys.exit()
    unknown = [a for a in args if a not in known]
    if unknown:
        sys.exit(f'unknown option: {" ".join(unknown)}\n\n{doc.strip()}')
    if '--pick' in args and len(args) > 1:
        sys.exit('--pick only reads the stored rows and takes no other option')


def refresh(db_path, track, prefix, argv):
    """Fetch, print a table, and write the "models" key of db_path (other keys kept).

    --dry-run prints only. Without --force it refuses to drop a stored variant, to empty
    a stored value, to skip a page it could not read, to mix in scores from another scoring version, or to change a tier's pick.
    """
    import datetime, os
    recs, scale, unread = fetch(track, prefix)
    if not recs:
        sys.exit('no records found; AA page format changed, %s left untouched' % db_path)
    rows = {k: row(o) for k, o in recs.items()}
    mark_dominated(rows)
    rows = dict(sorted(rows.items(), key=lambda kv: (kv[1]['model'], EFFORT.get(kv[1]['effort'], 9))))
    print(f"{'variant':30} II    TB    $/task s/task hallu dominated_by")
    for k, v in rows.items():
        print(f"{k:30} {v['intelligence']!s:5} {v['terminal_bench']!s:5} {v['cost_per_task']!s:6} "
              f"{v['sec_per_task']!s:6} {v['hallucination']!s:5} {','.join(v.get('dominated_by') or [])}")
    if os.path.exists(db_path):
        with open(db_path, encoding='utf-8') as f:
            db = json.load(f)
    else:
        db = {}
    unranked = [k for k, v in rows.items() if any(v[c] is None for c in RANKED)]
    if unranked:
        print('not ranked, a score, cost or time is missing:', ', '.join(unranked))
    old, problems = db.get('models') or {}, []
    if unread:
        problems.append('pages not read, so rows may be missing: ' + ', '.join(unread))
    lost = sorted(set(old) - set(rows))
    if lost:
        problems.append('missing variants: ' + ', '.join(lost))
    gaps = {}
    for k in rows:
        for c in rows[k]:
            if rows[k][c] is None and old.get(k, {}).get(c) is not None:
                gaps.setdefault(c, []).append(k)
    for c, ks in gaps.items():
        problems.append(f'{c} now empty (field renamed, or no longer published): ' + ', '.join(ks))
    stored = db.get('source', {}).get('scale')
    if old and stored != scale:
        problems.append(f'scoring changed from {stored or "an unrecorded version"} to {scale}: '
                        'review the floors in "tiers" with the new rows')
    tiers = db.get('tiers') or {}
    picks = pick(rows, tiers_from_db(db))
    for tier, chosen in picks.items():
        was = tiers[tier].get('pick')
        if was and chosen != was:
            problems.append(f'{tier} pick changes from {was} to {chosen or "none, no variant meets the floor"}: '
                            'update the agents of that tier, or its floor')
    for p in problems:
        print('PROBLEM:', p)
    if '--dry-run' in argv:
        return rows
    if problems and '--force' not in argv:
        sys.exit('%s left untouched; fix the scraper, or pass --force to accept the problems above' % db_path)
    db.setdefault('source', {}).update(url=BASE + track[0], scale=scale, fetched=datetime.date.today().isoformat())
    db['models'] = rows
    if '--track' in argv:  # the next plain refresh must follow the same models
        db['track'] = list(track)
    for tier, chosen in picks.items():
        tiers[tier]['pick'] = chosen
    _write_json_atomic(db_path, db)
    print(f'wrote {len(rows)} variants to {db_path}')
    return rows


def tiers_from_db(db):
    """((tier, metric, floor), ...) from db['tiers']; floors live with the rows they were set on."""
    out = []
    for tier, spec in (db.get('tiers') or {}).items():
        m = re.fullmatch(r'\s*([a-z_]+)\s*>=\s*([0-9.]+)\s*', spec.get('floor') or '')
        if not m or m.group(1) not in RANKED:
            sys.exit(f'tier {tier}: cannot read floor {spec.get("floor")!r}')
        out.append((tier, m.group(1), float(m.group(2))))
    return tuple(out)


def pick(rows, tiers):
    """{tier: variant}: cheapest low-to-xhigh variant meeting the tier's floor (ties: faster)."""
    out = {}
    for tier, key, floor in tiers:
        ok = [(v['cost_per_task'], v['sec_per_task'], k) for k, v in rows.items()
              if 0 < EFFORT.get(v.get('effort'), 9) < 5 and v.get('cost_per_task') is not None
              and v.get('sec_per_task') is not None and (v.get(key) or 0) >= floor]
        out[tier] = min(ok)[2] if ok else None
    return out


def print_picks(db_path):
    """--pick: print each tier's pick from the stored rows in db_path (no network)."""
    with open(db_path, encoding='utf-8') as f:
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
