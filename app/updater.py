"""
Updates of the installed Windows app, from the releases on GitHub.

The app only asks which version is the newest. Nothing is installed until an
admin presses the button. The shop's data is copied first, and the download
must have the checksum that GitHub reports for the released file.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

try:
    from . import backup
    from .database import get_data_dir
    from .errors import BusinessError
    from .version import VERSION
except ImportError:
    import backup
    from database import get_data_dir
    from errors import BusinessError
    from version import VERSION

# PBS_UPDATE_API points the installer test at its own release
API_URL = os.environ.get('PBS_UPDATE_API') or 'https://api.github.com/repos/zacobian-git/PBS_2/releases/latest'
INSTALLER = 'PrakashSetup.exe'
CHECK_EVERY_SECONDS = 6 * 3600
RETRY_SECONDS = 600
MAX_INSTALLER_BYTES = 300 * 1024 * 1024

_lock = threading.Lock()
_state = {'release': None, 'nextCheck': 0, 'error': None, 'phase': 'idle', 'percent': 0}


def _number(version):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', version or '')
    return tuple(int(part) for part in match.groups()) if match else None


def _open(url):
    request = urllib.request.Request(url, headers={'User-Agent': f'PrakashBusinessSystem/{VERSION}'})
    return urllib.request.urlopen(request, timeout=15)


def _latest_release():
    """The newest release, or None when nothing is released yet."""
    try:
        with _open(API_URL) as response:
            release = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    if not _number(release.get('tag_name')):
        return None
    asset = next((a for a in release.get('assets', []) if a.get('name') == INSTALLER), {})
    digest = re.fullmatch(r'sha256:([0-9a-f]{64})', asset.get('digest') or '')
    return {
        'version': release['tag_name'].lstrip('v'),
        'notes': release.get('body') or '',
        'page': release.get('html_url'),
        'url': asset.get('browser_download_url'),
        'sha256': digest and digest.group(1),
    }


def can_install():
    """Only the installed Windows app can replace itself."""
    return os.name == 'nt' and bool(getattr(sys, 'frozen', False))


def check(force=False):
    if not force and time.monotonic() < _state['nextCheck']:
        return
    try:
        _state.update(release=_latest_release(), error=None, nextCheck=time.monotonic() + CHECK_EVERY_SECONDS)
    except (OSError, ValueError):
        _state.update(error='Could not check for updates. Check the internet.',
                      nextCheck=time.monotonic() + RETRY_SECONDS)


def status():
    release = _state['release']
    return {
        'version': VERSION,
        'latest': release and release['version'],
        'notes': release and release['notes'],
        'page': release and release['page'],
        'available': bool(release) and _number(release['version']) > _number(VERSION),
        'canInstall': can_install(),
        'error': _state['error'],
        'phase': _state['phase'],
        'percent': _state['percent'],
    }


def install():
    """Start the update. The page follows it with status()."""
    if not can_install():
        raise BusinessError('Download the new version from the release page')
    with _lock:
        if _state['phase'] in ('downloading', 'installing'):
            return
        if not status()['available']:
            raise BusinessError('This is already the newest version')
        _state.update(phase='downloading', percent=0, error=None)
    threading.Thread(target=_run, args=(_state['release'],), daemon=True).start()


def _run(release):
    try:
        installer = _download(release)
        backup.save_copy(f'before-update-{VERSION}')
        _start_installer(installer)
    except Exception as error:
        message = str(error) if isinstance(error, BusinessError) else f'Update failed: {type(error).__name__}'
        _state.update(phase='idle', error=message)
        return
    _state['phase'] = 'installing'
    time.sleep(3)  # lets the page read this last status
    os._exit(0)    # the installer waits until the app is closed


def _download(release):
    if not release['url'] or not release['sha256']:
        raise BusinessError('This release has no installer. Try again later.')
    folder = os.path.join(get_data_dir(), 'updates')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, INSTALLER)
    checksum, done = hashlib.sha256(), 0
    try:
        with _open(release['url']) as response, open(path, 'wb') as file:
            size = int(response.headers.get('Content-Length') or 0)
            while chunk := response.read(256 * 1024):
                done += len(chunk)
                if done > MAX_INSTALLER_BYTES:
                    raise BusinessError('The download is too large')
                checksum.update(chunk)
                file.write(chunk)
                if size:
                    _state['percent'] = min(done * 100 // size, 100)
    except urllib.error.URLError:
        raise BusinessError('Download failed. Check the internet and try again.')
    if checksum.hexdigest() != release['sha256']:
        os.remove(path)
        raise BusinessError('The download was incomplete or changed. Try again.')
    return path


def _start_installer(path):
    import ctypes
    ctypes.windll.kernel32.SetDllDirectoryW(None)  # the installer must not load this app's files
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('_PYI', '_MEI'))}
    subprocess.Popen([path, '/SILENT', '/NORESTART'], env=environment, close_fds=True, cwd=os.path.dirname(path),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
