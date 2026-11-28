#!/usr/bin/env python3
"""Generate history (temporal) tables, their capture triggers, and the audit grid views.

Every table listed in AuditedTable gets a <Table>History table that mirrors its columns and adds
temporal metadata: HistoryID, PrevHistoryID, ValidFrom, ValidTo, ChangeType, ChangedByAccountID,
ActingSystem, ChangeSource, CorrelationID and ChangeReason. Three AFTER triggers on the main table
close the current version and open the next one inside the same transaction as the change, and two
guard triggers on the history table keep it append-only.

The generator reads the live schema from information_schema and emits only the difference:
CREATE TABLE for a missing history table, ADD or MODIFY COLUMN when the main table gained or
changed a column, and DROP plus CREATE for a trigger whose body no longer matches. It never drops
or renames history columns, so old versions stay readable. Running it twice changes nothing.

The build runs generate() as a manifest step. To use the generator on an existing database:

    python3 database/01_schema/060_history_tables.py --database ecommerce_demo
    python3 database/01_schema/060_history_tables.py --database ecommerce_demo --apply

The first command prints the statements it would run; --apply runs them. Connection settings come
from the DB_HOST, DB_PORT, DB_ADMIN_USER and DB_ADMIN_PASSWORD variables the build uses.
"""
import argparse
import getpass
import os
import re
import sys

SAFE_NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,63}$')

# Temporal metadata added after the mirrored columns of every history table.
METADATA_COLUMNS = [
    ('PrevHistoryID', 'BIGINT UNSIGNED NULL'),
    ('ValidFrom', 'DATETIME(6) NOT NULL'),
    ('ValidTo', 'DATETIME(6) NULL'),
    ('ChangeType', 'VARCHAR(6) NOT NULL'),
    ('ChangedByAccountID', 'INT UNSIGNED NULL'),
    ('ActingSystem', 'VARCHAR(288) NOT NULL'),
    ('ChangeSource', 'VARCHAR(16) NOT NULL'),
    ('CorrelationID', 'VARCHAR(64) NULL'),
    ('ChangeReason', 'VARCHAR(255) NULL'),
]
METADATA_NAMES = [name for name, _ in METADATA_COLUMNS]
GRID_COLUMNS = ['EventTime', 'HistoryID', 'TableName', 'RecordKey', 'RootEntity', 'RootID', 'RootCode', 'Attribute', 'OldValue',
                'NewValue', 'ChangeType', 'ChangedByAccountID', 'ActingSystem', 'ChangeSource', 'CorrelationID', 'ChangeReason']

# Values the triggers copy into every version. Procedures set these session variables after they
# resolve the person from AppSession; ActingSystem always comes from SESSION_USER().
VERSION_METADATA = ("@audit_actor, SESSION_USER(), COALESCE(@audit_source, 'MANUAL'), "
                    "@audit_context, @audit_reason")


def q(name):
    """Quote an identifier after checking it is a plain name."""
    if not SAFE_NAME.match(name):
        raise ValueError('Unsafe identifier in audit configuration: ' + repr(name))
    return '`' + name + '`'


def literal(text):
    """A SQL string literal for a plain identifier."""
    if not SAFE_NAME.match(text):
        raise ValueError('Unsafe literal in audit configuration: ' + repr(text))
    return "'" + text + "'"


class Column:
    def __init__(self, name, column_type, charset, collation):
        self.name = name
        self.column_type = column_type
        self.charset = charset
        self.collation = collation

    def definition(self):
        """Column definition for the history table. Mirrored columns always allow NULL, so a column
        added to the main table later does not invalidate versions written before it existed."""
        text = self.column_type.upper()
        if self.charset:
            text += ' CHARACTER SET ' + self.charset + ' COLLATE ' + self.collation
        return text + ' NULL'

    def signature(self):
        return (self.column_type.lower(), self.charset, self.collation)


class AuditedTable:
    def __init__(self, name, root_entity, root_key, columns, primary_key):
        self.name = name
        self.history = name + 'History'
        self.root_entity = root_entity
        self.root_key = root_key
        self.columns = columns
        self.primary_key = primary_key

    @property
    def numeric_root(self):
        """Integer root keys go in RootID and text keys in RootCode, each typed the same in every branch,
        so MySQL can push a record filter into each branch and use that history table's index."""
        column = next(c for c in self.columns if c.name == self.root_key)
        return column.column_type.lower().split('(')[0].split()[0] in ('tinyint', 'smallint', 'mediumint', 'int', 'bigint')

    def root_columns(self, alias):
        if self.numeric_root:
            return '%s.%s AS RootID, CAST(NULL AS CHAR(64)) AS RootCode' % (alias, q(self.root_key))
        return 'CAST(NULL AS UNSIGNED) AS RootID, CAST(%s.%s AS CHAR(64)) AS RootCode' % (alias, q(self.root_key))

    @property
    def attributes(self):
        """Columns reported as attribute changes in the audit grid: everything except the key."""
        return [c for c in self.columns if c.name not in self.primary_key]

    def trigger_name(self, suffix):
        return 'trg_' + self.name.lower() + '_history_' + suffix

    def guard_name(self, suffix):
        return 'trg_' + self.history.lower() + '_append_only_' + suffix


def read_configuration(query, db):
    """Read AuditedTable and the live column definitions of every audited table."""
    excluded = {(t, c) for t, c in query('SELECT TableName, ColumnName FROM AuditExcludedColumn')}
    tables = []
    rows = query('SELECT TableName, RootEntity, RootKeyColumn FROM AuditedTable '
                 'WHERE IsActive = 1 ORDER BY DisplayOrder, TableName')
    for name, root_entity, root_key in rows:
        q(name), q(root_key)
        columns = [Column(*row) for row in query(
            "SELECT COLUMN_NAME, COLUMN_TYPE, CHARACTER_SET_NAME, COLLATION_NAME "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '%s' AND TABLE_NAME = '%s' "
            "ORDER BY ORDINAL_POSITION" % (db, name))]
        if not columns:
            raise RuntimeError('Audited table %s does not exist.' % name)
        columns = [c for c in columns if (name, c.name) not in excluded]
        primary_key = [row[0] for row in query(
            "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE "
            "WHERE TABLE_SCHEMA = '%s' AND TABLE_NAME = '%s' AND CONSTRAINT_NAME = 'PRIMARY' "
            "ORDER BY ORDINAL_POSITION" % (db, name))]
        names = [c.name for c in columns]
        if not primary_key or not set(primary_key) <= set(names):
            raise RuntimeError('Audited table %s needs a primary key that is not excluded.' % name)
        if root_key not in primary_key:
            raise RuntimeError('RootKeyColumn %s must be part of the primary key of %s.' % (root_key, name))
        clash = set(names) & set(METADATA_NAMES + ['HistoryID'])
        if clash:
            raise RuntimeError('Audited table %s uses reserved history column names: %s' % (name, sorted(clash)))
        tables.append(AuditedTable(name, root_entity, root_key, columns, primary_key))
    return tables


def history_indexes(t):
    """name -> column list. ix_..._source serves the audit screen's default view (today's application
    changes) without scanning backfill and build rows."""
    lower = t.history.lower()
    return {
        'ix_' + lower + '_record': [*t.primary_key, 'HistoryID'],
        'ix_' + lower + '_validfrom': ['ValidFrom', 'HistoryID'],
        'ix_' + lower + '_changedby': ['ChangedByAccountID', 'ValidFrom'],
        'ix_' + lower + '_source': ['ChangeSource', 'ValidFrom'],
    }


def create_history_table(t):
    lower = t.history.lower()
    lines = ['  `HistoryID` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT']
    lines += ['  %s %s' % (q(c.name), c.definition()) for c in t.columns]
    lines += ['  %s %s' % (q(name), definition) for name, definition in METADATA_COLUMNS]
    lines += ['  PRIMARY KEY (`HistoryID`)', '  UNIQUE KEY %s (`PrevHistoryID`)' % q('uq_' + lower + '_prev')]
    lines += ['  KEY %s (%s)' % (q(name), ', '.join(q(c) for c in cols)) for name, cols in history_indexes(t).items()]
    lines += [
        "  CONSTRAINT %s CHECK (`ChangeType` IN ('INSERT','UPDATE','DELETE'))" % q('ck_' + lower + '_01'),
        '  CONSTRAINT %s CHECK (`ValidTo` IS NULL OR `ValidTo` >= `ValidFrom`)' % q('ck_' + lower + '_02'),
    ]
    return ('CREATE TABLE %s (\n%s\n) ENGINE=InnoDB COMMENT=%s' % (
        q(t.history), ',\n'.join(lines),
        "'History of %s. Generated by 060_history_tables.py; do not edit by hand.'" % t.name))


def baseline_versions(t):
    """Open a first version for rows that existed before the history table did."""
    cols = ', '.join(q(c.name) for c in t.columns)
    return ("INSERT INTO %s (%s, `ValidFrom`, `ChangeType`, `ActingSystem`, `ChangeSource`, `ChangeReason`) "
            "SELECT %s, UTC_TIMESTAMP(6), 'INSERT', SESSION_USER(), 'BASELINE', "
            "'Baseline version written when the history table was created' FROM %s" % (
                q(t.history), cols, cols, q(t.name)))


def column_changes(t, existing):
    """ALTER statements for columns the main table gained or changed since the last run."""
    statements = []
    previous = 'HistoryID'
    for c in t.columns:
        if c.name not in existing:
            statements.append('ALTER TABLE %s ADD COLUMN %s %s AFTER %s' % (
                q(t.history), q(c.name), c.definition(), q(previous)))
        elif existing[c.name].signature() != c.signature():
            statements.append('ALTER TABLE %s MODIFY COLUMN %s %s' % (q(t.history), q(c.name), c.definition()))
        previous = c.name
    return statements


def insert_version(t, row, change_type, prev, valid_to):
    cols = [q(c.name) for c in t.columns] + [q(n) for n in METADATA_NAMES]
    values = ['%s.%s' % (row, q(c.name)) for c in t.columns]
    values += [prev, 'v_now', valid_to, "'%s'" % change_type, VERSION_METADATA]
    return 'INSERT INTO %s (%s)\n    VALUES (%s);' % (q(t.history), ', '.join(cols), ', '.join(values))


def find_open_version(t):
    keys = ' AND '.join('%s = OLD.%s' % (q(k), q(k)) for k in t.primary_key)
    return ('SELECT MAX(`HistoryID`) INTO v_prev FROM %s WHERE %s AND `ValidTo` IS NULL;\n'
            '    UPDATE %s SET `ValidTo` = v_now WHERE `HistoryID` = v_prev;' % (q(t.history), keys, q(t.history)))


def unchanged(t, left, right):
    """True when no mirrored column differs. Text is compared as bytes so case changes count."""
    return ' AND '.join('CAST(%s.%s AS BINARY) <=> CAST(%s.%s AS BINARY)' % (left, q(c.name), right, q(c.name))
                        for c in t.columns)


def trigger_bodies(t):
    """(name, timing, event, table, body) for the capture and guard triggers of one table."""
    declare = 'DECLARE v_now DATETIME(6) DEFAULT UTC_TIMESTAMP(6);\n  DECLARE v_prev BIGINT UNSIGNED DEFAULT NULL;'
    after_insert = 'BEGIN\n  DECLARE v_now DATETIME(6) DEFAULT UTC_TIMESTAMP(6);\n  %s\nEND' % (
        insert_version(t, 'NEW', 'INSERT', 'NULL', 'NULL'))
    after_update = 'BEGIN\n  %s\n  IF NOT (%s) THEN\n    %s\n    %s\n  END IF;\nEND' % (
        declare, unchanged(t, 'NEW', 'OLD'), find_open_version(t), insert_version(t, 'NEW', 'UPDATE', 'v_prev', 'NULL'))
    after_delete = 'BEGIN\n  %s\n  %s\n  %s\nEND' % (
        declare, find_open_version(t), insert_version(t, 'OLD', 'DELETE', 'v_prev', 'v_now'))
    # Only closing an open version is allowed. Everything else about a version is permanent.
    frozen = unchanged(t, 'NEW', 'OLD') + ' AND ' + ' AND '.join(
        'NEW.%s <=> OLD.%s' % (q(n), q(n)) for n in ['HistoryID'] + [m for m in METADATA_NAMES if m != 'ValidTo'])
    guard_update = ("BEGIN\n  IF OLD.`ValidTo` IS NOT NULL OR NEW.`ValidTo` IS NULL OR NOT (%s) THEN\n"
                    "    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'forbidden:history_is_append_only';\n"
                    "  END IF;\nEND" % frozen)
    guard_delete = ("BEGIN\n  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'forbidden:history_is_append_only';\nEND")
    return [
        (t.trigger_name('ai'), 'AFTER', 'INSERT', t.name, after_insert),
        (t.trigger_name('au'), 'AFTER', 'UPDATE', t.name, after_update),
        (t.trigger_name('ad'), 'AFTER', 'DELETE', t.name, after_delete),
        (t.guard_name('bu'), 'BEFORE', 'UPDATE', t.history, guard_update),
        (t.guard_name('bd'), 'BEFORE', 'DELETE', t.history, guard_delete),
    ]


def normalize(text):
    return ' '.join((text or '').split())


def record_key(t, alias):
    return 'CONCAT_WS(\':\', %s)' % ', '.join('%s.%s' % (alias, q(k)) for k in t.primary_key)


def deleted_branch(t):
    return ("SELECT c.`ValidFrom`, c.`HistoryID`, %s, %s, %s, %s, '(record deleted)', NULL, NULL, "
            "c.`ChangeType`, c.`ChangedByAccountID`, c.`ActingSystem`, c.`ChangeSource`, c.`CorrelationID`, "
            "c.`ChangeReason` FROM %s c WHERE c.`ChangeType` = 'DELETE'" % (
                literal(t.name), record_key(t, 'c'), literal(t.root_entity), t.root_columns('c'), q(t.history)))


def attribute_list(t):
    return ' UNION ALL '.join('SELECT %s AS Attribute' % literal(c.name) for c in t.attributes)


def grid_branch(t, lag):
    """One table's part of the audit grid: one row per changed attribute per version."""
    if lag:
        # A row inserted again after a delete starts a new life, so it is not compared with the tombstone.
        prev = lambda c: 'h.%s' % q('lag_' + c.name)
        source = ('(SELECT x.*, %s FROM %s x WINDOW w AS (PARTITION BY %s ORDER BY x.`HistoryID`)) h' % (
            ', '.join("CASE WHEN LAG(x.`ChangeType`) OVER w = 'DELETE' THEN NULL ELSE LAG(x.%s) OVER w END AS %s"
                      % (q(c.name), q('lag_' + c.name)) for c in t.attributes),
            q(t.history), ', '.join('x.%s' % q(k) for k in t.primary_key)))
        cur = 'h'
    else:
        prev = lambda c: 'p.%s' % q(c.name)
        source = '%s c LEFT JOIN %s p ON p.`HistoryID` = c.`PrevHistoryID`' % (q(t.history), q(t.history))
        cur = 'c'
    old_value = ' '.join('WHEN %s THEN CAST(%s AS CHAR)' % (literal(c.name), prev(c)) for c in t.attributes)
    new_value = ' '.join('WHEN %s THEN CAST(%s.%s AS CHAR)' % (literal(c.name), cur, q(c.name)) for c in t.attributes)
    changed = ' '.join('WHEN %s THEN NOT (CAST(%s.%s AS BINARY) <=> CAST(%s AS BINARY))' % (
        literal(c.name), cur, q(c.name), prev(c)) for c in t.attributes)
    return ("SELECT {c}.`ValidFrom` AS EventTime, {c}.`HistoryID` AS HistoryID, {table} AS TableName, "
            "{key} AS RecordKey, {root} AS RootEntity, {root_columns}, a.Attribute AS Attribute, "
            "CASE a.Attribute {old} END AS OldValue, CASE a.Attribute {new} END AS NewValue, "
            "{c}.`ChangeType` AS ChangeType, {c}.`ChangedByAccountID` AS ChangedByAccountID, "
            "{c}.`ActingSystem` AS ActingSystem, {c}.`ChangeSource` AS ChangeSource, "
            "{c}.`CorrelationID` AS CorrelationID, {c}.`ChangeReason` AS ChangeReason "
            "FROM {source} JOIN ({attrs}) a ON {c}.`ChangeType` <> 'DELETE' AND CASE a.Attribute {changed} END"
            ).format(c=cur, table=literal(t.name), key=record_key(t, cur), root=literal(t.root_entity),
                     root_columns=t.root_columns(cur), old=old_value, new=new_value, source=source,
                     attrs=attribute_list(t), changed=changed)


def grid_view(tables, name, lag):
    branches = []
    for t in tables:
        if t.attributes:
            branches.append(grid_branch(t, lag))
        branches.append(deleted_branch(t))
    return ('CREATE OR REPLACE SQL SECURITY INVOKER VIEW %s AS\n%s' % (q(name), '\nUNION ALL\n'.join(branches)))


def plan(query, names):
    """Return the statements that bring history tables, triggers, grants and views up to date.
    Each item is (is_compound, sql); compound statements need a different client delimiter."""
    db, definer, runtime = names['DB'], names['DEFINER'], names['RUNTIME_ROLE']
    tables = read_configuration(query, db)
    statements = []
    existing_triggers = {}
    for name, timing, event, table, statement, trigger_definer in query(
            "SELECT TRIGGER_NAME, ACTION_TIMING, EVENT_MANIPULATION, EVENT_OBJECT_TABLE, ACTION_STATEMENT, DEFINER "
            "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = '%s'" % db):
        existing_triggers[name] = (timing, event, table, normalize(statement), trigger_definer)

    for t in tables:
        history_columns = {row[0]: Column(*row) for row in query(
            "SELECT COLUMN_NAME, COLUMN_TYPE, CHARACTER_SET_NAME, COLLATION_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = '%s' AND TABLE_NAME = '%s'" % (db, t.history))}
        if not history_columns:
            statements.append((False, create_history_table(t)))
            if query('SELECT COUNT(*) FROM %s' % q(t.name))[0][0] not in ('0', 0):
                statements.append((False, baseline_versions(t)))
        else:
            statements += [(False, s) for s in column_changes(t, history_columns)]
            present = {row[0] for row in query(
                "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = '%s' AND TABLE_NAME = '%s'"
                % (db, t.history))}
            for name, cols in history_indexes(t).items():
                if name not in present:
                    statements.append((False, 'ALTER TABLE %s ADD KEY %s (%s)' % (q(t.history), q(name), ', '.join(q(c) for c in cols))))
        for trigger, timing, event, table, body in trigger_bodies(t):
            wanted = (timing, event, table, normalize(body), definer + '@localhost')
            if existing_triggers.get(trigger) != wanted:
                if trigger in existing_triggers:
                    statements.append((False, 'DROP TRIGGER %s' % q(trigger)))
                statements.append((True, "CREATE DEFINER='%s'@'localhost' TRIGGER %s %s %s ON %s FOR EACH ROW\n%s" % (
                    definer, q(trigger), timing, event, q(table), body)))

    changed_schema = bool(statements)
    views = {'v_audit_grid': False, 'v_audit_grid_lag': True}
    for view, lag in views.items():
        rows = query("SELECT VIEW_DEFINITION FROM information_schema.VIEWS "
                     "WHERE TABLE_SCHEMA = '%s' AND TABLE_NAME = '%s'" % (db, view))
        definition = rows[0][0] if rows else ''
        columns = [row[0] for row in query("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '%s' "
                                           "AND TABLE_NAME = '%s' ORDER BY ORDINAL_POSITION" % (db, view))]
        expected = [literal(t.name) for t in tables] + [literal(c.name) for t in tables for c in t.attributes]
        if (changed_schema or not rows or columns != GRID_COLUMNS
                or any(token not in definition for token in expected)):
            statements.append((False, grid_view(tables, view, lag)))

    # Grants are idempotent, so they are always issued; they do not count as a schema change.
    grants = []
    for t in tables:
        grants.append("GRANT SELECT ON %s.%s TO '%s'" % (q(db), q(t.history), runtime))
        grants.append("GRANT INSERT, UPDATE (`ValidTo`) ON %s.%s TO '%s'@'localhost'" % (q(db), q(t.history), definer))
        grants.append("GRANT TRIGGER ON %s.%s TO '%s'@'localhost'" % (q(db), q(t.name), definer))
        # The append-only guard triggers live on the history table itself.
        grants.append("GRANT TRIGGER ON %s.%s TO '%s'@'localhost'" % (q(db), q(t.history), definer))
    for view in views:
        # SHOW VIEW lets the application explain queries on the view (the Control page's query plans).
        grants.append("GRANT SELECT, SHOW VIEW ON %s.%s TO '%s'" % (q(db), q(view), runtime))
    return statements, grants


def to_script(statements, grants):
    """Render statements for the mysql command-line client used by the build."""
    parts = ['-- Generated by database/01_schema/060_history_tables.py']
    for compound, sql in statements:
        parts.append('DELIMITER $$\n%s$$\nDELIMITER ;' % sql if compound else sql + ';')
    parts += [g + ';' for g in grants]
    return '\n'.join(parts) + '\n'


def generate(query, names):
    """Entry point for build/build_database.py. query(sql) returns rows as lists of strings or None."""
    statements, grants = plan(query, names)
    return to_script(statements, grants)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database', required=True)
    parser.add_argument('--apply', action='store_true', help='Run the statements instead of printing them.')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,19}', args.database):
        raise SystemExit('Database name must start with a letter and use at most 20 letters, digits or underscores.')
    import mysql.connector
    host = os.environ.get('DB_HOST', '127.0.0.1')
    settings = dict(host=host, port=int(os.environ.get('DB_PORT', '3306')), database=args.database,
                    user=os.environ.get('DB_ADMIN_USER', 'root'), autocommit=True)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        settings.update(ssl_ca=os.environ['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    password = os.environ.get('DB_ADMIN_PASSWORD')
    if password is None:
        password = getpass.getpass('MySQL build account password: ')
    connection = mysql.connector.connect(password=password, **settings)
    cursor = connection.cursor()
    cursor.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_bin")

    def query(sql):
        cursor.execute(sql)
        return [[None if v is None else str(v) for v in row] for row in cursor.fetchall()]

    db = args.database
    names = {'DB': db, 'DEFINER': db + '_definer', 'RUNTIME_ROLE': db + '_app_runtime'}
    statements, grants = plan(query, names)
    if not statements:
        print('-- History tables, triggers and audit grid views are already up to date.')
    for compound, sql in statements:
        print(sql + ';\n')
        if args.apply:
            cursor.execute(sql)
    if args.apply:
        for grant in grants:
            cursor.execute(grant)
        print('-- Applied %d statement(s).' % len(statements))
    connection.close()


if __name__ == '__main__':
    sys.exit(main())
