# Entity Relationship Diagram: Warehouse and Reporting Databases

![Entity relationship diagram of the warehouse and reporting databases](WarehouseERD.svg)

The source is `WarehouseERD.drawio`. The operational database is in `ERD.md`.

## Purpose and notation

Part two of the project keeps reporting off the operational database. The intraday sweep (`warehouse/sweep.py`) copies changes from the MySQL history tables into a separate DuckDB warehouse, and each sweep republishes a small reporting database that Power BI would import. DuckDB is a columnar database: each column is stored and compressed on its own, so a report that sums a few columns over many rows reads only those columns. The reporting page shows the compression DuckDB chose for every column of `fact_sales` (from `pragma_storage_info`) as evidence.

The two dashed outlines are the two DuckDB files: `<db>_dw.duckdb` (the warehouse) and `<db>_reporting.duckdb` (the reporting database). Tables, keys, Crow's Foot symbols, named diamonds, and double borders read the same way as in the ODS diagram; the steps of a sweep are listed below and drawn in the system design (TDD Section 4.1). The warehouse declares primary keys but no foreign keys: the sweep is the only writer, and it checks itself by reconciliation instead. The staging, reporting, and aggregate tables are created by the sweep without declared keys, so their keys in the diagram are the grain of each table. `SweepID` and `LoadedSweep` name the sweep in `etl_sweep_log` that loaded a row; like `SourceHistoryID`, they record lineage and are not drawn as relationships.

## Layers

| Layer | Tables | What a row is |
| --- | --- | --- |
| Landing zone | `landing/<db>/sweep-NNNNNN/<table>.csv` | The raw extract of one source table for one sweep, kept for the last 20 sweeps for inspection and replay. |
| Staging (bronze) | `stg_order_header`, `stg_order_line`, `stg_shipment`, `stg_product`, `stg_customer` | Every history version a sweep extracted, with the `SweepID` that loaded it. Never edited, so any sweep can be replayed. |
| Core (silver) | `core_order`, `core_order_line`, `core_shipment` | The newest version of each order, line, and shipment. `SourceHistoryID` is the ODS history version the row came from, and `LoadedSweep` the sweep that loaded it. |
| Type 2 dimensions | `dim_product_history`, `dim_customer_history` | One row per version of a product or customer, with the period it was valid. |
| Reference | `ref_lookup`, `ref_region` | Code descriptions copied from the ODS lookups, and the Census region and division of each US state from `warehouse/reference/us_state_regions.csv`. Replaced on every sweep. |
| Control | `etl_watermark`, `etl_sweep_log` | How far each source table has been swept, and what each sweep did (window, rows, reconciliation, timing, or the error of a failed sweep). |
| Reporting (gold) | `fact_sales`, `dim_date`, `dim_product`, `dim_region`, `dim_customer` | A star schema. `fact_sales` has one row per shipped order line. |
| Aggregates | `agg_sales_quarter_region`, `agg_sales_quarter_category`, `agg_sales_month`, `report_refresh` | Pre-built totals for the reports, and the sweep and the time the data is as of. |

## Relationships

| Parent | Child | Children per parent | Parents per child |
| --- | --- | --- | --- |
| core_order | core_order_line | 1..* | 1 |
| core_order | core_shipment | 0..1 | 1 |
| dim_date | fact_sales (by DateKey, the dispatch date) | 0..* | 1 |
| dim_product | fact_sales (by ProductKey, the version valid at dispatch) | 0..* | 1 |
| dim_region | fact_sales (by StateCode) | 0..* | 1 |
| dim_customer | fact_sales (by CustomerID) | 0..* | 1 |

The aggregate tables are derived from `fact_sales` and the dimensions, so they have no relationships of their own.

## Keys and rules

- The grain of `fact_sales` is one shipped order line: the key is `OrderID` plus `LineNumber`. Revenue is the accepted quantity times the accepted unit price, cost uses the accepted unit cost, and profit is revenue minus cost, all recognized on the dispatch date (BR-20).
- A core row is replaced only by a newer version: the merge is `INSERT ... ON CONFLICT DO UPDATE ... WHERE excluded.SourceHistoryID > SourceHistoryID`. Repeating a sweep, overlapping windows, or replaying an old sweep cannot duplicate rows or roll data back.
- In the type 2 dimensions the first version of each key is valid from 1900-01-01, so an order dated before the history began still finds its product; each later version starts when the ODS changed the row (`SourceValidFrom`), and the previous version ends at that moment. `SourceHistoryID` is unique, so a version is never added twice. `fact_sales` joins the product version whose period contains the dispatch time, so a sale keeps the category the product had when it shipped.
- `dim_date` covers 2024 through 2027 with a `YYYYMMDD` integer key. `dim_region` lists every state code in `REGION_US`; a state missing from the reference file appears as "Unassigned" rather than disappearing from the reports.
- `etl_watermark` holds, for each source table, the fixed upper bound of the last successful sweep. A sweep reads `watermark - 2 minutes < ValidFrom <= sweep start`. The lookback catches a transaction that began before the last sweep and committed after it; re-reading its rows is harmless because of the merge rule above.
- `report_refresh` has one row: the sweep that published the reporting database, when, the time the data is as of (the sweep's upper bound), and the number of fact rows.

## One sweep, step by step

1. Open one consistent, read-only snapshot of the ODS with the warehouse's own MySQL account, which can read only the history tables and lookups, and take the database time as the fixed upper bound.
2. Extract each source table's history versions in its window to a CSV file, then `COPY` it into staging.
3. Merge the newest version of each key into the core tables, propagating any deleted row.
4. Add new product and customer versions to the type 2 dimensions and recompute their validity periods.
5. Reconcile shipped orders and revenue with the same ODS snapshot, move the watermarks, and commit, all in one warehouse transaction. Then rebuild every reporting table in one transaction, so a reader never sees half a refresh, and record the data-as-of time.
6. Power BI imports the reporting database. Here `warehouse/powerbi_pull.py` and the reports page open it read-only and run the report queries, such as quarterly revenue and profit by region.

If any step before the commit fails, the transaction rolls back, the watermarks stay put, the sweep is logged as FAILED with its error, and the next sweep picks up everything the failed one missed.
