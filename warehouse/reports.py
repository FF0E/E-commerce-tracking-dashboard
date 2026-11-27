"""Reports over the reporting database, the queries a Power BI import would run, and warehouse status."""
from decimal import Decimal

from .sweep import LOCK, Config, connect_duckdb

REPORTS = {
    'quarterly_region': (
        'Quarterly revenue and profit by region',
        'SELECT QuarterLabel, Region, Orders, Units, Revenue, Cost, Profit, MarginPct FROM agg_sales_quarter_region ORDER BY Year, Quarter, Region'),
    'quarterly_category': (
        'Quarterly revenue and profit by category',
        'SELECT QuarterLabel, CategoryName, Orders, Units, Revenue, Profit, MarginPct FROM agg_sales_quarter_category ORDER BY Year, Quarter, Revenue DESC'),
    'monthly_trend': (
        'Monthly shipped revenue and profit',
        'SELECT YearMonth, Orders, Revenue, Profit FROM agg_sales_month ORDER BY YearMonth'),
    'top_products_last_quarter': (
        'Top 10 products by profit in the latest complete quarter',
        """WITH latest AS (
             SELECT Year, Quarter FROM dim_date
             WHERE Date < (SELECT date_trunc('quarter', CAST(DataAsOf AS DATE)) FROM report_refresh) ORDER BY Date DESC LIMIT 1)
           SELECT d.QuarterLabel, p.ProductCode, p.ProductName, p.CategoryName, SUM(f.Quantity) AS Units, SUM(f.Revenue) AS Revenue,
                  SUM(f.Profit) AS Profit
           FROM fact_sales f JOIN dim_date d ON d.DateKey = f.DateKey JOIN dim_product p ON p.ProductKey = f.ProductKey
           WHERE (d.Year, d.Quarter) = (SELECT (Year, Quarter) FROM latest)
           GROUP BY ALL ORDER BY Profit DESC LIMIT 10"""),
}


def plain(value):
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat(sep=' ') if hasattr(value, 'hour') else value.isoformat()
    return value


def _query(connection, sql, params=()):
    cursor = connection.execute(sql, params)
    columns = [d[0] for d in cursor.description]
    return columns, [[plain(v) for v in row] for row in cursor.fetchall()]


def run_report(source_config, name):
    config = source_config if isinstance(source_config, Config) else Config(source_config)
    title, sql = REPORTS[name]
    if not config.reporting_path.exists():
        return {'name': name, 'title': title, 'ready': False, 'columns': [], 'rows': []}
    with LOCK:
        connection = connect_duckdb(config.reporting_path, read_only=True)
        try:
            columns, rows = _query(connection, sql)
            _, refresh = _query(connection, 'SELECT SweepID, RefreshedAt, DataAsOf, FactRows FROM report_refresh')
        finally:
            connection.close()
    return {'name': name, 'title': title, 'ready': True, 'columns': columns, 'rows': rows,
            'refresh': dict(zip(['sweep_id', 'refreshed_at', 'data_as_of', 'fact_rows'], refresh[0])) if refresh else None}


def status(source_config):
    """Watermarks, recent sweeps, reporting refresh, and how DuckDB stores the fact table's columns."""
    config = source_config if isinstance(source_config, Config) else Config(source_config)
    if not config.warehouse_path.exists():
        return {'ready': False, 'message': 'No sweep has run yet. Run one to build the warehouse and the reporting database.'}
    with LOCK:
        warehouse = connect_duckdb(config.warehouse_path, read_only=True)
        try:
            _, watermarks = _query(warehouse, 'SELECT SourceTable, LastValidFrom FROM etl_watermark ORDER BY SourceTable')
            # Detail is JSON (the summary, or the error of a failed sweep); anything else is ignored, not fatal.
            sweep_columns, sweeps = _query(warehouse, 'SELECT SweepID, StartedAt, Status, TriggeredBy, RowsExtracted, Reconciliation, '
                                                      "CASE WHEN json_valid(Detail) THEN CAST(json_extract(Detail, '$.seconds') AS DOUBLE) END AS Seconds, "
                                                      "CASE WHEN json_valid(Detail) THEN json_extract_string(Detail, '$.error') END AS Error "
                                                      'FROM etl_sweep_log ORDER BY SweepID DESC LIMIT 10')
            _, core = _query(warehouse, 'SELECT (SELECT COUNT(*) FROM core_order), (SELECT COUNT(*) FROM core_order_line), '
                                        '(SELECT COUNT(*) FROM core_shipment), (SELECT COUNT(*) FROM stg_order_header)')
        finally:
            warehouse.close()
        core = dict(zip(['orders', 'order_lines', 'shipments', 'staged_order_versions'], core[0]))
        if not config.reporting_path.exists():
            return {'ready': False, 'message': 'No sweep has succeeded yet, so there is no reporting database. The list below shows why.',
                    'watermarks': watermarks, 'sweep_columns': sweep_columns, 'sweeps': sweeps, 'core': core}
        reporting = connect_duckdb(config.reporting_path, read_only=True)
        try:
            _, storage = _query(reporting, "SELECT column_name, string_agg(DISTINCT compression, ', ' ORDER BY compression) AS compression, "
                                           "COUNT(*) AS segments FROM pragma_storage_info('fact_sales') WHERE segment_type <> 'VALIDITY' "
                                           'GROUP BY column_name, column_id ORDER BY column_id')
            _, rows = _query(reporting, 'SELECT SweepID, RefreshedAt, DataAsOf, FactRows FROM report_refresh')
            refresh = dict(zip(['sweep_id', 'refreshed_at', 'data_as_of', 'fact_rows'], rows[0])) if rows else None
        finally:
            reporting.close()
    return {'ready': True, 'watermarks': watermarks, 'sweep_columns': sweep_columns, 'sweeps': sweeps, 'core': core,
            'refresh': refresh, 'storage': storage}
