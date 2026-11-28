#!/usr/bin/env python3
"""Crash recovery check (T-44). Run against a disposable build.

It commits an order through the public procedures, leaves a second transaction open with uncommitted
changes (and the history rows its triggers wrote), stops the MySQL server abruptly, checks that the
application reports the outage as "unavailable", restarts the server on the same storage, and checks
that the committed work and its history survived while the open transaction left no trace.

The server is stopped with the --kill command and started with the --start command, for example:

    python3 tests/test_crash_recovery.py --disposable-db crash_test \\
        --kill "sudo pkill --signal KILL mysqld" --start "sudo systemctl start mysql"

SIGKILL stops the server process, not the machine, so this tests InnoDB's crash recovery; surviving a
power loss also depends on the durability settings the first check confirms.
"""
import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
import uuid

import mysql.connector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the repository root, for the app package
from app import create_app  # noqa: E402
from app.config import Settings  # noqa: E402

STAFF, CUSTOMER = 2, 4


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--disposable-db', required=True)
    parser.add_argument('--kill', required=True, help='Command that stops the MySQL server abruptly.')
    parser.add_argument('--start', required=True, help='Command that starts it again on the same storage.')
    args = parser.parse_args()
    db = args.disposable_db
    env = os.environ
    host, port = env.get('DB_HOST', '127.0.0.1'), int(env.get('DB_PORT', '3306'))
    admin_password = env['DB_ADMIN_PASSWORD'] if 'DB_ADMIN_PASSWORD' in env else getpass.getpass('MySQL build account password: ')
    app_password = env.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    base = dict(host=host, port=port, database=db, autocommit=True, connection_timeout=5)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        base.update(ssl_ca=env['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    owner_settings = dict(base, user=env.get('DB_ADMIN_USER', 'root'), password=admin_password)
    app_settings = dict(base, user=db + '_app', password=app_password)
    passed = 0

    def check(name, condition):
        nonlocal passed
        if not condition:
            raise AssertionError(name)
        passed += 1
        print('PASS ' + name, flush=True)

    def rows(conn, sql, params=None):
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.with_rows else []
        cursor.close()
        return result

    def one(conn, sql, params=None):
        return rows(conn, sql, params)[0][0]

    def call(conn, name, *values):
        cursor = conn.cursor(dictionary=True)
        cursor.execute('CALL %s(%s)' % (name, ','.join(['%s'] * len(values))), values)
        result = []
        while True:
            if cursor.with_rows:
                result.extend(cursor.fetchall())
            if not cursor.nextset():
                break
        cursor.close()
        return result

    def reachable():
        try:
            mysql.connector.connect(**owner_settings).close()
            return True
        except mysql.connector.Error:
            return False

    def wait(condition, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.5)
        return False

    def unchanged_history(conn):
        """Tables where some live row has no open history version with the same values (T-65)."""
        problems = []
        for (table,) in rows(conn, 'SELECT TableName FROM AuditedTable WHERE IsActive=1'):
            keys = [r[0] for r in rows(conn, "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s "
                                             "AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (db, table))]
            cols = [r[0] for r in rows(conn, "SELECT COLUMN_NAME FROM information_schema.COLUMNS c WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                                             "AND NOT EXISTS (SELECT 1 FROM AuditExcludedColumn x WHERE x.TableName=c.TABLE_NAME "
                                             "AND x.ColumnName=c.COLUMN_NAME)", (db, table))]
            join = ' AND '.join('h.`%s`=t.`%s`' % (k, k) for k in keys)
            equal = ' AND '.join('CAST(h.`%s` AS BINARY) <=> CAST(t.`%s` AS BINARY)' % (c, c) for c in cols)
            if one(conn, 'SELECT COUNT(*) FROM `%s` t WHERE NOT EXISTS (SELECT 1 FROM `%sHistory` h WHERE %s AND h.ValidTo IS NULL AND %s)'
                   % (table, table, join, equal)):
                problems.append(table)
        return problems

    owner, app = mysql.connector.connect(**owner_settings), mysql.connector.connect(**app_settings)
    print('Crash recovery check on %s, %s UTC; kill: %s; start: %s' % (
        db, datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M'), args.kill, args.start), flush=True)
    durable = one(owner, 'SELECT @@innodb_flush_log_at_trx_commit') == 1 and one(owner, 'SELECT IF(@@log_bin=1, @@sync_binlog=1, 1)') == 1
    check('T-44 durable commits are configured (innodb_flush_log_at_trx_commit=1, sync_binlog=1)', durable)

    # Committed work, through the procedures the application uses.
    customer = secrets.token_hex(32)
    staff = secrets.token_hex(32)
    call(app, 'sp_open_session', CUSTOMER, customer, 'UI', str(uuid.uuid4()))
    call(app, 'sp_open_session', STAFF, staff, 'UI', str(uuid.uuid4()))
    product = one(owner, 'SELECT p.ProductID FROM Product p JOIN Inventory i ON i.ProductID=p.ProductID '
                         'WHERE p.IsActive=1 AND i.AvailableQuantity > i.LowStockThreshold + 5 ORDER BY p.ProductID LIMIT 1')
    order = call(app, 'sp_place_order', customer, str(uuid.uuid4()), 'crash-' + secrets.token_hex(6), 'Crash Test', '1 Test Street',
                 'Newark', 'NJ', '07102', 'US', json.dumps([{'product_id': product, 'quantity': 2}]))[0]['OrderID']
    call(app, 'sp_order_action', staff, str(uuid.uuid4()), order, 'MARK_READY', '{}')
    stock = one(owner, 'SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (product,))
    versions = one(owner, 'SELECT COUNT(*) FROM OrderHeaderHistory WHERE OrderID=%s', (order,))
    lines = one(owner, 'SELECT COUNT(*) FROM OrderLine WHERE OrderID=%s', (order,))

    # Work in progress: a transaction that has written rows, and its triggers' history rows, but not committed.
    code = 'CRASH' + secrets.token_hex(3).upper()
    began = one(owner, 'SELECT UTC_TIMESTAMP(6)')
    pending = mysql.connector.connect(**dict(owner_settings, autocommit=False))
    cursor = pending.cursor()
    cursor.execute('START TRANSACTION')
    cursor.execute("INSERT INTO IndicatorValue (IndicatorName, IndicatorValue, Description, DisplayOrder) VALUES ('CARRIER', %s, "
                   "'Crash test carrier', 99)", (code,))
    cursor.execute('UPDATE Inventory SET AvailableQuantity = AvailableQuantity + 1000 WHERE ProductID=%s', (product,))
    cursor.execute("SELECT (SELECT COUNT(*) FROM IndicatorValueHistory WHERE IndicatorName='CARRIER' AND IndicatorValue=%s), "
                   "(SELECT COUNT(*) FROM InventoryHistory WHERE ProductID=%s AND AvailableQuantity=%s AND ValidTo IS NULL)",
                   (code, product, stock + 1000))
    inside = cursor.fetchone()
    check('T-44 an open transaction has written business rows and their history versions, uncommitted', inside == (1, 1))

    started = time.monotonic()
    subprocess.run(shlex.split(args.kill), check=True, capture_output=True)
    check('T-44 the server stopped abruptly with the transaction still open', wait(lambda: not reachable(), 30))

    # The application must report the outage, not show empty data. It is created now, while the server is down.
    flask_app = create_app(Settings({key: value for key, value in {
        'DB_NAME': db, 'DB_HOST': host, 'DB_PORT': str(port), 'DB_APP_PASSWORD': app_password, 'DB_SSL_CA': env.get('DB_SSL_CA'),
        'APP_SECRET_KEY': secrets.token_hex(32), 'APP_LOG_FILE': os.path.join(tempfile.mkdtemp(), 'app.log')}.items() if value is not None}))
    client = flask_app.test_client()
    with client.session_transaction() as cookie:
        cookie['token'] = staff
    response = client.get('/api/dashboard')
    body = response.get_json() or {}
    check('T-44 during the outage the application answers 503 "unavailable", not an empty result',
          response.status_code == 503 and body.get('code') == 'unavailable')

    restarted = time.monotonic()
    subprocess.run(shlex.split(args.start), check=True, capture_output=True)
    check('T-44 the server restarted on the same storage', wait(reachable, 300))
    ready = time.monotonic()

    owner = mysql.connector.connect(**owner_settings)
    status = one(owner, 'SELECT StatusCode FROM OrderHeader WHERE OrderID=%s', (order,))
    check('T-44 the committed order survived with its lines and its committed status',
          status == 'READY_TO_SHIP' and one(owner, 'SELECT COUNT(*) FROM OrderLine WHERE OrderID=%s', (order,)) == lines)
    check('T-44 the committed history versions survived',
          one(owner, 'SELECT COUNT(*) FROM OrderHeaderHistory WHERE OrderID=%s', (order,)) == versions)
    check('T-44 the uncommitted indicator value and its history version are gone',
          one(owner, "SELECT COUNT(*) FROM IndicatorValue WHERE IndicatorName='CARRIER' AND IndicatorValue=%s", (code,)) == 0
          and one(owner, "SELECT COUNT(*) FROM IndicatorValueHistory WHERE IndicatorName='CARRIER' AND IndicatorValue=%s", (code,)) == 0)
    check('T-44 the uncommitted stock change and its history version are gone',
          one(owner, 'SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (product,)) == stock
          and one(owner, 'SELECT COUNT(*) FROM InventoryHistory WHERE ProductID=%s AND AvailableQuantity=%s AND ValidFrom >= %s',
                  (product, stock + 1000, began)) == 0)
    check('T-44 every live row still matches its open history version', unchanged_history(owner) == [])
    check('T-44 stock still equals deliveries minus units on orders that were not cancelled',
          one(owner, 'SELECT COUNT(*) FROM Inventory i WHERE i.AvailableQuantity <> COALESCE((SELECT SUM(a.QuantityChange) FROM StockAdjustment a '
                     'WHERE a.ProductID=i.ProductID),0) - COALESCE((SELECT SUM(l.Quantity) FROM OrderLine l JOIN OrderHeader h ON h.OrderID=l.OrderID '
                     "WHERE l.ProductID=i.ProductID AND h.StatusCode<>'CANCELLED'),0)") == 0)
    response = client.get('/api/dashboard')
    check('T-44 after the restart the application serves the same session again', response.status_code == 200)
    print('%d crash recovery checks passed; the server was down %.1f s and accepted connections %.1f s after the start command'
          % (passed, restarted - started, ready - restarted))


if __name__ == '__main__':
    main()
