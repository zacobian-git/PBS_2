"""Prints what CHANGELOG.md says about a release: python installer/release_notes.py v1.0.0"""

import os
import re
import runpy
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
version = sys.argv[1].removeprefix('v')
app_version = runpy.run_path(os.path.join(ROOT, 'app', 'version.py'))['VERSION']
if version != app_version:
    sys.exit(f'The tag says {version}, but app/version.py says {app_version}')
with open(os.path.join(ROOT, 'CHANGELOG.md'), encoding='utf-8') as f:
    notes = re.search(rf'^## {re.escape(version)}\n(.*?)(?=^## |\Z)', f.read(), re.M | re.S)
if not notes:
    sys.exit(f'CHANGELOG.md has nothing about {version}')
print(notes.group(1).strip())
