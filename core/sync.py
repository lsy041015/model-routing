#!/usr/bin/env python3
"""Copy shared core files into each plugin (plugins install separately, so each ships a copy).

core/aa.py -> <plugin>/scripts/aa.py
core/profiles/hardware.md -> <plugin>/skills/model-routing/references/hardware.md

Usage: python3 -I core/sync.py [--check]   (--check: exit 1 if any copy differs)
"""
import os, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = (('core/aa.py', 'scripts/aa.py'),
         ('core/profiles/hardware.md', 'skills/model-routing/references/hardware.md'))
PLUGINS = ('claude', 'codex')

bad = []
for p in PLUGINS:
    if not os.path.isdir(os.path.join(ROOT, p)):
        continue
    for src_rel, dst_rel in FILES:
        src = os.path.join(ROOT, src_rel)
        dst = os.path.join(ROOT, p, dst_rel)
        same = os.path.exists(dst) and open(dst, 'rb').read() == open(src, 'rb').read()
        if '--check' in sys.argv:
            if not same:
                bad.append(dst)
        elif not same:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            print('updated', os.path.relpath(dst, ROOT))
if bad:
    sys.exit('out of sync: ' + ', '.join(os.path.relpath(b, ROOT) for b in bad))
print('in sync')
