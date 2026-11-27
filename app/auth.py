"""Sign-in, the signed-in person, and entitlement checks.

The browser holds only a signed cookie with an opaque session token. The database issued that
session at sign-in and resolves the person from it on every request, so a sign-out or a
deactivation takes effect immediately, even for a page that is already open.
"""
from functools import wraps
import secrets

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash

from .db import DatabaseError

# Checked when the login name does not exist, so a wrong login and a wrong password take the same time.
_DUMMY_HASH = 'scrypt:32768:8:1$0000000000000000$' + '0' * 128


class User:
    def __init__(self, row, entitlements):
        self.account_id = row['AccountID']
        self.login = row['LoginName']
        self.name = row['DisplayName']
        self.role = row['RoleCode']
        self.role_name = row['RoleName']
        self.customer_name = row['CustomerName']
        self.entitlements = entitlements

    @property
    def is_customer(self):
        return self.customer_name is not None

    def can(self, asset_type, name):
        return (asset_type, name) in self.entitlements

    def screens(self):
        return {name for kind, name in self.entitlements if kind == 'SCREEN'}


def sign_in(login, password):
    """Verify the password, then ask the database for a session. Returns the User or None."""
    db = current_app.extensions['db']
    login = (login or '').strip()
    row = db.query_one('SELECT AccountID, PasswordHash, IsActive FROM UserAccount WHERE LoginName=%s', (login[:100],)) if login else None
    valid = check_password_hash(row['PasswordHash'] if row else _DUMMY_HASH, password or '')
    if not row or not valid or not row['IsActive']:
        record_denial('sign_in', login[:100] or None, 'unauthenticated', with_session=False)
        return None
    token = secrets.token_urlsafe(32)
    db.call('sp_open_session', row['AccountID'], token, 'UI', g.context)
    session.clear()  # a fresh cookie on every sign-in
    session['token'] = token
    session.permanent = True
    return current_user()


def sign_out():
    token = session.pop('token', None)
    session.clear()
    if token:
        try:
            current_app.extensions['db'].call('sp_close_session', token)
        except DatabaseError:
            pass


def current_user():
    """The signed-in person for this request, resolved by the database, or None."""
    if 'user' in g:
        return g.user
    g.user = None
    token = session.get('token')
    if token:
        db = current_app.extensions['db']
        try:
            row = db.call('sp_session_info', token, retry=False)[0]
        except DatabaseError as exc:
            if exc.code != 'unauthenticated':
                raise
            session.clear()
            return None
        rights = db.query('SELECT AssetType, AssetName FROM RoleEntitlement WHERE RoleCode=%s', (row['RoleCode'],))
        g.user = User(row, {(r['AssetType'], r['AssetName']) for r in rights})
    return g.user


def record_denial(operation, target, code, with_session=True):
    """Log an application-level denial in RejectedOperation (best effort)."""
    try:
        current_app.extensions['db'].call('sp_record_denial', session.get('token') if with_session else None,
                                          g.context, operation[:64], target, code, retry=False)
    except DatabaseError:
        current_app.logger.warning('could not record denial %s for %s', code, operation)


def _wants_json():
    return request.path.startswith('/api/')


def requires(asset_type, *names):
    """Allow the request only if the signed-in role is entitled to at least one of the assets."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                if _wants_json():
                    return jsonify(current_app.extensions['meta'].error('unauthenticated') | {'outcome': 'error'}), 401
                return redirect(url_for('pages.login', next=request.path))
            if not any(user.can(asset_type, name) for name in names):
                record_denial(request.path, None, 'forbidden')
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def signed_in(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            if _wants_json():
                return jsonify(current_app.extensions['meta'].error('unauthenticated') | {'outcome': 'error'}), 401
            return redirect(url_for('pages.login', next=request.path))
        return view(*args, **kwargs)
    return wrapper
