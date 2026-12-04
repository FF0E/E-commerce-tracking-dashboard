#!/usr/bin/env python3
"""Warehouse checks: the intraday sweep, the reporting database, and the Power BI pull.

Run against a fresh disposable build. The warehouse files go to a temporary folder. Changes in the
operational database are made through the public procedures with database sessions, as the
application and the activity simulator make them.
"""
import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal
import getpass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import uuid

import mysql.connector

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # the repository root, for the warehouse package
from warehouse import reports, sweep  # noqa: E402

STAFF, CUSTOMER = 2, 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disposable-db', required=True)
    args = parser.parse_args()
    db = args.disposable_db
    env = os.environ
    host, port = env.get('DB_HOST', '127.0.0.1'), int(env.get('DB_PORT', '3306'))
    admin_password = env['DB_ADMIN_PASSWORD'] if 'DB_ADMIN_PASSWORD' in env else getpass.getpass('MySQL build account password: ')
    app_password = env.get('DB_APP_PASSWORD') or getpass.getpass('MySQL application account password: ')
    etl_password = env.get('DB_ETL_PASSWORD') or getpass.getpass('MySQL warehouse sweep account password: ')
    work = Path(tempfile.mkdtemp(prefix='warehouse-test-'))
    connection = dict(host=host, port=port, database=db, autocommit=True)
    if host not in ('127.0.0.1', 'localhost', '::1'):
        connection.update(ssl_ca=env['DB_SSL_CA'], ssl_verify_cert=True, ssl_verify_identity=True)
    owner = mysql.connector.connect(user=env.get('DB_ADMIN_USER', 'root'), password=admin_password, **connection)
    app = mysql.connector.connect(user=db + '_app', password=app_password, **connection)

    def settings(password=etl_password):
        return sweep.Config(SimpleNamespace(db_name=db, db_host=host, db_port=port, db_ssl_ca=env.get('DB_SSL_CA'),
                                            etl_password=password, warehouse_dir=work))

    config = settings()
    passed = 0

    def check(name, condition):
        nonlocal passed
        if not condition:
            raise AssertionError(name)
        passed += 1
        print('PASS ' + name)

    def ods(sql, params=()):
        cursor = owner.cursor()
        cursor.execute(sql, params)
        rows = cursor.fetchall()
        cursor.close()
        return rows

    def call(name, *values):
        cursor = app.cursor(dictionary=True)
        cursor.execute('CALL %s(%s)' % (name, ','.join(['%s'] * len(values))), values)
        rows = []
        while True:
            if cursor.with_rows:
                rows.extend(cursor.fetchall())
            if not cursor.nextset():
                break
        cursor.close()
        return rows

    def session(account):
        token = secrets.token_hex(32)
        call('sp_open_session', account, token, 'BATCH', str(uuid.uuid4()))
        return token

    customer, staff = session(CUSTOMER), session(STAFF)

    def place(product, quantity=1):
        return call('sp_place_order', customer, str(uuid.uuid4()), 'wh-' + secrets.token_hex(6), 'Warehouse Test', '1 Test Street',
                    'Princeton', 'NJ', '08540', 'US', json.dumps([{'product_id': product, 'quantity': quantity}]))[0]['OrderID']

    def act(order, action, inputs=None):
        return call('sp_order_action', staff, str(uuid.uuid4()), order, action, json.dumps(inputs or {}))[0]

    def ship(order):
        act(order, 'MARK_READY')
        act(order, 'DISPATCH', {'carrier': 'UPS', 'tracking_number': 'WH' + secrets.token_hex(5).upper()})

    def warehouse(sql, params=None, path=None):
        """Query a warehouse file read-only, closing it again so the next sweep can write."""
        con = sweep.connect_duckdb(path or config.warehouse_path, read_only=True)
        try:
            return con.execute(sql, params or []).fetchall()
        finally:
            con.close()

    def core():
        return (warehouse('SELECT * FROM core_order ORDER BY OrderID'), warehouse('SELECT * FROM core_order_line ORDER BY OrderID, LineNumber'),
                warehouse('SELECT * FROM core_shipment ORDER BY OrderID'), warehouse('SELECT * FROM dim_product_history ORDER BY ProductKey'))

    def staged():
        return [warehouse('SELECT COUNT(*) FROM %s' % stage)[0][0] for _, stage, _ in sweep.SOURCES]

    def watermarks():
        return dict(warehouse('SELECT SourceTable, LastValidFrom FROM etl_watermark'))

    def ods_shipped():
        return ods("SELECT COUNT(DISTINCT l.OrderID), COUNT(*), COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice), 0), "
                   "COALESCE(SUM(l.Quantity*(l.AcceptedUnitPrice-l.AcceptedUnitCost)), 0) FROM OrderLine l "
                   "JOIN OrderHeader h ON h.OrderID=l.OrderID AND h.StatusCode='SHIPPED' JOIN Shipment s ON s.OrderID=l.OrderID")[0]

    try:
        # --- First sweep: the whole history -------------------------------------------------------------
        first = sweep.run_sweep(config, triggered_by='test')
        history = {table: ods('SELECT COUNT(*) FROM `%sHistory` WHERE ValidFrom <= %%s' % table, (first['window_to'],))[0][0]
                   for table, _, _ in sweep.SOURCES}
        check('T-81 the first sweep extracts every history row up to its fixed upper bound', first['extracted'] == history)
        live = [ods('SELECT COUNT(*) FROM %s' % t)[0][0] for t in ('OrderHeader', 'OrderLine', 'Shipment')]
        check('T-81 the core holds one current row per order, line and shipment',
              [warehouse('SELECT COUNT(*) FROM %s' % t)[0][0] for t in ('core_order', 'core_order_line', 'core_shipment')] == live)
        check('T-81 shipped orders and revenue reconcile with the same ODS snapshot', first['reconciliation'] == 'MATCH')
        check('T-81 every US order state maps to a sales region', first['orders_without_region'] == 0)
        landing = Path(first['landing'])
        with open(landing / 'OrderHeader.csv', newline='') as handle:
            rows = list(csv.reader(handle))
        check('T-90 each extract is landed as a CSV file before it is loaded',
              rows[0][:4] == ['SweepID', 'HistoryID', 'ValidFrom', 'ChangeType'] and len(rows) - 1 == first['extracted']['OrderHeader'])

        # --- Re-running changes nothing ----------------------------------------------------------------
        before = core()
        second = sweep.run_sweep(config, triggered_by='test')
        check('T-82 a sweep with nothing new leaves the core and the dimensions unchanged', core() == before and second['reconciliation'] == 'MATCH')
        check('T-82 the watermark is the fixed upper bound of the last successful sweep',
              set(watermarks().values()) == {second['window_to']} and second['window_to'] > first['window_to'])

        # --- Intraday changes: new orders, a cancellation, and a product that changes category -----------
        product, old_category, name, price, cost = ods("SELECT ProductID, CategoryCode, ProductName, CurrentUnitPrice, CurrentUnitCost "
                                                       "FROM Product WHERE ProductCode='P015'")[0]
        threshold = ods('SELECT LowStockThreshold FROM Inventory WHERE ProductID=%s', (product,))[0][0]
        new_category = ods("SELECT IndicatorValue FROM IndicatorValue WHERE IndicatorName='PRODUCT_CATEGORY' AND IsActive=1 "
                           "AND IndicatorValue<>%s ORDER BY DisplayOrder LIMIT 1", (old_category,))[0][0]
        call('sp_adjust_stock', staff, str(uuid.uuid4()), product, '20', 'Warehouse test delivery', 'wh-stock-' + secrets.token_hex(4))
        before_change = place(product, 2)
        ship(before_change)
        call('sp_update_product', staff, str(uuid.uuid4()), product, name, new_category, str(price), str(cost), str(threshold), '1')
        after_change = place(product, 3)
        ship(after_change)
        cancelled = place(product, 1)
        act(cancelled, 'CANCEL', {'reason': 'Warehouse test cancellation'})
        third = sweep.run_sweep(config, triggered_by='test')
        statuses = dict(warehouse('SELECT OrderID, StatusCode FROM core_order WHERE OrderID IN (?, ?, ?)', [before_change, after_change, cancelled]))
        check('T-83 the next sweep brings each new order in at its latest status',
              statuses == {before_change: 'SHIPPED', after_change: 'SHIPPED', cancelled: 'CANCELLED'} and third['reconciliation'] == 'MATCH')
        versions = warehouse('SELECT ProductKey, CategoryCode, ValidFrom, ValidTo, IsCurrent FROM dim_product_history WHERE ProductID=? '
                             'ORDER BY SourceHistoryID', [product])
        check('T-85 a category change adds a product version; the first version starts in 1900 and each ends where the next begins',
              versions[0][2] == datetime(1900, 1, 1) and all(a[3] == b[2] for a, b in zip(versions, versions[1:]))
              and versions[-1][1] == new_category and versions[-1][4] and versions[-1][3] is None and versions[-2][1] == old_category)
        attributed = dict(warehouse('SELECT f.OrderID, p.CategoryCode FROM fact_sales f JOIN dim_product p ON p.ProductKey=f.ProductKey '
                                    'WHERE f.OrderID IN (?, ?)', [before_change, after_change], path=config.reporting_path))
        check('T-85 each sale keeps the category the product had when it was dispatched',
              attributed == {before_change: old_category, after_change: new_category})

        # --- An older version never overwrites a newer one ---------------------------------------------
        before = core()
        con = sweep.connect_duckdb(config.warehouse_path)
        try:
            con.execute('BEGIN TRANSACTION')
            sweep.merge(con, first['sweep_id'])  # replay the first sweep's staged versions on top of newer data
            con.execute('COMMIT')
        finally:
            con.close()
        check('T-84 replaying an earlier sweep cannot roll the core back or duplicate a dimension version', core() == before)

        # --- A failed sweep changes nothing and loses nothing ------------------------------------------
        marks, counts = watermarks(), staged()
        try:
            sweep.run_sweep(settings('not-the-password'), triggered_by='test')
            failed = False
        except mysql.connector.Error:
            failed = True
        status = warehouse('SELECT Status FROM etl_sweep_log ORDER BY SweepID DESC LIMIT 1')[0][0]
        check('T-86 a sweep that cannot connect is logged as FAILED and moves no watermark',
              failed and status == 'FAILED' and watermarks() == marks and staged() == counts)
        latest = reports.status(config)['sweeps'][0]
        check('T-86 the status page still loads and shows why the sweep failed', latest[2] == 'FAILED' and 'denied' in (latest[7] or ''))
        late = place(product, 1)
        original_merge = sweep.merge

        def broken_merge(dw, sweep_id):
            raise RuntimeError('merge fixture failure')

        sweep.merge = broken_merge
        try:
            sweep.run_sweep(config, triggered_by='test')
            failed = False
        except RuntimeError:
            failed = True
        finally:
            sweep.merge = original_merge
        status, detail = warehouse('SELECT Status, Detail FROM etl_sweep_log ORDER BY SweepID DESC LIMIT 1')[0]
        check('T-86 a sweep that fails after loading rolls back the staged rows and keeps the watermarks',
              failed and status == 'FAILED' and 'merge fixture failure' in detail and watermarks() == marks and staged() == counts)
        recovered = sweep.run_sweep(config, triggered_by='test')
        check('T-86 the next sweep picks up the change the failed sweeps missed',
              warehouse('SELECT StatusCode FROM core_order WHERE OrderID=?', [late]) == [('PENDING',)] and recovered['reconciliation'] == 'MATCH')

        # --- The reporting database Power BI would import -------------------------------------------
        orders, lines, revenue, profit = ods_shipped()
        refresh = warehouse('SELECT SweepID, DataAsOf, FactRows FROM report_refresh', path=config.reporting_path)[0]
        check('T-87 the reporting database records the sweep and the time its data is as of',
              refresh[0] == recovered['sweep_id'] and refresh[1] == recovered['window_to'] and refresh[2] == lines)
        totals = warehouse('SELECT SUM(Orders), SUM(Revenue), SUM(Profit) FROM agg_sales_quarter_region', path=config.reporting_path)[0]
        check('T-87 the quarterly region report adds up to the ODS shipped orders, revenue and profit',
              totals == (orders, Decimal(revenue), Decimal(profit)))
        months = warehouse('SELECT SUM(Revenue) FROM agg_sales_month', path=config.reporting_path)[0][0]
        check('T-87 the monthly aggregate agrees with the fact table', months == Decimal(revenue))
        results = {name: reports.run_report(config, name) for name in reports.REPORTS}
        check('T-87 every report query runs against the read-only reporting database',
              all(r['ready'] and r['columns'] and r['refresh']['sweep_id'] == recovered['sweep_id'] for r in results.values()))
        info = reports.status(config)
        check('T-87 DuckDB stores each fact column compressed (columnar storage)',
              {row[0] for row in info['storage']} == {'OrderID', 'LineNumber', 'DateKey', 'ProductKey', 'CustomerID', 'StateCode', 'Carrier',
                                                      'Quantity', 'Revenue', 'Cost', 'Profit'} and all(row[1] for row in info['storage']))

        # --- The sweep's MySQL account can only read what the warehouse needs ------------------------
        etl = mysql.connector.connect(user=db + '_etl', password=etl_password, **connection)
        refused = []
        for statement in ('SELECT * FROM UserAccount', 'SELECT * FROM AppSession', 'UPDATE OrderHeader SET StatusCode=StatusCode',
                          'DELETE FROM OrderHeaderHistory', 'CALL sp_close_session(NULL)'):
            cursor = etl.cursor()
            try:
                cursor.execute(statement)
                cursor.fetchall()
            except mysql.connector.Error as exc:
                refused.append(exc.errno in (1142, 1143, 1370))
            finally:
                cursor.close()
        etl.close()
        check('T-88 the warehouse account cannot read accounts or sessions, change data, or run procedures', refused == [True] * 5)

        # --- The Power BI pull, as a person would run it ---------------------------------------------
        evidence = work / 'powerbi-pull.md'
        result = subprocess.run([sys.executable, '-m', 'warehouse.powerbi_pull', '--database', db, '--evidence', str(evidence)],
                                cwd=ROOT, env=dict(env, WAREHOUSE_DIR=str(work)), capture_output=True, text=True, timeout=120)
        text = evidence.read_text() if evidence.exists() else ''
        check('T-89 the Power BI pull prints every report with its data-as-of time and saves the evidence file',
              result.returncode == 0 and 'refreshed by sweep %s' % recovered['sweep_id'] in text
              and all(r['title'] in text for r in results.values()))
        print(f'{passed} warehouse checks passed against {db} at ' + datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
    finally:
        for token in (customer, staff):
            try:
                call('sp_close_session', token)
            except mysql.connector.Error:
                pass
        app.close()
        owner.close()


if __name__ == '__main__':
    main()
