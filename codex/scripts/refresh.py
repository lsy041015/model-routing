#!/usr/bin/env python3
"""Refresh the "models" key of ../routing/gpt_rows.json from Artificial Analysis.

Usage: python3 -I codex/scripts/refresh.py [--dry-run] [--force]
       python3 -I codex/scripts/refresh.py --pick   (no fetch: each tier's pick from the stored rows)
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aa

# The older models stay so usage.py can price older logs; AA no longer publishes their cost, so no pick uses them.
TRACK = ('gpt-6-2-sol', 'gpt-6-3-astra', 'gpt-6-1-terra', 'gpt-6-luna',
         'gpt-6-2-astra', 'gpt-6-1-sol', 'gpt-6-astra', 'gpt-6-sol')
DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'routing', 'gpt_rows.json')

if __name__ == '__main__':
    aa.check_args(sys.argv[1:], ['--dry-run', '--force', '--pick'], __doc__)
    if '--pick' in sys.argv:
        aa.print_picks(DB)
    else:
        aa.refresh(DB, TRACK, 'gpt-', sys.argv)
