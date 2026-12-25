# PyInstaller: pyinstaller installer/app.spec
import os

import psycopg  # noqa: F401  psycopg_binary can only be imported after it
from PyInstaller.utils.hooks import collect_all

root = os.path.dirname(SPECPATH)
datas = [(os.path.join(root, folder), folder) for folder in ('templates', 'static')]
binaries, hidden = [], []
for package in ('psycopg', 'psycopg_binary', 'barcode'):
    package_datas, package_binaries, package_hidden = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hidden += package_hidden

code = Analysis([os.path.join(SPECPATH, 'launcher.py')], pathex=[root], datas=datas, binaries=binaries,
                hiddenimports=hidden)
exe = EXE(PYZ(code.pure), code.scripts, exclude_binaries=True, name='PrakashBusinessSystem', console=False,
          icon=os.path.join(root, 'static', 'images', 'app.ico'))
COLLECT(exe, code.binaries, code.datas, name='PrakashBusinessSystem')
