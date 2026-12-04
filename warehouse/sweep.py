"""The intraday sweep: ODS history tables -> DuckDB warehouse -> reporting database.

Every run:
 1. opens one consistent, read-only snapshot of the ODS with the warehouse's own MySQL account,
 2. reads each source table's watermark (the newest ValidFrom already swept) and extracts the history
    rows with  watermark - lookback < ValidFrom <= sweep start.  The fixed upper bound means a row
    committed during the sweep is left for the next one, and the two-minute lookback picks up a
    transaction that started before the last sweep but committed after it,
 3. lands each extract as a CSV file (the raw landing zone) and copies it into the staging tables,
 4. merges the newest version of every key into the core tables. A merge only replaces a row with a
    newer version, so re-running a sweep or overlapping windows never duplicates or rolls back data,
 5. adds new versions to the product and customer dimensions (type 2 history),
 6. reconciles shipped orders and revenue with the same ODS snapshot,
 7. advances the watermarks in the same transaction, only when everything above succeeded, and
 8. rebuilds the reporting database (star schema and aggregates) that Power BI would import.

    python3 -m warehouse.sweep --database ecommerce_demo              (one sweep)
    python3 -m warehouse.sweep --database ecommerce_demo --every 900  (every 15 minutes until stopped)
"""
import argparse
import csv
import datetime as dt
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time

import duckdb
import mysql.connector

HERE = Path(__file__).resolve().parent
LOCK = threading.Lock()  # one warehouse writer per process
LOOKBACK = dt.timedelta(minutes=2)
EPOCH = dt.datetime(1970, 1, 1)
KEEP_LANDING = 20  # landing folders kept for replay and inspection

# Source table, staging table, and the columns the warehouse needs (no names, e-mails or addresses
# beyond what reporting uses).
SOURCES = [
    ('OrderHeader', 'stg_order_header', ['OrderID', 'CustomerID', 'SubmittedAt', 'StatusCode', 'Region', 'Country', 'CancelledAt']),
    ('OrderLine', 'stg_order_line', ['OrderID', 'LineNumber', 'ProductID', 'Quantity', 'AcceptedUnitPrice', 'AcceptedUnitCost']),
    ('Shipment', 'stg_shipment', ['OrderID', 'Carrier', 'DispatchedAt']),
    ('Product', 'stg_product', ['ProductID', 'ProductCode', 'ProductName', 'CategoryCode', 'CurrentUnitPrice', 'CurrentUnitCost', 'IsActive']),
    ('Customer', 'stg_customer', ['CustomerID', 'CustomerName']),
]


class Config:
    """Connection settings, from the web application's settings or from the environment."""

    def __init__(self, source=None):
        env = os.environ
        self.db_name = getattr(source, 'db_name', None) or env.get('DB_NAME', 'ecommerce_demo')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,19}', self.db_name):
            raise ValueError('Database name must start with a letter and use at most 20 letters, digits or underscores.')
        self.db_host = getattr(source, 'db_host', None) or env.get('DB_HOST', '127.0.0.1')
        self.db_port = int(getattr(source, 'db_port', None) or env.get('DB_PORT', '3306'))
        self.db_ssl_ca = getattr(source, 'db_ssl_ca', None) or env.get('DB_SSL_CA')
        self.etl_user = getattr(source, 'etl_user', None) or env.get('DB_ETL_USER', self.db_name + '_etl')
        self.etl_password = getattr(source, 'etl_password', None) or env.get('DB_ETL_PASSWORD')
        self.warehouse_dir = Path(getattr(source, 'warehouse_dir', None) or env.get('WAREHOUSE_DIR', HERE / 'data'))
        # Only the command line may prompt for a password; a sweep started from the web app must not wait on a terminal.
        self.interactive = source is None

    @property
    def warehouse_path(self):
        return self.warehouse_dir / (self.db_name + '_dw.duckdb')

    @property
    def reporting_path(self):
        return self.warehouse_dir / (self.db_name + '_reporting.duckdb')

    @property
    def landing_dir(self):
        return self.warehouse_dir / 'landing' / self.db_name

    def ods_connection(self):
        if not self.etl_password:
            if not self.interactive:
                raise ValueError('Set DB_ETL_PASSWORD so the sweep can connect to the operational database.')
            self.etl_password = getpass.getpass('MySQL warehouse sweep account password: ')
        settings = dict(host=self.db_host, port=self.db_port, database=self.db_name, user=self.etl_user,
                        password=self.etl_password, connection_timeout=10)
        if self.db_host not in ('127.0.0.1', 'localhost', '::1'):
            settings.update(ssl_ca=self.db_ssl_ca, ssl_verify_cert=True, ssl_verify_identity=True)
        return mysql.connector.connect(**settings)


def connect_duckdb(path, read_only=False, attempts=5):
    """Open a DuckDB file, waiting briefly if another process holds its write lock."""
    for attempt in range(attempts):
        try:
            return duckdb.connect(str(path), read_only=read_only)
        except duckdb.IOException:
            if attempt == attempts - 1:
                raise
            time.sleep(1)


def quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def run_sweep(source_config=None, triggered_by='cli'):
    """Run one sweep and return its summary. Safe to call from the web application."""
    config = source_config if isinstance(source_config, Config) else Config(source_config)
    with LOCK:
        return _sweep(config, triggered_by)


def _sweep(config, triggered_by):
    started = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    config.warehouse_dir.mkdir(parents=True, exist_ok=True)
    dw = connect_duckdb(config.warehouse_path)
    try:
        dw.execute((HERE / 'schema_warehouse.sql').read_text())
        sweep_id = dw.execute("SELECT nextval('seq_sweep')").fetchone()[0]
        dw.execute('INSERT INTO etl_sweep_log (SweepID, StartedAt, Status, TriggeredBy) VALUES (?, ?, ?, ?)',
                   (sweep_id, started, 'RUNNING', triggered_by))
        try:
            summary = _extract_and_merge(config, dw, sweep_id)
        except Exception as exc:
            try:
                dw.execute('ROLLBACK')
            except duckdb.Error:
                pass
            dw.execute('UPDATE etl_sweep_log SET FinishedAt=?, Status=?, Detail=? WHERE SweepID=?',
                       (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), 'FAILED', json.dumps({'error': str(exc)[:500]}), sweep_id))
            raise
        summary['published'] = publish(dw, config, sweep_id, summary['window_to'])
        _prune_landing(config)
        summary['seconds'] = round((dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - started).total_seconds(), 2)
        dw.execute('UPDATE etl_sweep_log SET Detail=? WHERE SweepID=?', (json.dumps(summary, default=str), sweep_id))
        return summary
    finally:
        dw.close()


def _extract_and_merge(config, dw, sweep_id):
    landing = config.landing_dir / ('sweep-%06d' % sweep_id)
    landing.mkdir(parents=True, exist_ok=True)
    watermarks = dict(dw.execute('SELECT SourceTable, LastValidFrom FROM etl_watermark').fetchall())

    # Extract: one consistent read-only snapshot, so every table and the reconciliation agree.
    ods = config.ods_connection()
    extracted, windows = {}, {}
    try:
        cur = ods.cursor()
        cur.execute("SET time_zone='+00:00'")
        cur.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
        cur.execute('SELECT UTC_TIMESTAMP(6)')
        upper = cur.fetchone()[0]
        for table, stage, columns in SOURCES:
            lower = max(EPOCH, watermarks[table] - LOOKBACK) if watermarks.get(table) else EPOCH
            windows[table] = (lower, upper)
            cur.execute('SELECT HistoryID, ValidFrom, ChangeType, %s FROM `%sHistory` WHERE ValidFrom > %%s AND ValidFrom <= %%s '
                        'ORDER BY HistoryID' % (', '.join('`%s`' % c for c in columns), table), (lower, upper))
            count = 0
            with open(landing / (table + '.csv'), 'w', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(['SweepID', 'HistoryID', 'ValidFrom', 'ChangeType'] + columns)
                while True:
                    rows = cur.fetchmany(20000)
                    if not rows:
                        break
                    writer.writerows([sweep_id, *('' if v is None else v for v in row)] for row in rows)
                    count += len(rows)
            extracted[table] = count
        cur.execute("SELECT IndicatorName, IndicatorValue, Description FROM IndicatorValue "
                    "WHERE IndicatorName IN ('PRODUCT_CATEGORY','REGION_US','CARRIER','COUNTRY') "
                    "UNION ALL SELECT 'ORDER_STATUS', StatusCode, StatusName FROM OrderStatus")
        lookups = cur.fetchall()
        cur.execute("SELECT COUNT(DISTINCT sh.OrderID), COALESCE(SUM(l.Quantity*l.AcceptedUnitPrice), 0) FROM Shipment sh "
                    "JOIN OrderHeader h ON h.OrderID=sh.OrderID AND h.StatusCode='SHIPPED' JOIN OrderLine l ON l.OrderID=sh.OrderID")
        ods_orders, ods_revenue = cur.fetchone()
        cur.execute('COMMIT')
    finally:
        ods.close()

    # Load and merge in one warehouse transaction; the watermarks move only if all of it commits.
    dw.execute('BEGIN TRANSACTION')
    for table, stage, columns in SOURCES:
        if extracted[table]:
            dw.execute('COPY %s FROM %s (HEADER, NULLSTR \'\')' % (stage, quoted(landing / (table + '.csv'))))
    merge(dw, sweep_id)
    dw.execute('DELETE FROM ref_lookup')
    dw.executemany('INSERT INTO ref_lookup VALUES (?, ?, ?)', lookups)
    dw.execute('DELETE FROM ref_region')
    dw.execute('COPY ref_region FROM %s (HEADER)' % quoted(HERE / 'reference' / 'us_state_regions.csv'))
    for table, (_, upper_bound) in windows.items():
        dw.execute('INSERT INTO etl_watermark VALUES (?, ?, ?) ON CONFLICT (SourceTable) DO UPDATE SET '
                   'LastValidFrom=excluded.LastValidFrom, UpdatedAt=excluded.UpdatedAt', (table, upper_bound, upper_bound))
    dw_orders, dw_revenue = dw.execute(
        "SELECT COUNT(DISTINCT s.OrderID), COALESCE(SUM(l.Quantity*l.UnitPrice), 0) FROM core_shipment s "
        "JOIN core_order o ON o.OrderID=s.OrderID AND o.StatusCode='SHIPPED' JOIN core_order_line l ON l.OrderID=s.OrderID").fetchone()
    reconciliation = ('MATCH' if (dw_orders, dw_revenue) == (ods_orders, ods_revenue) else
                      'DIFFERENCE: ODS %s orders / %s, warehouse %s orders / %s' % (ods_orders, ods_revenue, dw_orders, dw_revenue))
    # The region reference covers US states; an order from another country has no sales region and reports as Unassigned.
    unmapped = dw.execute("SELECT COUNT(*) FROM core_order o LEFT JOIN ref_region r ON r.StateCode=o.Region "
                          "WHERE o.Country='US' AND r.StateCode IS NULL").fetchone()[0]
    dw.execute('UPDATE etl_sweep_log SET FinishedAt=?, Status=?, WindowTo=?, RowsExtracted=?, Reconciliation=? WHERE SweepID=?',
               (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), 'SUCCEEDED', upper, sum(extracted.values()), reconciliation, sweep_id))
    dw.execute('COMMIT')
    return {'sweep_id': sweep_id, 'window_to': upper, 'windows': {t: [str(a), str(b)] for t, (a, b) in windows.items()},
            'extracted': extracted, 'reconciliation': reconciliation, 'shipped_orders': dw_orders, 'shipped_revenue': str(dw_revenue),
            'orders_without_region': unmapped, 'landing': str(landing)}


def _latest(stage, key):
    """The newest version of each key that this sweep staged."""
    return ('(SELECT *, ROW_NUMBER() OVER (PARTITION BY %s ORDER BY HistoryID DESC) AS rn FROM %s WHERE SweepID = $sweep) s'
            % (', '.join(key), stage))


def merge(dw, sweep_id):
    params = {'sweep': sweep_id}
    dw.execute("""
        INSERT INTO core_order SELECT OrderID, CustomerID, SubmittedAt, StatusCode, Region, Country, CancelledAt, HistoryID, SweepID
        FROM %s WHERE rn = 1 AND ChangeType <> 'DELETE'
        ON CONFLICT (OrderID) DO UPDATE SET CustomerID=excluded.CustomerID, SubmittedAt=excluded.SubmittedAt, StatusCode=excluded.StatusCode,
          Region=excluded.Region, Country=excluded.Country, CancelledAt=excluded.CancelledAt, SourceHistoryID=excluded.SourceHistoryID,
          LoadedSweep=excluded.LoadedSweep
        WHERE excluded.SourceHistoryID > core_order.SourceHistoryID""" % _latest('stg_order_header', ['OrderID']), params)
    dw.execute("""
        INSERT INTO core_order_line SELECT OrderID, LineNumber, ProductID, Quantity, AcceptedUnitPrice, AcceptedUnitCost, HistoryID, SweepID
        FROM %s WHERE rn = 1 AND ChangeType <> 'DELETE'
        ON CONFLICT (OrderID, LineNumber) DO UPDATE SET ProductID=excluded.ProductID, Quantity=excluded.Quantity, UnitPrice=excluded.UnitPrice,
          UnitCost=excluded.UnitCost, SourceHistoryID=excluded.SourceHistoryID, LoadedSweep=excluded.LoadedSweep
        WHERE excluded.SourceHistoryID > core_order_line.SourceHistoryID""" % _latest('stg_order_line', ['OrderID', 'LineNumber']), params)
    dw.execute("""
        INSERT INTO core_shipment SELECT OrderID, Carrier, DispatchedAt, HistoryID, SweepID FROM %s WHERE rn = 1 AND ChangeType <> 'DELETE'
        ON CONFLICT (OrderID) DO UPDATE SET Carrier=excluded.Carrier, DispatchedAt=excluded.DispatchedAt,
          SourceHistoryID=excluded.SourceHistoryID, LoadedSweep=excluded.LoadedSweep
        WHERE excluded.SourceHistoryID > core_shipment.SourceHistoryID""" % _latest('stg_shipment', ['OrderID']), params)
    # Hard deletes are not possible through the application, but a deleted source row leaves the core too.
    for table, stage, key in (('core_order', 'stg_order_header', ['OrderID']), ('core_order_line', 'stg_order_line', ['OrderID', 'LineNumber']),
                              ('core_shipment', 'stg_shipment', ['OrderID'])):
        dw.execute("DELETE FROM %s AS c WHERE EXISTS (SELECT 1 FROM %s WHERE s.rn = 1 AND s.ChangeType = 'DELETE' AND %s)"
                   % (table, _latest(stage, key), ' AND '.join('s.%s = c.%s' % (k, k) for k in key)), params)
    # Type 2 dimensions: insert each new version, then recompute validity for the keys this sweep touched.
    for dim, stage, key, seq, columns in (
            ('dim_product_history', 'stg_product', 'ProductID', 'seq_product_key',
             'ProductID, ProductCode, ProductName, CategoryCode, CurrentUnitPrice, CurrentUnitCost, IsActive'),
            ('dim_customer_history', 'stg_customer', 'CustomerID', 'seq_customer_key', 'CustomerID, CustomerName')):
        dw.execute("""
            INSERT INTO %s SELECT nextval('%s'), %s, ValidFrom, NULL, TRUE, ValidFrom, HistoryID
            FROM (SELECT * FROM %s s WHERE SweepID = $sweep AND ChangeType <> 'DELETE'
                  AND NOT EXISTS (SELECT 1 FROM %s d WHERE d.SourceHistoryID = s.HistoryID) ORDER BY HistoryID)"""
                   % (dim, seq, columns, stage, dim), params)
        dw.execute("""
            UPDATE %s AS d SET ValidFrom = n.vf, ValidTo = n.vt, IsCurrent = (n.vt IS NULL)
            FROM (SELECT SourceHistoryID,
                         CASE WHEN ROW_NUMBER() OVER w = 1 THEN TIMESTAMP '1900-01-01' ELSE SourceValidFrom END AS vf,
                         LEAD(SourceValidFrom) OVER w AS vt
                  FROM %s WHERE %s IN (SELECT %s FROM %s WHERE SweepID = $sweep)
                  WINDOW w AS (PARTITION BY %s ORDER BY SourceHistoryID)) n
            WHERE d.SourceHistoryID = n.SourceHistoryID""" % (dim, dim, key, key, stage, key), params)


def publish(dw, config, sweep_id, data_as_of):
    """Rebuild the reporting database from the warehouse core: the star schema Power BI would import,
    plus pre-built aggregates. Each table is replaced in one transaction, so readers never see half."""
    dw.execute('ATTACH %s AS rpt' % quoted(config.reporting_path))
    try:
        dw.execute('BEGIN TRANSACTION')
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.dim_date AS
            SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER) AS DateKey, CAST(d AS DATE) AS Date, year(d) AS Year, quarter(d) AS Quarter,
                   year(d) || ' Q' || quarter(d) AS QuarterLabel, month(d) AS Month, strftime(d, '%Y-%m') AS YearMonth,
                   strftime(d, '%B') AS MonthName, isodow(d) AS DayOfWeek, isodow(d) >= 6 AS IsWeekend
            FROM range(TIMESTAMP '2024-01-01', TIMESTAMP '2028-01-01', INTERVAL 1 DAY) t(d)""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.dim_region AS
            SELECT l.Code AS StateCode, l.Description AS StateName, COALESCE(r.Region, 'Unassigned') AS Region,
                   COALESCE(r.Division, 'Unassigned') AS Division
            FROM ref_lookup l LEFT JOIN ref_region r ON r.StateCode = l.Code WHERE l.LookupName = 'REGION_US'""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.dim_product AS
            SELECT p.ProductKey, p.ProductID, p.ProductCode, p.ProductName, p.CategoryCode,
                   COALESCE(c.Description, p.CategoryCode) AS CategoryName, p.ValidFrom, p.ValidTo, p.IsCurrent
            FROM dim_product_history p LEFT JOIN ref_lookup c ON c.LookupName = 'PRODUCT_CATEGORY' AND c.Code = p.CategoryCode""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.dim_customer AS
            SELECT CustomerID, CustomerName FROM dim_customer_history WHERE IsCurrent""")
        # One row per shipped order line. Revenue is recognized at dispatch (BR-20), at the accepted price and cost.
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.fact_sales AS
            SELECT l.OrderID, l.LineNumber, CAST(strftime(s.DispatchedAt, '%Y%m%d') AS INTEGER) AS DateKey, p.ProductKey,
                   o.CustomerID, o.Region AS StateCode, s.Carrier, l.Quantity,
                   l.Quantity * l.UnitPrice AS Revenue, l.Quantity * l.UnitCost AS Cost, l.Quantity * (l.UnitPrice - l.UnitCost) AS Profit
            FROM core_order o JOIN core_shipment s ON s.OrderID = o.OrderID JOIN core_order_line l ON l.OrderID = o.OrderID
            LEFT JOIN dim_product_history p ON p.ProductID = l.ProductID AND s.DispatchedAt >= p.ValidFrom
                 AND (p.ValidTo IS NULL OR s.DispatchedAt < p.ValidTo)
            WHERE o.StatusCode = 'SHIPPED'""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.agg_sales_quarter_region AS
            SELECT d.Year, d.Quarter, d.QuarterLabel, COALESCE(r.Region, 'Unassigned') AS Region, COUNT(DISTINCT f.OrderID) AS Orders,
                   SUM(f.Quantity) AS Units, SUM(f.Revenue) AS Revenue, SUM(f.Cost) AS Cost, SUM(f.Profit) AS Profit,
                   ROUND(100 * SUM(f.Profit) / NULLIF(SUM(f.Revenue), 0), 1) AS MarginPct
            FROM rpt.fact_sales f JOIN rpt.dim_date d ON d.DateKey = f.DateKey LEFT JOIN rpt.dim_region r ON r.StateCode = f.StateCode
            GROUP BY ALL ORDER BY d.Year, d.Quarter, Region""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.agg_sales_quarter_category AS
            SELECT d.Year, d.Quarter, d.QuarterLabel, p.CategoryName, COUNT(DISTINCT f.OrderID) AS Orders, SUM(f.Quantity) AS Units,
                   SUM(f.Revenue) AS Revenue, SUM(f.Profit) AS Profit, ROUND(100 * SUM(f.Profit) / NULLIF(SUM(f.Revenue), 0), 1) AS MarginPct
            FROM rpt.fact_sales f JOIN rpt.dim_date d ON d.DateKey = f.DateKey JOIN rpt.dim_product p ON p.ProductKey = f.ProductKey
            GROUP BY ALL ORDER BY d.Year, d.Quarter, Revenue DESC""")
        dw.execute("""
            CREATE OR REPLACE TABLE rpt.agg_sales_month AS
            SELECT d.YearMonth, COUNT(DISTINCT f.OrderID) AS Orders, SUM(f.Revenue) AS Revenue, SUM(f.Profit) AS Profit
            FROM rpt.fact_sales f JOIN rpt.dim_date d ON d.DateKey = f.DateKey GROUP BY ALL ORDER BY d.YearMonth""")
        dw.execute('CREATE OR REPLACE TABLE rpt.report_refresh (SweepID INTEGER, RefreshedAt TIMESTAMP, DataAsOf TIMESTAMP, FactRows BIGINT)')
        dw.execute('INSERT INTO rpt.report_refresh VALUES (?, now()::TIMESTAMP, ?, (SELECT COUNT(*) FROM rpt.fact_sales))',
                   (sweep_id, data_as_of))
        dw.execute('COMMIT')
        counts = {t: dw.execute('SELECT COUNT(*) FROM rpt.%s' % t).fetchone()[0]
                  for t in ('fact_sales', 'dim_product', 'dim_region', 'agg_sales_quarter_region')}
    finally:
        dw.execute('DETACH rpt')
    return counts


def _prune_landing(config):
    folders = sorted(p for p in config.landing_dir.glob('sweep-*') if p.is_dir())
    for old in folders[:-KEEP_LANDING]:
        shutil.rmtree(old, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--database', help='ODS database name (default: DB_NAME or ecommerce_demo)')
    parser.add_argument('--every', type=int, help='Repeat every N seconds (intraday micro-batches) until stopped.')
    args = parser.parse_args()
    if args.database:
        os.environ['DB_NAME'] = args.database
    config = Config()
    while True:
        summary = run_sweep(config, triggered_by='cli')
        print('Sweep %(sweep_id)s up to %(window_to)s: extracted %(extracted)s; reconciliation %(reconciliation)s; '
              'published %(published)s in %(seconds)ss' % summary)
        if not args.every:
            break
        time.sleep(args.every)


if __name__ == '__main__':
    main()
