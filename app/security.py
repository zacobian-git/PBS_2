"""
Login sessions and role permissions.

Every /api/ request goes through one guard (see init_security). The role is
always read from the database for the logged-in user, never from the request.
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
from datetime import timedelta

from flask import g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from .database import get_data_dir, get_db_connection
    from .errors import BusinessError
except ImportError:
    from database import get_data_dir, get_db_connection
    from errors import BusinessError

DEFAULT_ADMIN_PASSWORD = 'admin123'
MIN_PASSWORD_LENGTH = 8

MAX_LOGIN_FAILURES = 5
LOGIN_LOCK_SECONDS = 300

PUBLIC_PATHS = {'/api/login', '/api/logout', '/api/health'}
# The only calls allowed while the user still has the default password
PASSWORD_CHANGE_PATHS = {'/api/me', '/api/account/password'}

ALL_PAGES = [
    'dashboard', 'pos', 'products', 'inventory', 'suppliers', 'invoices', 'payments',
    'vendors', 'expenses', 'staff', 'attendance', 'customers', 'create', 'reports', 'settings',
    'khata', 'returns', 'purchases', 'daybook',
]
ROLE_PAGES = {
    'admin': ALL_PAGES,
    'manager': ALL_PAGES,
    'accountant': ALL_PAGES,
    'cashier': ['pos', 'khata', 'invoices', 'payments', 'create'],
    'warehouse': ['products', 'inventory'],
}

# Roles limited to an explicit list of (method, first path segment after /api/)
LIMITED_ROLES = {
    'cashier': {
        ('GET', 'settings'), ('GET', 'customers'), ('GET', 'products'), ('GET', 'barcode'),
        ('GET', 'invoices'), ('GET', 'payments'), ('GET', 'promotions'), ('GET', 'loyalty'),
        ('GET', 'khata'), ('POST', 'khata'), ('GET', 'batches'),
        ('POST', 'pos'), ('POST', 'invoices'), ('POST', 'payments'),
    },
    'warehouse': {
        ('GET', 'settings'), ('GET', 'products'), ('GET', 'barcode'),
        ('GET', 'stock-movements'), ('GET', 'suppliers'), ('GET', 'batches'), ('POST', 'products'),
    },
}


def is_allowed(role, method, path):
    """Return True if the role may make this API call. Unknown roles get nothing."""
    if path in PASSWORD_CHANGE_PATHS:
        return True
    if method in ('HEAD', 'OPTIONS'):
        method = 'GET'
    resource = path.split('/')[2]

    if role == 'admin':
        return True
    if role in ('manager', 'accountant'):
        if resource in ('reset-database', 'backup', 'network', 'update'):
            return False
        if resource == 'users' and method != 'GET':
            return False
        return not (role == 'accountant' and method == 'DELETE')
    return (method, resource) in LIMITED_ROLES.get(role, set())


def public_user(user):
    """User fields that may leave the server."""
    user = dict(user)
    user.pop('password', None)
    return user


def check_new_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise BusinessError(f'Password must be at least {MIN_PASSWORD_LENGTH} characters')
    if password == DEFAULT_ADMIN_PASSWORD:
        raise BusinessError('Choose a password other than the default one')


def is_hashed(stored):
    return stored.startswith(('pbkdf2:', 'sha256:', 'scrypt:'))


def password_matches(stored, password):
    if not stored or not isinstance(password, str):
        return False
    if is_hashed(stored):
        return check_password_hash(stored, password)
    # Accounts from very old versions; login() re-hashes these
    return hmac.compare_digest(stored.encode(), password.encode())


def load_secret_key():
    """Session signing key: PBS_SECRET_KEY, or one generated once per installation."""
    if os.environ.get('PBS_SECRET_KEY'):
        return os.environ['PBS_SECRET_KEY']
    path = os.path.join(get_data_dir(), 'secret_key')
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    with open(path) as f:
        key = f.read().strip()
    if not key:
        raise RuntimeError(f'{path} is empty. Delete it and start again.')
    return key


class LoginLimiter:
    """Blocks a username from one address after repeated wrong passwords."""

    def __init__(self):
        self._failures = {}
        self._lock = threading.Lock()

    def _prune(self, now):
        for key in [k for k, (_, last) in self._failures.items() if now - last > LOGIN_LOCK_SECONDS]:
            del self._failures[key]

    def is_blocked(self, key):
        with self._lock:
            self._prune(time.monotonic())
            return self._failures.get(key, (0, 0))[0] >= MAX_LOGIN_FAILURES

    def fail(self, key):
        with self._lock:
            count = self._failures.get(key, (0, 0))[0]
            self._failures[key] = (count + 1, time.monotonic())

    def clear(self, key):
        with self._lock:
            self._failures.pop(key, None)


def fetch_user(field, value):
    assert field in ('id', 'username')
    conn = get_db_connection()
    try:
        row = conn.execute(f'''
            SELECT u.*, ur.name as roleName
            FROM Users u
            LEFT JOIN UserRoles ur ON u.roleId = ur.id
            WHERE u.{field} = ? AND u.isActive = 1
        ''', (value,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def set_password(user_id, password, must_change=0):
    """Store a new password hash and return it."""
    hashed = generate_password_hash(password)
    conn = get_db_connection()
    try:
        conn.execute('''
            UPDATE Users SET password = ?, mustChangePassword = ?, updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (hashed, must_change, user_id))
        conn.commit()
    finally:
        conn.close()
    return hashed


def init_security(app):
    app.secret_key = load_secret_key()
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=os.environ.get('PBS_HTTPS') == '1',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    limiter = LoginLimiter()
    dummy_hash = generate_password_hash(secrets.token_hex(8))

    def password_tag(stored):
        # Ties a session to the current password, so changing it ends old sessions
        return hmac.new(app.secret_key.encode(), stored.encode(), hashlib.sha256).hexdigest()

    def start_session(user_id, stored_password):
        session.clear()
        session.permanent = True
        session['userId'] = user_id
        session['tag'] = password_tag(stored_password)

    app.extensions['pbs_start_session'] = start_session

    def session_payload(user):
        return {
            'success': True,
            'user': public_user(user),
            'pages': ROLE_PAGES.get(user['roleName'], []),
            'mustChangePassword': bool(user['mustChangePassword']),
        }

    @app.before_request
    def guard_api():
        if not request.path.startswith('/api/') or request.path in PUBLIC_PATHS:
            return None

        user = fetch_user('id', session.get('userId')) if session.get('userId') else None
        if not user or not hmac.compare_digest(session.get('tag', ''), password_tag(user['password'])):
            session.clear()
            raise BusinessError('Please log in', 401)
        g.user = user

        if user['mustChangePassword'] and request.path not in PASSWORD_CHANGE_PATHS:
            raise BusinessError('Change the default password first', 403)
        if not is_allowed(user['roleName'], request.method, request.path):
            raise BusinessError("You don't have access for this action", 403)
        return None

    @app.errorhandler(BusinessError)
    def business_error(error):
        return jsonify({'success': False, 'error': error.message, 'message': error.message}), error.status

    @app.route('/api/login', methods=['POST'])
    def login():
        data = request.get_json()
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
            raise BusinessError('Username and password required')

        key = (request.remote_addr, username.lower())
        if limiter.is_blocked(key):
            raise BusinessError('Too many wrong attempts. Try again in 5 minutes.', 429)

        user = fetch_user('username', username)
        # Hash even for unknown users, so response time does not reveal usernames
        if not password_matches(user['password'] if user else dummy_hash, password) or not user:
            limiter.fail(key)
            raise BusinessError('Invalid username or password', 401)
        limiter.clear(key)

        must_change = 1 if password == DEFAULT_ADMIN_PASSWORD else user['mustChangePassword']
        if not is_hashed(user['password']) or must_change != user['mustChangePassword']:
            user['password'] = set_password(user['id'], password, must_change)
            user['mustChangePassword'] = must_change

        start_session(user['id'], user['password'])
        return jsonify(session_payload(user))

    @app.route('/api/logout', methods=['POST'])
    def logout():
        session.clear()
        return jsonify({'success': True})

    @app.route('/api/me', methods=['GET'])
    def me():
        return jsonify(session_payload(g.user))

    @app.route('/api/account/password', methods=['POST'])
    def change_own_password():
        data = request.get_json()
        if not password_matches(g.user['password'], data.get('currentPassword')):
            raise BusinessError('Current password is wrong', 403)
        check_new_password(data.get('newPassword'))
        start_session(g.user['id'], set_password(g.user['id'], data['newPassword']))
        return jsonify({'success': True})
