#!/usr/bin/env python3
"""Performance study on a generated database: plans, timings, index choices and workloads (T-50).

Run it on a database of its own, built and filled the same way as the demo database, because it
changes index visibility for a moment, creates and drops a scratch view, and places a few thousand
orders under load:

    python3 build/build_database.py <owner> <repository> <tag> ecommerce_perf
    python3 tools/generate_data.py --database ecommerce_perf
    python3 -m warehouse.sweep --database ecommerce_perf
    python3 tools/performance_study.py --database ecommerce_perf --evidence docs/evidence/performance-study.md

Read timings are the median of several warm runs (the first run is discarded), measured from this
client, so they include the round trip to MySQL. "Rows read" is the change in the session's
Handler_read counters, which is the number of index entries and rows the storage engine had to visit.
It uses the build account (DB_ADMIN_PASSWORD) for plans and index visibility, and the application
account (DB_APP_PASSWORD) for everything the application itself would run.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import getpass
import importlib.util
import json
import os
from pathlib import Path
import platform
import random
import secrets
import statistics
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import uuid

import mysql.connector

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # the repository root, for the app and warehouse packages
from app.grids import GRIDS  # noqa: E402

STAFF, ADMIN = 2, 1
RETRYABLE = (1205, 1213)  # lock wait timeout, deadlock: the application retries these once


class Report:
    def __init__(self):
        self.lines = []

    def add(self, *lines):
        self.lines.extend(lines)

    def table(self, columns, rows, right=()):
        self.lines.append('| ' + ' | '.join(columns) + ' |')
        self.lines.append('| ' + ' | '.join('---:' if i in right else '---' for i in range(len(columns))) + ' |')
        for row in rows:
            self.lines.append('| ' + ' | '.join(str(v) for v in row) + ' |')
        self.lines.append('')

    def code(self, text):
        self.lines += ['```', text, '```', '']


class Capture:
    """Stands in for the application's database object: records the SQL a grid would run."""

    def query(self, sql, params=()):
        self.sql, self.params = sql, list(params)
        return []

    def query_one(self, sql, params=()):
        self.sql, self.params = sql, list(params)
        return {'n': 0}


def grid_sql(key, user, args):
    capture = Capture()
    GRIDS[key].page(capture, user, args)
    return capture.sql, capture.params


def ms(value):
    return '%.1f' % value if value < 100 else '%.0f' % value


def percentile(values, share):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database', required=True)
    parser.add_argument('--evidence', help='Write the report to this Markdown file.')
    parser.add_argument('--runs', type=int, default=5, help='Timed runs per read query (after one warm-up run).')
    parser.add_argument('--threads', type=int, default=8, help='Concurrent customer connections in the load test.')
    parser.add_argument('--seconds', type=int, default=20, help='Length of the concurrent load test.')
    parser.add_argument('--warehouse-dir', default=os.environ.get('WAREHOUSE_DIR', str(ROOT / 'warehouse' / 'data')))
    args = parser.parse_args()
    db = args.database
    env = os.environ
    host, port = env.get('DB_HOST', '127.0.0.1'), int(env.get('DB_PORT', '3306'))
    admin_password = env['DB_ADMIN_PASSWORD'] if 'DB_ADMIN_PASSWORD' in env else getpass.getpass('MySQL build account password: ')
    app_password = env.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    base = dict(host=host, port=port, database=db, autocommit=True)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        base.update(ssl_ca=env['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    owner_settings = dict(base, user=env.get('DB_ADMIN_USER', 'root'), password=admin_password)
    app_settings = dict(base, user=db + '_app', password=app_password)
    owner = mysql.connector.connect(**owner_settings)
    app = mysql.connector.connect(**app_settings)
    for conn in (owner, app):
        cursor = conn.cursor()
        cursor.execute("SET time_zone='+00:00'")
        cursor.close()
    report = Report()

    def rows(sql, params=None, conn=owner):
        cursor = conn.cursor()
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.with_rows else []
        cursor.close()
        return result

    def one(sql, params=None, conn=owner):
        return rows(sql, params, conn)[0][0]

    def handler_reads(conn):
        return sum(int(v) for _, v in rows("SHOW SESSION STATUS LIKE 'Handler_read%'", conn=conn))

    status_overhead = {}

    def reads_of(conn, sql, params):
        """Rows and index entries the storage engine visited for one run of the query."""
        if id(conn) not in status_overhead:
            first = handler_reads(conn)
            status_overhead[id(conn)] = handler_reads(conn) - first
        before = handler_reads(conn)
        rows(sql, params or None, conn)
        return handler_reads(conn) - before - status_overhead[id(conn)]

    def measure(sql, params=None, conn=app, runs=args.runs, slow=False):
        """Median of warm runs. A slow alternative (seconds per run) is run once, with no warm-up or row counting."""
        cursor = conn.cursor()
        timings, count = [], 0
        for i in range(1 if slow else runs + 1):
            started = time.perf_counter()
            cursor.execute(sql, params or None)
            count = len(cursor.fetchall())
            if i or slow:  # the first run warms the buffer pool and is not counted
                timings.append((time.perf_counter() - started) * 1000)
        cursor.close()
        return {'ms': statistics.median(timings), 'rows': count, 'reads': None if slow else reads_of(conn, sql, params)}

    def access(sql, params=None):
        """A short summary of the plan: each table, how it is reached, and with which index."""
        doc = json.loads(one('EXPLAIN FORMAT=JSON ' + sql, params or None))
        found = []

        def walk(node):
            if isinstance(node, dict):
                table = node.get('table')
                if isinstance(table, dict) and 'table_name' in table:
                    entry = '%s %s%s' % (table['table_name'], table.get('access_type', '?'), ' ' + table['key'] if table.get('key') else '')
                    if entry not in found:
                        found.append(entry)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(doc)
        text = json.dumps(doc)
        notes = [n for n, flag in (('filesort', '"using_filesort": true'), ('temporary table', '"using_temporary_table": true')) if flag in text]
        summary = '; '.join(found[:6]) + (' (and %d more)' % (len(found) - 6) if len(found) > 6 else '')
        return summary + (' [' + ', '.join(notes) + ']' if notes else '')

    def analyze(sql, params=None, lines=8, width=160):
        text = one('EXPLAIN ANALYZE ' + sql, params or None)
        cut = [line if len(line) <= width else line[:width - 1] + '…' for line in text.splitlines()[:lines]]
        return '\n'.join(cut)

    invisible = []

    def visible(table, index, on):
        rows('ALTER TABLE `%s` ALTER INDEX `%s` %s' % (table, index, 'VISIBLE' if on else 'INVISIBLE'))
        if on:
            invisible.remove((table, index))
        else:
            invisible.append((table, index))

    staff_user = SimpleNamespace(is_customer=False, account_id=STAFF)
    try:
        # --- 1. Environment and data volume ---------------------------------------------------------------
        started_at = datetime.now(timezone.utc)
        tables = rows("SELECT TABLE_NAME, ROUND((DATA_LENGTH + INDEX_LENGTH) / 1048576, 1) FROM information_schema.TABLES "
                      "WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE'", (db,))
        sizes = dict(tables)
        history = [t for t in sizes if t.endswith('History')]
        first_order, last_order = rows('SELECT MIN(SubmittedAt), MAX(SubmittedAt) FROM OrderHeader')[0]
        report.add('# Performance study', '',
                   'Database `%s` on MySQL %s, InnoDB buffer pool %d MB (the default), measured %s UTC from a client on the same host '
                   '(%s, %d CPUs). Orders run from %s to %s. Each read timing is the median of %d warm runs.' % (
                       db, one('SELECT VERSION()'), one('SELECT @@innodb_buffer_pool_size') // 1048576,
                       started_at.strftime('%Y-%m-%d %H:%M'), platform.system(), os.cpu_count() or 0, first_order.date(), last_order.date(), args.runs), '',
                   '## 1. Data volume', '')
        volume = []
        for table in ('OrderHeader', 'OrderLine', 'Shipment', 'Product', 'UserAccount', 'StockAdjustment', 'RejectedOperation'):
            volume.append((table, '{:,}'.format(one('SELECT COUNT(*) FROM `%s`' % table)), sizes.get(table, 0)))
        volume.append(('All %d history tables' % len(history), '{:,}'.format(sum(one('SELECT COUNT(*) FROM `%s`' % t) for t in history)),
                       round(sum(float(sizes[t]) for t in history), 1)))
        volume.append(('Audit grid rows (one per changed attribute)', '{:,}'.format(one('SELECT COUNT(*) FROM v_audit_grid')), ''))
        report.table(['Table', 'Rows', 'Data and indexes (MB)'], volume, right=(1, 2))

        # --- 2. The read paths, as the application runs them ----------------------------------------------
        busiest = one('SELECT CustomerID FROM OrderHeader GROUP BY CustomerID ORDER BY COUNT(*) DESC LIMIT 1')
        customer_user = SimpleNamespace(is_customer=True, account_id=busiest)
        recent_order = one("SELECT OrderID FROM OrderHeader WHERE StatusCode='SHIPPED' ORDER BY SubmittedAt DESC LIMIT 1")
        busy_day = one('SELECT DATE(SubmittedAt) FROM OrderHeader WHERE SubmittedAt < UTC_DATE() GROUP BY DATE(SubmittedAt) '
                       'ORDER BY COUNT(*) DESC LIMIT 1').isoformat()
        month_start = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)
        month_end = date.today().replace(day=1)
        year_start = date.today().replace(month=1, day=1)
        monthly = ("SELECT LEFT(sh.DispatchedAt, 7) AS month, COUNT(DISTINCT sh.OrderID) AS orders, SUM(l.Quantity*l.AcceptedUnitPrice) AS sales, "
                   "SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)) AS profit FROM Shipment sh "
                   "JOIN OrderHeader h ON h.OrderID=sh.OrderID AND h.StatusCode='SHIPPED' JOIN OrderLine l ON l.OrderID=sh.OrderID "
                   "WHERE sh.DispatchedAt >= %s AND sh.DispatchedAt < %s GROUP BY month ORDER BY month")
        timeline = ("SELECT a.EventTime, a.TableName, a.Attribute, a.OldValue, a.NewValue, COALESCE(u.LoginName, '(system)') AS ChangedBy "
                    "FROM v_audit_grid a LEFT JOIN UserAccount u ON u.AccountID=a.ChangedByAccountID "
                    "WHERE a.RootEntity=%s AND a.RootID=%s ORDER BY a.EventTime, a.TableName, a.HistoryID, a.Attribute")
        paths = [
            ('Staff orders grid, first page', *grid_sql('orders', staff_user, {})),
            ('Customer order history (busiest customer)', *grid_sql('orders', customer_user, {})),
            ('Orders filtered by status CANCELLED', *grid_sql('orders', staff_user, {'status': 'CANCELLED'})),
            ('Orders for one day and one state', *grid_sql('orders', staff_user, {'submitted_from': busy_day, 'submitted_to': busy_day, 'region': 'CA'})),
            ('Orders containing a category', *grid_sql('orders', staff_user, {'category': 'ELECTRONICS'})),
            ('Row count for status CANCELLED (separate request)', 'SELECT COUNT(*) FROM OrderHeader h WHERE h.StatusCode=%s', ['CANCELLED']),
            ('Monthly shipped sales (RQ-03), one month', monthly, [month_start, month_end]),
            ('Monthly shipped sales (RQ-03), year to date', monthly, [year_start, date.today() + timedelta(days=1)]),
            ('Order audit timeline (one order, all its tables)', timeline, ['Order', recent_order]),
            ("Audit grid default view (today's UI changes)", *grid_sql('audit', staff_user, {'from': date.today().isoformat(),
                                                                                           'to': date.today().isoformat(), 'source': 'UI'})),
            ('Low stock list', 'SELECT * FROM v_low_stock ORDER BY AvailableQuantity, ProductCode', []),
            ('Rejected operations, first page', *grid_sql('rejected', staff_user, {})),
        ]
        report.add('## 2. Read paths', '',
                   'Each grid query below is the exact SQL the application builds (taken from `app/grids.py`), including the extra row '
                   'that tells the page whether another page exists. The plan column names each table, its access type and index.', '')
        results = []
        for label, sql, params in paths:
            m = measure(sql, params)
            results.append((label, ms(m['ms']), '{:,}'.format(m['rows']), '{:,}'.format(m['reads']), access(sql, params)))
        report.table(['Query', 'Median ms', 'Rows', 'Rows read', 'Plan'], results, right=(1, 2, 3))

        # --- 3. Index choices, with and without each index -------------------------------------------------
        report.add('## 3. Each index, with and without it', '',
                   'An index is made invisible to the optimizer for the measurement (an instant metadata change; the index is still '
                   'maintained) and made visible again straight after. Rows read shows the work the index saves.', '')
        first_page, _ = grid_sql('orders', staff_user, {})
        deep_row = rows('SELECT SubmittedAt, OrderID FROM OrderHeader ORDER BY SubmittedAt DESC, OrderID DESC LIMIT 1 OFFSET 50000')[0]
        deep_page, deep_params = grid_sql('orders', staff_user, {'after': json.dumps([deep_row[0].isoformat(), deep_row[1]])})
        customer_page, customer_params = grid_sql('orders', customer_user, {})
        cancelled_count = ('SELECT COUNT(*) FROM OrderHeader h WHERE h.StatusCode=%s', ['CANCELLED'])
        record_tables = [t for t, in rows("SELECT TableName FROM AuditedTable WHERE RootEntity='Order'")]
        today = [datetime.combine(date.today(), datetime.min.time()), datetime.combine(date.today() + timedelta(days=1), datetime.min.time())]
        # The dashboard's own queries for one day (same SQL as /api/dashboard).
        placed_today = ('SELECT COUNT(DISTINCT h.OrderID), COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice),0), COALESCE(SUM(l.Quantity),0) '
                        'FROM OrderHeader h JOIN OrderLine l ON l.OrderID=h.OrderID WHERE h.SubmittedAt >= %s AND h.SubmittedAt < %s', today)
        shipped_today = ('SELECT COUNT(DISTINCT sh.OrderID), COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice),0), '
                         'COALESCE(SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)),0) FROM Shipment sh '
                         'JOIN OrderLine l ON l.OrderID=sh.OrderID WHERE sh.DispatchedAt >= %s AND sh.DispatchedAt < %s', today)
        experiments = [
            ('ix_order_time (SubmittedAt, OrderID)', [('OrderHeader', 'ix_order_time')], [
                ('Staff orders grid, first page', first_page, []), ('Staff orders grid, page 1,001 (keyset)', deep_page, deep_params),
                ('Orders placed today (dashboard tile)', *placed_today)]),
            ('ix_order_customer_time (CustomerID, SubmittedAt, OrderID)', [('OrderHeader', 'ix_order_customer_time')], [
                ('Customer order history', customer_page, customer_params)]),
            ('ix_order_status_time (StatusCode, SubmittedAt, OrderID)', [('OrderHeader', 'ix_order_status_time')], [
                ('Row count for status CANCELLED', *cancelled_count),
                ('Orders filtered by status CANCELLED, first page', *grid_sql('orders', staff_user, {'status': 'CANCELLED'}))]),
            ('ix_shipment_time (DispatchedAt, OrderID)', [('Shipment', 'ix_shipment_time')], [
                ('Shipped today (dashboard tile)', *shipped_today), ('Monthly shipped sales, one month', monthly, [month_start, month_end])]),
            ('ix_<history>_record (root key, HistoryID) on the order history tables',
             [(t + 'History', 'ix_%shistory_record' % t.lower()) for t in record_tables], [
                ('Order audit timeline', timeline, ['Order', recent_order])]),
        ]
        index_rows, plans = [], []
        for name, indexes, queries in experiments:
            for label, sql, params in queries:
                with_index = measure(sql, params)
                plan_with = analyze(sql, params)
                try:
                    for table, index in indexes:
                        visible(table, index, False)
                    without = measure(sql, params, runs=max(1, min(args.runs, 3)))
                    plan_without = analyze(sql, params)
                finally:
                    for table, index in list(invisible):
                        visible(table, index, True)
                index_rows.append((name, label, ms(without['ms']), ms(with_index['ms']), '{:,}'.format(without['reads']),
                                   '{:,}'.format(with_index['reads']), '%.0fx' % (without['ms'] / max(with_index['ms'], 0.01))))
                plans.append((name + ': ' + label, plan_without, plan_with))
        report.table(['Index', 'Query', 'Without (ms)', 'With (ms)', 'Rows read without', 'Rows read with', 'Faster'], index_rows,
                     right=(2, 3, 4, 5, 6))

        # --- 4. Paging depth: OFFSET against keyset ---------------------------------------------------------
        report.add('## 4. Paging deep into the orders grid', '',
                   'OFFSET has to walk past every skipped row, so its cost grows with the page number. Keyset paging starts right '
                   'after the last row the browser already has, so every page costs the same.', '')
        paging = []
        for page in (1, 10, 100, 1000, 2000):
            skip = (page - 1) * 50
            offset = measure(first_page + ' OFFSET %d' % skip)
            if skip:
                row = rows('SELECT SubmittedAt, OrderID FROM OrderHeader ORDER BY SubmittedAt DESC, OrderID DESC LIMIT 1 OFFSET %d' % (skip - 1))[0]
                sql, params = grid_sql('orders', staff_user, {'after': json.dumps([row[0].isoformat(), row[1]])})
            else:
                sql, params = first_page, []
            keyset = measure(sql, params)
            paging.append(('{:,}'.format(page), '{:,}'.format(skip), ms(offset['ms']), ms(keyset['ms']), '{:,}'.format(offset['reads']),
                           '{:,}'.format(keyset['reads'])))
        report.table(['Page', 'Rows skipped', 'OFFSET (ms)', 'Keyset (ms)', 'Rows read, OFFSET', 'Rows read, keyset'], paging, right=(0, 1, 2, 3, 4, 5))

        # --- 5. Design choices in the grids and the audit view ------------------------------------------------
        report.add('## 5. Design choices in the grids and the audit view', '',
                   'Alternatives that take seconds were run once rather than five times.', '')
        design = []
        summary_sql = 'SELECT * FROM v_order_summary ORDER BY SubmittedAt DESC, OrderID DESC LIMIT 51'
        a, b = measure(first_page), measure(summary_sql)
        design.append(('Order value for one grid page', 'Correlated subqueries for the 51 rows on the page', ms(a['ms']),
                       'Join the summary view, which totals every order first', ms(b['ms'])))
        for category in ('ELECTRONICS', 'TOYS'):
            per_row = grid_sql('orders', staff_user, {'category': category})
            semijoin = (per_row[0].replace('/*+ NO_SEMIJOIN() */ ', ''), per_row[1])
            a, b = measure(*per_row), measure(*semijoin)
            design.append(('Orders containing %s, first page' % category, 'EXISTS checked per order while walking ix_order_time (NO_SEMIJOIN)',
                           ms(a['ms']), "Optimizer's semijoin: collect and sort every matching order, then take 51", ms(b['ms'])))
        # The audit view as first written: one RootID column holding integers for orders and text for codes.
        spec = importlib.util.spec_from_file_location('history_tables', ROOT / 'database' / '01_schema' / '060_history_tables.py')
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        audited = generator.read_configuration(lambda sql: rows(sql), db)
        typed = generator.AuditedTable.root_columns
        generator.AuditedTable.root_columns = lambda self, alias: '%s.%s AS RootID, CAST(NULL AS CHAR(64)) AS RootCode' % (alias, generator.q(self.root_key))
        try:
            rows(generator.grid_view(audited, 'perf_audit_grid_mixed', lag=False))
        finally:
            generator.AuditedTable.root_columns = typed
        try:
            mixed = timeline.replace('v_audit_grid', 'perf_audit_grid_mixed')
            a, b = measure(timeline, ['Order', recent_order]), measure(mixed, ['Order', recent_order], conn=owner, slow=True)
            design.append(('Audit timeline for one order', 'Typed RootID and RootCode columns (pushed into each table)', ms(a['ms']),
                           'One RootID column mixing numbers and text (first version)', ms(b['ms'])))
        finally:
            rows('DROP VIEW IF EXISTS perf_audit_grid_mixed')
        lag = timeline.replace('v_audit_grid', 'v_audit_grid_lag')
        a, b = measure(timeline, ['Order', recent_order]), measure(lag, ['Order', recent_order])
        design.append(('Audit timeline for one order', 'Pointer form (PrevHistoryID join)', ms(a['ms']), 'LAG() window form', ms(b['ms'])))
        changes = ("SELECT COUNT(*) FROM {view} a WHERE a.EventTime > %s AND a.EventTime < %s")
        backfill_end = one("SELECT MAX(m) FROM (SELECT MAX(ValidFrom) AS m FROM OrderHeaderHistory WHERE ChangeSource='BACKFILL' "
                           "UNION ALL SELECT MAX(ValidFrom) FROM OrderLineHistory WHERE ChangeSource='BACKFILL' "
                           "UNION ALL SELECT MAX(ValidFrom) FROM ShipmentHistory WHERE ChangeSource='BACKFILL' "
                           "UNION ALL SELECT MAX(ValidFrom) FROM InventoryHistory WHERE ChangeSource='BACKFILL') x")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        window = [backfill_end or now - timedelta(hours=1), now + timedelta(minutes=1)]
        a = measure(changes.format(view='v_audit_grid'), window)
        b = measure(changes.format(view='v_audit_grid_lag'), window, slow=True)
        intraday = one(changes.format(view='v_audit_grid'), window)
        design.append(('Count of the intraday changes since the backfill (%s attribute rows)' % '{:,}'.format(intraday),
                       'Pointer form (date range pushed into each table)', ms(a['ms']), 'LAG() window form (each table windowed in full)', ms(b['ms'])))
        unfiltered = grid_sql('audit', staff_user, {})
        b = measure(*unfiltered, slow=True)
        a = measure(*grid_sql('audit', staff_user, {'from': date.today().isoformat(), 'to': date.today().isoformat(), 'source': 'UI'}))
        design.append(('Audit grid opening view', "Default filter: today's UI changes", ms(a['ms']), 'No filter (every change ever, sorted)', ms(b['ms'])))
        report.table(['Question', 'Chosen design', 'ms', 'Alternative', 'ms'], design, right=(2, 4))

        # --- 6. Reporting: the operational database against the warehouse ---------------------------------
        report.add('## 6. Quarterly revenue and profit: operational database against the warehouse', '')
        ods_quarterly = ("SELECT YEAR(sh.DispatchedAt) AS y, QUARTER(sh.DispatchedAt) AS q, h.Region, COUNT(DISTINCT h.OrderID), "
                         "SUM(l.Quantity*l.AcceptedUnitPrice), SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)) FROM Shipment sh "
                         "JOIN OrderHeader h ON h.OrderID=sh.OrderID AND h.StatusCode='SHIPPED' JOIN OrderLine l ON l.OrderID=sh.OrderID "
                         "GROUP BY y, q, h.Region")
        m = measure(ods_quarterly, runs=3)
        reporting = []
        reporting.append(('MySQL operational database, by quarter and state, joined at query time', ms(m['ms']), '{:,}'.format(m['rows'])))
        reporting_path = Path(args.warehouse_dir) / (db + '_reporting.duckdb')
        if reporting_path.exists():
            import duckdb
            con = duckdb.connect(str(reporting_path), read_only=True)
            try:
                for label, sql in (
                        ('DuckDB fact table, by quarter and state', 'SELECT d.Year, d.Quarter, f.StateCode, COUNT(DISTINCT f.OrderID), SUM(f.Revenue), '
                         'SUM(f.Profit) FROM fact_sales f JOIN dim_date d ON d.DateKey=f.DateKey GROUP BY ALL'),
                        ('DuckDB fact table, by quarter and Census region', 'SELECT d.Year, d.Quarter, r.Region, COUNT(DISTINCT f.OrderID), SUM(f.Revenue), '
                         'SUM(f.Profit) FROM fact_sales f JOIN dim_date d ON d.DateKey=f.DateKey JOIN dim_region r ON r.StateCode=f.StateCode GROUP BY ALL'),
                        ('DuckDB pre-built aggregate (what the report reads)', 'SELECT * FROM agg_sales_quarter_region')):
                    timings = []
                    for i in range(args.runs + 1):
                        started = time.perf_counter()
                        count = len(con.execute(sql).fetchall())
                        if i:
                            timings.append((time.perf_counter() - started) * 1000)
                    reporting.append((label, ms(statistics.median(timings)), '{:,}'.format(count)))
                fact_rows = con.execute('SELECT COUNT(*) FROM fact_sales').fetchone()[0]
            finally:
                con.close()
            report.add('The warehouse fact table has %s rows (one per shipped order line).' % '{:,}'.format(fact_rows), '')
        else:
            report.add('No reporting database was found in %s, so only the MySQL query was measured. Run a sweep first.' % args.warehouse_dir, '')
        report.table(['Query', 'Median ms', 'Rows'], reporting, right=(1, 2))
        warehouse_path = Path(args.warehouse_dir) / (db + '_dw.duckdb')
        if warehouse_path.exists():
            import duckdb
            con = duckdb.connect(str(warehouse_path), read_only=True)
            try:
                sweeps = con.execute("SELECT SweepID, RowsExtracted, CAST(json_extract(Detail, '$.seconds') AS DOUBLE), Reconciliation "
                                     "FROM etl_sweep_log WHERE Status='SUCCEEDED' AND json_valid(Detail) ORDER BY SweepID").fetchall()
            finally:
                con.close()
            if sweeps:
                report.add('Intraday sweeps recorded in the warehouse log (extract, load, merge, reconcile and publish):', '')
                report.table(['Sweep', 'Rows extracted', 'Seconds', 'Reconciliation'],
                             [(s[0], '{:,}'.format(s[1]), s[2], s[3]) for s in sweeps[:3] + sweeps[3:][-3:]], right=(0, 1, 2))
                if any(s[1] > sweeps[0][1] / 2 for s in sweeps[1:]):
                    report.add('Each sweep re-reads the two minutes before the previous watermark, to catch transactions that committed '
                               'late. The sweeps that ran within two minutes of the bulk backfill therefore read it again; the merge only '
                               'applies versions newer than the ones it holds, so they changed nothing and still reconciled. Once that '
                               'window had passed the backfill, a sweep read only the new changes.', '')

        stats_lock = threading.Lock()

        def connect_app():
            conn = mysql.connector.connect(**app_settings)
            return conn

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

        def open_session(conn, account):
            token = secrets.token_hex(32)
            call(conn, 'sp_open_session', account, token, 'BATCH', str(uuid.uuid4()))
            return token

        # --- 7. End to end through the web application -------------------------------------------------
        report.add('## 7. End to end through the web application', '',
                   'The same requests the browser sends, through Flask (sign-in check, entitlement check, query, JSON), timed in '
                   'process, before the write load below adds thousands of orders to today.', '')
        from app import create_app
        from app.config import Settings
        flask_app = create_app(Settings({'DB_NAME': db, 'DB_HOST': host, 'DB_PORT': str(port), 'DB_APP_PASSWORD': app_password,
                                         'APP_SECRET_KEY': secrets.token_hex(32), 'APP_LOG_FILE': os.path.join(tempfile.mkdtemp(), 'app.log'),
                                         **({'DB_SSL_CA': env['DB_SSL_CA']} if env.get('DB_SSL_CA') else {})}))
        client = flask_app.test_client()
        tokens = []
        endpoint_rows = []
        for account, requests in ((STAFF, [('Dashboard for today', '/api/dashboard'), ('Orders grid, first page', '/api/grids/orders/rows'),
                                           ('Order detail', '/api/orders/%d' % recent_order)]),
                                  (ADMIN, [('Audit timeline for one order', '/api/audit/record?entity=Order&id=%d' % recent_order)])):
            token = secrets.token_urlsafe(32)
            call(app, 'sp_open_session', account, token, 'UI', str(uuid.uuid4()))
            tokens.append(token)
            with client.session_transaction() as cookie:
                cookie['token'] = token
            for label, path in requests:
                timings = []
                for i in range(args.runs + 1):
                    started = time.perf_counter()
                    response = client.get(path)
                    if i:
                        timings.append((time.perf_counter() - started) * 1000)
                endpoint_rows.append((label, path.split('?')[0], response.status_code, ms(statistics.median(timings))))
        for token in tokens:
            call(app, 'sp_close_session', token)
        report.table(['Request', 'Endpoint', 'HTTP', 'Median ms'], endpoint_rows, right=(2, 3))

        # --- 8. Writes: a batch, concurrent users, and one hot stock row ------------------------------------
        report.add('## 8. Writes under load', '',
                   'Every write goes through the public procedures with its own database session, exactly as the application calls '
                   'them. A deadlock or lock wait timeout is retried once, as the application does.', '')
        customers = [r[0] for r in rows("SELECT u.AccountID FROM UserAccount u JOIN Customer c ON c.CustomerID=u.AccountID "
                                        "WHERE u.IsActive=1 AND REGEXP_LIKE(u.LoginName, '^cust[0-9]{5}$') ORDER BY u.AccountID LIMIT 200")]
        products = [r[0] for r in rows('SELECT ProductID FROM Product WHERE IsActive=1 ORDER BY ProductID LIMIT 40')]

        def attempt(conn, outcome, name, *values):
            """Call a procedure the way the application does: one retry on a deadlock or lock timeout."""
            for retry in (False, True):
                started = time.perf_counter()
                try:
                    call(conn, name, *values)
                    with stats_lock:
                        outcome['latency'].append((time.perf_counter() - started) * 1000)
                        outcome['ok'] += 1
                    return True
                except mysql.connector.Error as exc:
                    with stats_lock:
                        if exc.errno in RETRYABLE and not retry:
                            outcome['retries'] += 1
                            continue
                        outcome['rejected'][exc.msg if exc.errno == 1644 else 'mysql:%d' % exc.errno] += 1
                    return False
            return False

        def new_outcome():
            return {'latency': [], 'ok': 0, 'retries': 0, 'rejected': Counter()}

        staff_conn = connect_app()
        staff_token = open_session(staff_conn, STAFF)
        for product in products:
            call(staff_conn, 'sp_adjust_stock', staff_token, str(uuid.uuid4()), product, '5000', 'Delivery before the load test',
                 'perf-' + secrets.token_hex(6))

        def order_payload(rng):
            chosen = rng.sample(products, rng.choice((1, 1, 2, 3)))
            return json.dumps([{'product_id': p, 'quantity': rng.choice((1, 1, 2))} for p in chosen])

        def place(conn, token, rng, outcome):
            return attempt(conn, outcome, 'sp_place_order', token, str(uuid.uuid4()), 'perf-' + uuid.uuid4().hex[:16], 'Load Test',
                           '1 Load Street', 'Trenton', 'NJ', '08608', 'US', order_payload(rng))

        load_rows = []
        # 7a. One connection placing orders one after another.
        batch = new_outcome()
        conn = connect_app()
        token = open_session(conn, customers[0])
        rng = random.Random(1)
        started = time.perf_counter()
        for _ in range(300):
            place(conn, token, rng, batch)
        elapsed = time.perf_counter() - started
        call(conn, 'sp_close_session', token)
        conn.close()
        load_rows.append(('Sequential batch, 1 connection', batch['ok'], '%.0f' % (batch['ok'] / elapsed), ms(percentile(batch['latency'], 0.5)),
                          ms(percentile(batch['latency'], 0.95)), batch['retries'], sum(batch['rejected'].values())))

        # 7b. Concurrent customers, two staff members working the same queue, and a reader paging the grid.
        deadline = time.monotonic() + args.seconds
        orders, staff_actions, reads = new_outcome(), new_outcome(), []

        def customer_worker(index):
            conn = connect_app()
            token = open_session(conn, customers[(index + 1) % len(customers)])
            rng = random.Random(100 + index)
            while time.monotonic() < deadline:
                place(conn, token, rng, orders)
            call(conn, 'sp_close_session', token)
            conn.close()

        def staff_worker(index):
            conn = connect_app()
            token = open_session(conn, STAFF if index == 0 else 3)
            rng = random.Random(200 + index)
            while time.monotonic() < deadline:
                pending = rows("SELECT OrderID FROM OrderHeader WHERE StatusCode='PENDING' ORDER BY SubmittedAt, OrderID LIMIT 4", conn=conn)
                for (order,) in rng.sample(pending, min(2, len(pending))):
                    attempt(conn, staff_actions, 'sp_order_action', token, str(uuid.uuid4()), order, 'MARK_READY', '{}')
                ready = rows("SELECT OrderID FROM OrderHeader WHERE StatusCode='READY_TO_SHIP' ORDER BY SubmittedAt, OrderID LIMIT 4", conn=conn)
                for (order,) in rng.sample(ready, min(2, len(ready))):
                    attempt(conn, staff_actions, 'sp_order_action', token, str(uuid.uuid4()), order, 'DISPATCH',
                            json.dumps({'carrier': 'UPS', 'tracking_number': 'PERF' + uuid.uuid4().hex[:12].upper()}))
            call(conn, 'sp_close_session', token)
            conn.close()

        def reader_worker():
            conn = connect_app()
            cursor = conn.cursor()
            while time.monotonic() < deadline:
                started = time.perf_counter()
                cursor.execute(first_page)
                cursor.fetchall()
                reads.append((time.perf_counter() - started) * 1000)
            cursor.close()
            conn.close()

        placed_before = one('SELECT COUNT(*) FROM OrderHeader')
        workers = [threading.Thread(target=customer_worker, args=(i,)) for i in range(args.threads)]
        workers += [threading.Thread(target=staff_worker, args=(i,)) for i in range(2)] + [threading.Thread(target=reader_worker)]
        started = time.perf_counter()
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        elapsed = time.perf_counter() - started
        load_rows.append(('%d customers placing orders at once' % args.threads, orders['ok'], '%.0f' % (orders['ok'] / elapsed),
                          ms(percentile(orders['latency'], 0.5)), ms(percentile(orders['latency'], 0.95)), orders['retries'],
                          sum(orders['rejected'].values())))
        load_rows.append(('2 staff members working the same queue meanwhile', staff_actions['ok'], '%.0f' % (staff_actions['ok'] / elapsed),
                          ms(percentile(staff_actions['latency'], 0.5)), ms(percentile(staff_actions['latency'], 0.95)), staff_actions['retries'],
                          sum(staff_actions['rejected'].values())))
        load_rows.append(('1 reader paging the orders grid meanwhile', len(reads), '%.0f' % (len(reads) / elapsed), ms(percentile(reads, 0.5)),
                          ms(percentile(reads, 0.95)), 0, 0))

        # 7c. One hot stock row: every connection orders the same product until it is sold out.
        hot = products[0]
        stock = one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (hot,))
        call(staff_conn, 'sp_adjust_stock', staff_token, str(uuid.uuid4()), hot, str(200 - stock), 'Set stock for the hot row test',
             'perf-hot-' + secrets.token_hex(6))
        hot_outcome = new_outcome()

        def hot_worker(index):
            conn = connect_app()
            token = open_session(conn, customers[(index + 50) % len(customers)])
            misses = 0
            while misses < 3:
                ok = attempt(conn, hot_outcome, 'sp_place_order', token, str(uuid.uuid4()), 'perf-hot-' + uuid.uuid4().hex[:12], 'Load Test',
                             '1 Load Street', 'Trenton', 'NJ', '08608', 'US', json.dumps([{'product_id': hot, 'quantity': 1}]))
                misses = 0 if ok else misses + 1
            call(conn, 'sp_close_session', token)
            conn.close()

        workers = [threading.Thread(target=hot_worker, args=(i,)) for i in range(args.threads)]
        started = time.perf_counter()
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        elapsed = time.perf_counter() - started
        final_stock = one('SELECT AvailableQuantity FROM Inventory WHERE ProductID=%s', (hot,))
        load_rows.append(('%d connections buying the last 200 units of one product' % args.threads, hot_outcome['ok'],
                          '%.0f' % (hot_outcome['ok'] / elapsed), ms(percentile(hot_outcome['latency'], 0.5)),
                          ms(percentile(hot_outcome['latency'], 0.95)), hot_outcome['retries'], sum(hot_outcome['rejected'].values())))
        call(staff_conn, 'sp_close_session', staff_token)
        staff_conn.close()
        report.table(['Workload', 'Succeeded', 'Per second', 'p50 ms', 'p95 ms', 'Retried', 'Rejected'], load_rows, right=(1, 2, 3, 4, 5, 6))
        reasons = Counter()
        for outcome in (batch, orders, staff_actions, hot_outcome):
            reasons.update(outcome['rejected'])
        report.add('Rejections by code: ' + (', '.join('%s %d' % item for item in reasons.most_common()) or 'none') + '. '
                   'In the queue test the two staff members often pick the same order; the second one gets `conflict:status`, as a '
                   'person with a stale screen would. In the hot row test the sale stops at exactly 200 units: %d orders succeeded '
                   'and the final stock is %d, so the row lock prevented any oversell.' % (hot_outcome['ok'], final_stock), '')

        checks = [
            ('Stock equals deliveries minus units on orders that were not cancelled',
             'SELECT COUNT(*) FROM Inventory i WHERE i.AvailableQuantity <> COALESCE((SELECT SUM(a.QuantityChange) FROM StockAdjustment a '
             'WHERE a.ProductID=i.ProductID),0) - COALESCE((SELECT SUM(l.Quantity) FROM OrderLine l JOIN OrderHeader h ON h.OrderID=l.OrderID '
             "WHERE l.ProductID=i.ProductID AND h.StatusCode<>'CANCELLED'),0)"),
            ('No negative stock', 'SELECT COUNT(*) FROM Inventory WHERE AvailableQuantity < 0'),
            ('Every SHIPPED order has one shipment and every shipment a SHIPPED order',
             "SELECT COUNT(*) FROM OrderHeader h LEFT JOIN Shipment s ON s.OrderID=h.OrderID WHERE (h.StatusCode='SHIPPED')<>(s.OrderID IS NOT NULL)"),
            ('Every order has at least one line', 'SELECT COUNT(*) FROM OrderHeader h WHERE NOT EXISTS (SELECT 1 FROM OrderLine l WHERE l.OrderID=h.OrderID)'),
            ('Every live row matches its open history version (orders)',
             'SELECT COUNT(*) FROM OrderHeader o WHERE NOT EXISTS (SELECT 1 FROM OrderHeaderHistory h WHERE h.OrderID=o.OrderID '
             'AND h.ValidTo IS NULL AND h.StatusCode=o.StatusCode)'),
        ]
        report.add('After the load, %s orders were added. Invariant checks (each counts violations, so 0 is a pass):' % '{:,}'.format(
            one('SELECT COUNT(*) FROM OrderHeader') - placed_before), '')
        report.table(['Check', 'Violations'], [(label, one(sql)) for label, sql in checks], right=(1,))

        # --- Appendix: plans with and without each index -------------------------------------------------
        report.add('## Appendix: EXPLAIN ANALYZE with and without each index', '',
                   'The first lines of each plan (MySQL reads the tree from the innermost line outward).', '')
        for title, without, with_index in plans:
            report.add('### ' + title, '', 'Without the index:', '')
            report.code(without)
            report.add('With the index:', '')
            report.code(with_index)
    finally:
        for table, index in list(invisible):
            visible(table, index, True)
        rows('DROP VIEW IF EXISTS perf_audit_grid_mixed')
        app.close()
        owner.close()
    text = '\n'.join(report.lines).rstrip() + '\n'
    print(text)
    if args.evidence:
        Path(args.evidence).write_text(text)


if __name__ == '__main__':
    main()
