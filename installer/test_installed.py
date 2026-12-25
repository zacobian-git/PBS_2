"""
Tests the real installer on Windows: install, use, update from the app, uninstall.

    python installer/test_installed.py dist/PrakashSetup.exe newer/PrakashSetup.exe 99.0.0

For a throwaway computer: it installs the app and uses the current user's data folder.
"""

import glob
import hashlib
import http.cookiejar
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

INSTALLER, NEWER, NEW_VERSION = sys.argv[1:4]
APP = os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'Prakash Business System')
DATA = os.path.join(os.environ['LOCALAPPDATA'], 'PrakashBusinessSystem')
URL = 'http://127.0.0.1:5000'
browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(path, data=None, method=None):
    request = urllib.request.Request(URL + path, data=json.dumps(data).encode() if data is not None else None,
                                     headers={'Content-Type': 'application/json'}, method=method)
    with browser.open(request, timeout=60) as response:
        body = response.read()
        return json.loads(body) if 'json' in response.headers['Content-Type'] else body


def wait_for(what, condition, seconds=120):
    for _ in range(seconds):
        try:
            result = condition()
            if result:
                print('ok  ', what, flush=True)
                return result
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit(f'FAIL {what}')


class Release(http.server.BaseHTTPRequestHandler):
    """Stands in for GitHub with a newer version."""

    def do_GET(self):
        with open(NEWER, 'rb') as f:
            content = f.read()
        if self.path == '/latest':
            content = json.dumps({'tag_name': f'v{NEW_VERSION}', 'body': 'New', 'html_url': 'x', 'assets': [{
                'name': 'PrakashSetup.exe', 'browser_download_url': 'http://127.0.0.1:8099/PrakashSetup.exe',
                'digest': 'sha256:' + hashlib.sha256(content).hexdigest()}]}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def screenshot(name):
    from PIL import ImageGrab
    ImageGrab.grab().save(name)


threading.Thread(target=http.server.ThreadingHTTPServer(('127.0.0.1', 8099), Release).serve_forever, daemon=True).start()
os.environ['PBS_UPDATE_API'] = 'http://127.0.0.1:8099/latest'  # inherited by the installed app

subprocess.run([INSTALLER, '/VERYSILENT', '/NORESTART'], check=True, timeout=300)
version = wait_for('installed app starts', lambda: call('/api/health')['version'])
assert version != NEW_VERSION
time.sleep(3)
screenshot('window.png')

call('/api/login', {'username': 'admin', 'password': 'admin123'})
call('/api/account/password', {'currentPassword': 'admin123', 'newPassword': 'dukaan-2026'})
call('/api/products', {'name': 'Rice', 'price': 50, 'stock': 5})
assert call('/api/barcode/RICE1').startswith(b'\x89PNG')
assert b'Chart' in call('/static/vendor/chart-4.4.0.js')
assert b'updateBanner' in call('/')
try:
    call('/api/backup/connection', {'url': 'postgresql://a:b@127.0.0.1:1/x'}, 'PUT')
    raise SystemExit('FAIL backup connected to nothing')
except urllib.error.HTTPError as error:
    assert error.code == 502 and b'Could not reach' in error.read()  # the Postgres library is in the installer
print('ok   login, product, barcode, page, Postgres library', flush=True)

# A second start only opens the browser
second = subprocess.run([os.path.join(APP, 'PrakashBusinessSystem.exe')], timeout=60)
assert second.returncode == 0
print('ok   second start does not run twice', flush=True)

update = call('/api/update')
assert update['available'] and update['canInstall'], update
call('/api/update/install', {})
wait_for('update installs and the app starts again', lambda: call('/api/health')['version'] == NEW_VERSION, 180)
products = call('/api/products')
assert [p['name'] for p in products] == ['Rice'], products
assert glob.glob(os.path.join(DATA, f'before-update-{version}-*.db'))
print('ok   still logged in, data is there, copy was made', flush=True)
screenshot('updated.png')

subprocess.run(['taskkill', '/F', '/IM', 'PrakashBusinessSystem.exe'], check=True)
time.sleep(2)
subprocess.run([os.path.join(APP, 'unins000.exe'), '/VERYSILENT'], check=True, timeout=120)
wait_for('uninstall removes the app', lambda: not os.path.exists(os.path.join(APP, 'PrakashBusinessSystem.exe')), 60)
assert os.path.exists(os.path.join(DATA, 'database.db'))
print('ok   data stays after uninstall')
