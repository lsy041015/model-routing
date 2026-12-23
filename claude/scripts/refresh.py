#!/usr/bin/env python3
"""Refresh the "models" key of ../routing/routing.json from Artificial Analysis.

Usage: python3 -I claude/scripts/refresh.py [--dry-run] [--force] [--track slug1,slug2,...]   (--track also stores the list)
       python3 -I claude/scripts/refresh.py --pick   (no fetch: each tier's pick from the stored rows)
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aa

# 5.5 rows stay so usage.py can price older logs; the 5.6 rows win every pick.
DEFAULT_TRACK = ('claude-sonnet-5-6', 'claude-opus-5-6', 'claude-haiku-5-5', 'claude-fable-5-2',
                 'claude-sonnet-5-5', 'claude-opus-5-5')
DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'routing.json')


def resolve_track(argv, db_path):
    if '--track' in argv:
        i = argv.index('--track') + 1
        if i >= len(argv) or argv[i].startswith('-'):
            sys.exit('--track needs comma-separated release slugs, e.g. --track claude-sonnet-5-6,claude-opus-5-6')
        slugs = tuple(s.strip() for s in argv[i].split(',') if s.strip())
        if not slugs:
            sys.exit('--track cannot be empty')
        return slugs
    if os.path.exists(db_path):
        with open(db_path, encoding='utf-8') as f:
            db = json.load(f)
        if isinstance(db.get('track'), list) and db['track']:
            return tuple(db['track'])
    return DEFAULT_TRACK


if __name__ == '__main__':
    args = sys.argv[1:]
    value = args.index('--track') + 1 if '--track' in args else len(args)
    if value < len(args) and not args[value].startswith('-'):
        del args[value]
    aa.check_args(args, ['--dry-run', '--force', '--pick', '--track'], __doc__)
    if '--pick' in sys.argv:
        aa.print_picks(DB)
    else:
        aa.refresh(DB, resolve_track(sys.argv, DB), 'claude-', sys.argv)
