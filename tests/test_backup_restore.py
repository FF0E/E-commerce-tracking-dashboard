#!/usr/bin/env python3
"""Backup and restore check (T-45). Run against a disposable build.

It backs up the database with mysqldump in one consistent snapshot (tables, views, routines, and
triggers), saves the database's MySQL accounts and grants beside it, makes one change after the
backup, restores both into an empty MySQL server, and checks that the data, objects, relationships,
history, and access controls match the backup point and that the later change is absent.

    python3 tests/test_backup_restore.py --disposable-db backup_test --target-host 10.0.0.5

The target server must not already have this database or its accounts. The backup files stay in a
private directory (they include password hashes); copy them to separate storage and delete them when
no longer needed. If the target's mysql client runs where the target has a different address (for
example inside a container), give that address with --target-client-host and --target-client-port.
"""
import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import os
from pathlib import Path
import secrets
import shlex
import stat
import subprocess
import tempfile
import time
import uuid

import mysql.connector

STAFF = 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--disposable-db', required=True)
    parser.add_argument('--target-host', required=True, help='The empty MySQL server to restore into.')
    parser.add_argument('--target-port', type=int, default=3306)
    parser.add_argument('--target-client', default='mysql', help='mysql client command that loads the backup into the target.')
    parser.add_argument('--target-client-host', help='Target address as the client sees it (default: --target-host).')
    parser.add_argument('--target-client-port', type=int, help='Target port as the client sees it (default: --target-port).')
    parser.add_argument('--dump-client', default='mysqldump', help='mysqldump command for the source server.')
    parser.add_argument('--backup-dir', help='Where to keep the backup (default: a new private temporary directory).')
    args = parser.parse_args()
    db = args.disposable_db
    env = os.environ
    host, port = env.get('DB_HOST', '127.0.0.1'), int(env.get('DB_PORT', '3306'))
    admin_user = env.get('DB_ADMIN_USER', 'root')
    admin_password = env['DB_ADMIN_PASSWORD'] if 'DB_ADMIN_PASSWORD' in env else getpass.getpass('MySQL build account password: ')
    target_user = env.get('TARGET_ADMIN_USER', admin_user)
    target_password = env.get('TARGET_ADMIN_PASSWORD', admin_password)
    app_password = env.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    etl_password = env.get('DB_ETL_PASSWORD') or getpass.getpass('MySQL warehouse sweep account password: ')
    passed = 0

    def check(name, condition):
        nonlocal passed
        if not condition:
            raise AssertionError(name)
        passed += 1
        print('PASS ' + name, flush=True)

    def settings(server_host, server_port, user, password, ca_variable, database=None):
        result = dict(host=server_host, port=server_port, user=user, password=password, autocommit=True, connection_timeout=10)
        if database:
            result['database'] = database
        if server_host not in ('127.0.0.1', 'localhost', '::1'):
            result.update(ssl_ca=env[ca_variable], ssl_verify_cert=True, ssl_verify_identity=True)
        return result

    def rows(conn, sql, params=None):
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.with_rows else []
        cursor.close()
        return result

    def one(conn, sql, params=None):
        return rows(conn, sql, params)[0][0]

    def option_file(path, server_host, server_port, user, password, ca_variable):
        quote = lambda value: '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'
        lines = ['[client]', 'host=' + quote(server_host), 'port=%d' % server_port, 'user=' + quote(user), 'password=' + quote(password)]
        if server_host not in ('127.0.0.1', 'localhost', '::1'):
            lines += ['ssl-ca=' + quote(env[ca_variable]), 'ssl-mode=VERIFY_IDENTITY']
        path.write_text('\n'.join(lines) + '\n')
        os.chmod(path, 0o600)

    def inventory(conn):
        """Everything a restore must reproduce, as comparable values."""
        tables = [t for t, in rows(conn, "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s "
                                         "AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (db,))]
        return {
            'tables': tables,
            'rows': {t: one(conn, 'SELECT COUNT(*) FROM `%s`.`%s`' % (db, t)) for t in tables},
            'checksums': {t: rows(conn, 'CHECKSUM TABLE `%s`.`%s`' % (db, t))[0][1] for t in tables},
            'views': rows(conn, 'SELECT TABLE_NAME, DEFINER, SECURITY_TYPE FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s '
                                'ORDER BY TABLE_NAME', (db,)),
            'routines': rows(conn, 'SELECT ROUTINE_TYPE, ROUTINE_NAME, DEFINER, SECURITY_TYPE, ROUTINE_COMMENT FROM information_schema.ROUTINES '
                                   'WHERE ROUTINE_SCHEMA=%s ORDER BY ROUTINE_TYPE, ROUTINE_NAME', (db,)),
            'triggers': rows(conn, 'SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_TIMING, EVENT_MANIPULATION, DEFINER FROM '
                                   'information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s ORDER BY TRIGGER_NAME', (db,)),
            'constraints': rows(conn, 'SELECT TABLE_NAME, CONSTRAINT_NAME, CONSTRAINT_TYPE, ENFORCED FROM information_schema.TABLE_CONSTRAINTS '
                                      'WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME, CONSTRAINT_NAME', (db,)),
            'indexes': rows(conn, 'SELECT TABLE_NAME, INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX), NON_UNIQUE, IS_VISIBLE '
                                  'FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=%s GROUP BY TABLE_NAME, INDEX_NAME, NON_UNIQUE, '
                                  'IS_VISIBLE ORDER BY TABLE_NAME, INDEX_NAME', (db,)),
            'version': rows(conn, 'SELECT VersionTag, CommitSHA FROM `%s`.SchemaVersion ORDER BY SchemaVersionID' % db),
        }

    def history_gaps(conn):
        """Tables where some live row has no open history version with the same values (T-65)."""
        problems = []
        for (table,) in rows(conn, 'SELECT TableName FROM `%s`.AuditedTable WHERE IsActive=1' % db):
            keys = [r[0] for r in rows(conn, "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s "
                                             "AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (db, table))]
            cols = [r[0] for r in rows(conn, "SELECT COLUMN_NAME FROM information_schema.COLUMNS c WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                                             "AND NOT EXISTS (SELECT 1 FROM `" + db + "`.AuditExcludedColumn x WHERE x.TableName=c.TABLE_NAME "
                                             "AND x.ColumnName=c.COLUMN_NAME)", (db, table))]
            join = ' AND '.join('h.`%s`=t.`%s`' % (k, k) for k in keys)
            equal = ' AND '.join('CAST(h.`%s` AS BINARY) <=> CAST(t.`%s` AS BINARY)' % (c, c) for c in cols)
            if one(conn, 'SELECT COUNT(*) FROM `%s`.`%s` t WHERE NOT EXISTS (SELECT 1 FROM `%s`.`%sHistory` h WHERE %s AND h.ValidTo IS NULL '
                         'AND %s)' % (db, table, db, table, join, equal)):
                problems.append(table)
        return problems

    source = mysql.connector.connect(**settings(host, port, admin_user, admin_password, 'DB_SSL_CA', db))
    print('Backup and restore check of %s, %s UTC; source %s:%d, target %s:%d' % (
        db, datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M'), host, port, args.target_host, args.target_port), flush=True)
    names = [db + '_app_runtime', db + '_etl_reader', db + '_definer', db + '_app', db + '_etl']  # roles before the accounts that use them
    found = {user: hostname for user, hostname in rows(source, 'SELECT User, Host FROM mysql.user WHERE User IN (%s,%s,%s,%s,%s)', names)}
    check("T-45 the database's five MySQL identities exist on the source", sorted(found) == sorted(names))
    accounts = [(user, found[user]) for user in names]

    # The backup point: what the restore must reproduce, and the accounts it needs.
    at_backup = inventory(source)
    rows(source, 'SET SESSION print_identified_with_as_hex = ON')
    create_users = [one(source, 'SHOW CREATE USER %s@%s', account) for account in accounts]
    source_grants = {account: sorted(r[0] for r in rows(source, 'SHOW GRANTS FOR %s@%s', account)) for account in accounts}

    backup_dir = Path(args.backup_dir) if args.backup_dir else Path(tempfile.mkdtemp(prefix='backup-%s-' % db))
    backup_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(backup_dir, 0o700)
    dump, accounts_file = backup_dir / (db + '.sql'), backup_dir / (db + '-accounts.sql')
    source_options, target_options = backup_dir / 'source.cnf', backup_dir / 'target.cnf'
    accounts_file.write_text('-- MySQL accounts and grants for %s. Contains password hashes: keep private.\n' % db
                             + ''.join(statement + ';\n' for statement in create_users)
                             + ''.join(statement + ';\n' for account in accounts for statement in source_grants[account]))
    os.chmod(accounts_file, 0o600)
    option_file(source_options, host, port, admin_user, admin_password, 'DB_SSL_CA')
    taken = datetime.now(timezone.utc)
    started = time.monotonic()
    with open(dump, 'wb') as handle:
        os.chmod(dump, 0o600)
        result = subprocess.run(shlex.split(args.dump_client) + ['--defaults-file=' + str(source_options), '--single-transaction', '--routines',
                                                                '--triggers', '--events', '--set-gtid-purged=OFF', '--no-tablespaces',
                                                                '--databases', db], stdout=handle, stderr=subprocess.PIPE)
    backup_seconds = time.monotonic() - started
    check('T-45 mysqldump wrote one consistent backup (single transaction, with routines, triggers, and views)',
          result.returncode == 0 and dump.stat().st_size > 0)
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    private = lambda path: stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    check('T-45 the backup and the accounts file are readable by their owner only', all(private(p) for p in (backup_dir, dump, accounts_file)))

    # A change after the backup: restoring to the backup point must not bring it back.
    later = 'LATER' + secrets.token_hex(3).upper()
    rows(source, "INSERT INTO IndicatorValue (IndicatorName, IndicatorValue, Description, DisplayOrder) VALUES "
                 "('CARRIER', %s, 'Added after the backup', 98)", (later,))

    target = mysql.connector.connect(**settings(args.target_host, args.target_port, target_user, target_password, 'TARGET_SSL_CA'))
    empty = (one(target, 'SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s', (db,)) == 0
             and one(target, 'SELECT COUNT(*) FROM mysql.user WHERE User IN (%s,%s,%s,%s,%s)', names) == 0)
    check('T-45 the target server has neither the database nor its accounts', empty)
    for statement in create_users:
        rows(target, statement)
    option_file(target_options, args.target_client_host or args.target_host, args.target_client_port or args.target_port,
                target_user, target_password, 'TARGET_SSL_CA')
    started = time.monotonic()
    with open(dump, 'rb') as handle:
        result = subprocess.run(shlex.split(args.target_client) + ['--defaults-file=' + str(target_options)], stdin=handle,
                                capture_output=True)
    restore_seconds = time.monotonic() - started
    for account in accounts:
        for statement in source_grants[account]:
            rows(target, statement)
    check('T-45 the backup and then the grants loaded into the empty server', result.returncode == 0)

    restored = mysql.connector.connect(**settings(args.target_host, args.target_port, target_user, target_password, 'TARGET_SSL_CA', db))
    after = inventory(restored)
    check('T-45 the same tables with the same row counts', after['tables'] == at_backup['tables'] and after['rows'] == at_backup['rows'])
    check("T-45 every table's checksum matches the backup point", after['checksums'] == at_backup['checksums'])
    check('T-45 the same views, routines, and triggers, with their definers and release comments',
          (after['views'], after['routines'], after['triggers']) == (at_backup['views'], at_backup['routines'], at_backup['triggers']))
    check('T-45 the same keys, foreign keys, enforced checks, and indexes',
          (after['constraints'], after['indexes']) == (at_backup['constraints'], at_backup['indexes']))
    check('T-45 the build version recorded in SchemaVersion is preserved', after['version'] == at_backup['version'])
    check('T-45 the change made after the backup is absent: the recovery point is the backup time',
          one(restored, "SELECT COUNT(*) FROM IndicatorValue WHERE IndicatorName='CARRIER' AND IndicatorValue=%s", (later,)) == 0)
    check('T-45 every order has lines, and shipments agree with order status',
          one(restored, 'SELECT COUNT(*) FROM OrderHeader h WHERE NOT EXISTS (SELECT 1 FROM OrderLine l WHERE l.OrderID=h.OrderID)') == 0
          and one(restored, "SELECT COUNT(*) FROM OrderHeader h LEFT JOIN Shipment s ON s.OrderID=h.OrderID "
                            "WHERE (h.StatusCode='SHIPPED')<>(s.OrderID IS NOT NULL)") == 0)
    check('T-45 the audit history is complete: every live row matches its open history version', history_gaps(restored) == [])
    check('T-45 the restored accounts have exactly the grants they had on the source',
          all(sorted(r[0] for r in rows(target, 'SHOW GRANTS FOR %s@%s', account)) == source_grants[account] for account in accounts))

    app = mysql.connector.connect(**settings(args.target_host, args.target_port, db + '_app', app_password, 'TARGET_SSL_CA', db))
    token = secrets.token_hex(32)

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

    call(app, 'sp_open_session', STAFF, token, 'UI', str(uuid.uuid4()))
    person = call(app, 'sp_session_info', token)
    check('T-45 the application account signs a person in on the restored database through its procedures',
          len(person) == 1 and person[0]['RoleCode'] == 'STAFF')
    try:
        rows(app, 'UPDATE Product SET ProductName=ProductName')
        denied = False
    except mysql.connector.Error as exc:
        denied = exc.errno == 1142
    check('T-45 the application account still cannot write tables directly', denied)
    etl = mysql.connector.connect(**settings(args.target_host, args.target_port, db + '_etl', etl_password, 'TARGET_SSL_CA', db))
    readable = one(etl, 'SELECT COUNT(*) FROM OrderHeaderHistory') == at_backup['rows']['OrderHeaderHistory']
    try:
        rows(etl, 'SELECT COUNT(*) FROM UserAccount')
        denied = False
    except mysql.connector.Error as exc:
        denied = exc.errno == 1142
    check('T-45 the warehouse account can read the history tables but not the accounts', readable and denied)

    size = dump.stat().st_size / 1048576
    print('%d backup and restore checks passed. Backup taken %s UTC (the recovery point): %.1f MB, SHA-256 %s, written in %.1f s; '
          'restored in %.1f s. %d tables, %s rows. Backup kept in %s'
          % (passed, taken.strftime('%Y-%m-%d %H:%M:%S'), size, digest, backup_seconds, restore_seconds, len(at_backup['tables']),
             '{:,}'.format(sum(at_backup['rows'].values())), backup_dir))


if __name__ == '__main__':
    main()
