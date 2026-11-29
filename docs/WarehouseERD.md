# Entity Relationship Diagram: Warehouse and Reporting Databases

![Entity relationship diagram of the warehouse and reporting databases](WarehouseERD.svg)

The source is `WarehouseERD.drawio`. The operational database (ODS) is in `ERD.md`.

## Purpose and notation

In part two, reports no longer run on the operational database. The intraday sweep (`warehouse/sweep.py`) copies the latest changes from the MySQL history tables into a separate DuckDB warehouse, and each sweep then rebuilds a small reporting database for Power BI to import. DuckDB stores data by column and compresses each column separately, so a report that adds up a few columns over many rows only reads those columns. The reports page lists the compression DuckDB picked for each column of `fact_sales` (from `pragma_storage_info`).

The two dashed boxes are the two DuckDB files: `<db>_dw.duckdb` (the warehouse) and `<db>_reporting.duckdb` (the reporting database). The tables, keys, Crow's Foot symbols, named diamonds, and double borders mean the same as in the ODS diagram. The steps of a sweep are listed at the end of this page and drawn in the system design (TDD Section 4.1).

The warehouse declares primary keys but no foreign keys, because the sweep is the only program that writes to it and it checks its own results against the ODS. The staging, reporting, and aggregate tables are created by the sweep without declared keys, so the keys shown for them are the columns that make each row unique. `SweepID` and `LoadedSweep` give the sweep in `etl_sweep_log` that loaded a row; like `SourceHistoryID`, they only record where a row came from, so they are not drawn as relationships.

## Layers

| Layer | Tables | What one row is |
| --- | --- | --- |
| Landing zone | `landing/<db>/sweep-NNNNNN/<table>.csv` | The raw extract of one source table for one sweep. The files of the last 20 sweeps are kept, so a sweep can be checked or replayed. |
| Staging | `stg_order_header`, `stg_order_line`, `stg_shipment`, `stg_product`, `stg_customer` | Every history version a sweep read, with the `SweepID` that loaded it. Staging rows are never changed, so any sweep can be replayed. |
| Core | `core_order`, `core_order_line`, `core_shipment` | The newest version of each order, line, and shipment. `SourceHistoryID` is the ODS history version the row came from, and `LoadedSweep` is the sweep that loaded it. |
| Type 2 dimensions | `dim_product_history`, `dim_customer_history` | One row per version of a product or customer, with the period when it was valid. |
| Reference | `ref_lookup`, `ref_region` | Code descriptions copied from the ODS lookups, and the Census region and division of each US state from `warehouse/reference/us_state_regions.csv`. Both are replaced on every sweep. |
| Control | `etl_watermark`, `etl_sweep_log` | How far each source table has been read, and what each sweep did (time window, rows, reconciliation, timing, or the error of a failed sweep). |
| Reporting | `fact_sales`, `dim_date`, `dim_product`, `dim_region`, `dim_customer` | A star schema. `fact_sales` has one row per shipped order line. |
| Aggregates | `agg_sales_quarter_region`, `agg_sales_quarter_category`, `agg_sales_month`, `report_refresh` | Totals prepared for the reports, and which sweep built them, with the time the data is as of. |

## Relationships

| Parent | Child | Children per parent | Parents per child |
| --- | --- | --- | --- |
| core_order | core_order_line | 1..* | 1 |
| core_order | core_shipment | 0..1 | 1 |
| dim_date | fact_sales (by DateKey, the dispatch date) | 0..* | 1 |
| dim_product | fact_sales (by ProductKey, the version valid at dispatch) | 0..* | 1 |
| dim_region | fact_sales (by StateCode) | 0..* | 1 |
| dim_customer | fact_sales (by CustomerID) | 0..* | 1 |

The aggregate tables are calculated from `fact_sales` and the dimensions, so they have no relationships of their own.

## Keys and rules

- Each row of `fact_sales` is one shipped order line, so its key is `OrderID` plus `LineNumber`. Revenue is the quantity times the accepted unit price, cost uses the accepted unit cost, and profit is revenue minus cost. All three count on the dispatch date (BR-20).
- A core row is only replaced by a newer version. The merge is `INSERT ... ON CONFLICT DO UPDATE ... WHERE excluded.SourceHistoryID > SourceHistoryID`, so running a sweep twice, reading an overlapping time window, or replaying an old sweep cannot create duplicates or bring back old data.
- In the type 2 dimensions, the first version of each product or customer is valid from 1900-01-01, so an order older than the history still finds its product. Each later version starts when the ODS changed the row (`SourceValidFrom`), and the version before it ends at that moment. `SourceHistoryID` is unique, so the same version is never added twice. `fact_sales` uses the product version that was valid at dispatch, so a sale keeps the category the product had when it shipped.
- `dim_date` covers 2024 through 2027, with a `YYYYMMDD` number as its key. `dim_region` lists every state code in `REGION_US`; a state that is missing from the reference file shows as "Unassigned" instead of dropping out of the reports.
- `etl_watermark` keeps, for each source table, the fixed end time of the last successful sweep. A sweep reads the rows with `watermark - 2 minutes < ValidFrom <= sweep start`. The two extra minutes catch a transaction that started before the last sweep but committed after it. Reading some rows again does no harm, because of the merge rule above.
- `report_refresh` has one row: the sweep that built the reporting database, when it ran, the time the data is as of (the sweep's end time), and the number of rows in `fact_sales`.

## One sweep, step by step

1. Open one consistent, read-only snapshot of the ODS with the warehouse's own MySQL account, which can only read the history tables and the lookups, and take the database time as the fixed end time.
2. Write each source table's history versions in its time window to a CSV file, then `COPY` the file into staging.
3. Merge the newest version of each key into the core tables, including rows that were deleted.
4. Add new product and customer versions to the type 2 dimensions and update their valid periods.
5. Compare the shipped orders and revenue with the same ODS snapshot, move the watermarks, and commit, all in one warehouse transaction. Then rebuild every reporting table in one transaction, so nobody reads a half-finished refresh, and record the time the data is as of.
6. Power BI imports the reporting database. In this project, `warehouse/powerbi_pull.py` and the reports page open it read-only and run the report queries, such as quarterly revenue and profit by region.

If any step before the commit fails, the transaction rolls back, the watermarks do not move, the sweep is logged as FAILED with its error, and the next sweep picks up everything the failed one missed.
