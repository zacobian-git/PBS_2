"""
Daily backup of the shop's database to an online Postgres database.

The shop keeps working on its local SQLite file, also without internet. A full
compressed copy goes to Postgres once a day and can be restored from there.
The connection string is a password, so it stays in the data folder (or in
PBS_BACKUP_URL) and never goes into the database, the API or the backup.
"""

import gzip
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone

import psycopg
from psycopg.conninfo import conninfo_to_dict

try:
    from .database import get_data_dir, get_db_connection, get_db_path, init_database
    from .errors import BusinessError
except ImportError:
    from database import get_data_dir, get_db_connection, get_db_path, init_database
    from errors import BusinessError

KEEP_LATEST = 30
KEEP_MONTHS = 12
KEEP_UPDATE_COPIES = 5
CHECK_EVERY_SECONDS = 600

_run_lock = threading.Lock()   # one backup or restore at a time
_file_lock = threading.Lock()


# ==================== SETTINGS FILE ====================

def _config_path():
    return os.path.join(get_data_dir(), 'backup.json')


def _load():
    try:
        with open(_config_path()) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save(**changes):
    with _file_lock:
        config = {**_load(), **changes}
        fd, temporary = tempfile.mkstemp(dir=get_data_dir())  # readable by the owner only
        with os.fdopen(fd, 'w') as f:
            json.dump(config, f)
        os.replace(temporary, _config_path())


def _url():
    return os.environ.get('PBS_BACKUP_URL') or _load().get('url')


def status():
    config, url = _load(), _url()
    return {
        'configured': bool(url),
        'host': conninfo_to_dict(url).get('host') if url else None,
        'fixed': bool(os.environ.get('PBS_BACKUP_URL')),
        'lastSuccess': config.get('lastSuccess'),
        'lastError': config.get('lastError'),
    }


# ==================== POSTGRES ====================

def _check_url(url):
    if not isinstance(url, str) or not url.startswith(('postgresql://', 'postgres://')):
        raise BusinessError('The connection string must start with postgresql://')
    if '[YOUR-PASSWORD]' in url:
        raise BusinessError('Replace [YOUR-PASSWORD] with your database password')
    try:
        parts = conninfo_to_dict(url)
    except psycopg.Error:
        parts = {}
    if not parts.get('host') or not parts.get('user'):
        raise BusinessError('The connection string is not valid. If the password has symbols like @ or #, '
                            'use a password with only letters and numbers.')
    return parts


def _connect(url):
    parts = _check_url(url)
    # Poolers do not support prepared statements
    options = {'connect_timeout': 15, 'prepare_threshold': None, 'client_encoding': 'utf8'}
    if 'sslmode' not in parts and parts['host'] not in ('localhost', '127.0.0.1'):
        options['sslmode'] = 'require'
    try:
        return psycopg.connect(url, **options)
    except psycopg.OperationalError as error:
        if 'password authentication failed' in str(error):
            raise BusinessError('Online database: wrong user or password', 502)
        hint = ''
        if parts['host'].startswith('db.') and parts['host'].endswith('.supabase.co'):
            hint = ' In Supabase, copy the "Session pooler" connection string instead of "Direct connection".'
        raise BusinessError('Could not reach the online database. Check the internet, and that the '
                            'database is not paused.' + hint, 502)


def _prepare(conn):
    # Not in "public", which services like Supabase open to the web
    conn.execute('CREATE SCHEMA IF NOT EXISTS pbs_backup')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS pbs_backup.backups (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            shop_name TEXT,
            products INTEGER NOT NULL,
            customers INTEGER NOT NULL,
            invoices INTEGER NOT NULL,
            size INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            data BYTEA NOT NULL
        )
    ''')
    conn.execute('ALTER TABLE pbs_backup.backups ENABLE ROW LEVEL SECURITY')


def _remove_old(conn):
    conn.execute('''
        DELETE FROM pbs_backup.backups
        WHERE id NOT IN (SELECT id FROM pbs_backup.backups ORDER BY id DESC LIMIT %s)
          AND id NOT IN (SELECT MAX(id) FROM pbs_backup.backups
                         GROUP BY date_trunc('month', created_at) ORDER BY 1 DESC LIMIT %s)
    ''', (KEEP_LATEST, KEEP_MONTHS))


# ==================== BACKUP ====================

def connect(url):
    """Save the connection string after checking that it works. An empty one turns backup off."""
    if os.environ.get('PBS_BACKUP_URL'):
        raise BusinessError('The online database is set by PBS_BACKUP_URL')
    url = (url or '').strip()
    if url:
        try:
            with _connect(url) as conn:
                _prepare(conn)
                empty = conn.execute('SELECT 1 FROM pbs_backup.backups LIMIT 1').fetchone() is None
        except psycopg.Error as error:
            raise BusinessError(f'Online database error: {type(error).__name__}', 502)
    _save(url=url or None, lastSuccess=None, lastError=None)
    # With backups already there, this may be a new computer that wants to restore first
    if url and empty:
        run()


def _snapshot(path):
    """Copy the live database to a file. Safe while the shop is billing."""
    with closing(get_db_connection()) as source, closing(sqlite3.connect(path)) as copy:
        source.backup(copy)
        copy.execute('PRAGMA journal_mode = DELETE')  # one file, without a separate log
        shop = copy.execute('SELECT businessName FROM Settings WHERE id = 1').fetchone()[0]
        counts = [copy.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                  for table in ('Products', 'Customers', 'Invoices')]
    return shop, counts


def run():
    """Send a backup now."""
    url = _url()
    if not url:
        raise BusinessError('Connect an online database first')
    with _run_lock:
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, 'copy.db')
                shop, counts = _snapshot(path)
                with open(path, 'rb') as f:
                    data = gzip.compress(f.read())
            with _connect(url) as conn:
                _prepare(conn)
                conn.execute('''
                    INSERT INTO pbs_backup.backups (shop_name, products, customers, invoices, size, sha256, data)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                ''', (shop, *counts, len(data), hashlib.sha256(data).hexdigest(), data))
                _remove_old(conn)
        except Exception as error:
            message = str(error) if isinstance(error, BusinessError) else f'Backup failed: {type(error).__name__}'
            _save(lastError=message)
            raise BusinessError(message, 502) from error
        _save(lastSuccess=datetime.now(timezone.utc).isoformat(), lastError=None)


def list_backups():
    if not _url():
        return []
    try:
        with _connect(_url()) as conn:
            _prepare(conn)
            rows = conn.execute('''
                SELECT id, created_at, shop_name, products, customers, invoices, size
                FROM pbs_backup.backups ORDER BY id DESC
            ''').fetchall()
    except psycopg.Error as error:
        raise BusinessError(f'Online database error: {type(error).__name__}', 502)
    return [{'id': r[0], 'createdAt': r[1].astimezone(timezone.utc).isoformat(), 'shopName': r[2],
             'products': r[3], 'customers': r[4], 'invoices': r[5], 'size': r[6]} for r in rows]


# ==================== RESTORE ====================

def restore(backup_id):
    """
    Replace all local data with a backup.

    The data being replaced is first saved as before-restore-*.db in the data folder.
    """
    if not _url():
        raise BusinessError('Connect an online database first')
    try:
        with _connect(_url()) as conn:
            row = conn.execute('SELECT sha256, data FROM pbs_backup.backups WHERE id = %s', (backup_id,)).fetchone()
    except psycopg.Error as error:
        raise BusinessError(f'Online database error: {type(error).__name__}', 502)
    if not row:
        raise BusinessError('Backup not found', 404)
    data = bytes(row[1])
    if hashlib.sha256(data).hexdigest() != row[0]:
        raise BusinessError('This backup is damaged. Choose another one.')

    with _run_lock, tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'restore.db')
        with open(path, 'wb') as f:
            f.write(gzip.decompress(data))
        with closing(sqlite3.connect(path)) as backup:
            if backup.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise BusinessError('This backup is damaged. Choose another one.')
            save_copy('before-restore')
            _replace_live(backup)


def _replace_live(source):
    with closing(get_db_connection()) as live:
        source.backup(live)
    init_database()  # data from an older version may need new columns


# ==================== COPIES ON THIS COMPUTER ====================

def save_copy(name):
    """Keep a copy of the current data in the data folder. Of copies made by updates, the latest few stay."""
    folder = os.path.dirname(get_db_path())
    _snapshot(os.path.join(folder, f"{name}-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.db"))
    if name.startswith('before-update'):
        copies = sorted((os.path.join(folder, f) for f in os.listdir(folder)
                         if f.startswith('before-update') and f.endswith('.db')), key=os.path.getmtime)
        for old in copies[:-KEEP_UPDATE_COPIES]:
            os.remove(old)


def is_empty():
    """True until the shop has a product or a bill."""
    with closing(get_db_connection()) as conn:
        return not conn.execute('SELECT EXISTS (SELECT 1 FROM Products) OR EXISTS (SELECT 1 FROM Invoices)').fetchone()[0]


def import_folder(folder):
    """Take over the data folder of a copy of the app that ran without the installer."""
    path = os.path.join(folder, 'database.db')
    if not os.path.isfile(path):
        path = os.path.join(folder, 'data', 'database.db')
    if not os.path.isfile(path):
        raise BusinessError('There is no database.db in this folder. Choose the "data" folder of the old app.')
    if not is_empty():
        raise BusinessError('This app already has products or bills, so old data cannot be added')
    with _run_lock:
        try:
            with closing(sqlite3.connect(path)) as old:
                if old.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise BusinessError('The old database is damaged')
                old.execute('SELECT 1 FROM Settings, Products, Invoices, Users LIMIT 1')
                _replace_live(old)
        except sqlite3.DatabaseError:
            raise BusinessError('This is not the data of the old app')
    try:
        with open(os.path.join(os.path.dirname(path), 'backup.json')) as f:
            url = json.load(f).get('url')
    except (OSError, ValueError):
        url = None
    if url and not _url():
        _save(url=url)


# ==================== DAILY SCHEDULE ====================

def is_due():
    if not _url():
        return False
    last = _load().get('lastSuccess')
    return not last or datetime.fromisoformat(last).astimezone().date() < datetime.now().date()


def start_daily():
    """
    Back up once a day while the app is running.

    The computer may be off at any fixed hour, so this checks every few minutes
    whether today's backup is done, and tries again after a failure.
    """
    def loop():
        wait = threading.Event()
        while not wait.wait(CHECK_EVERY_SECONDS if loop.started else 30):
            loop.started = True
            try:
                if is_due():
                    run()
                    print('Online backup done')
            except Exception as error:
                print(f'Online backup failed: {error}')
    loop.started = False
    threading.Thread(target=loop, daemon=True).start()
