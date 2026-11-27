-- DuckDB warehouse (columnar storage). Created on the first sweep; every statement is safe to repeat.
-- Layers: staging keeps an exact copy of every sweep; core holds one current row per key plus
-- type 2 history for products and customers; reference tables decode codes.

-- Control: how far each source table has been swept, and what each sweep did.
CREATE TABLE IF NOT EXISTS etl_watermark (
  SourceTable VARCHAR PRIMARY KEY,
  LastValidFrom TIMESTAMP,
  UpdatedAt TIMESTAMP
);
CREATE SEQUENCE IF NOT EXISTS seq_sweep START 1;
CREATE TABLE IF NOT EXISTS etl_sweep_log (
  SweepID INTEGER PRIMARY KEY,
  StartedAt TIMESTAMP NOT NULL,
  FinishedAt TIMESTAMP,
  Status VARCHAR NOT NULL,
  TriggeredBy VARCHAR,
  WindowTo TIMESTAMP,
  RowsExtracted INTEGER,
  Reconciliation VARCHAR,
  Detail VARCHAR
);

-- Staging (bronze): every history row each sweep extracted, with the sweep that loaded it. Never edited.
CREATE TABLE IF NOT EXISTS stg_order_header (
  SweepID INTEGER, HistoryID BIGINT, ValidFrom TIMESTAMP, ChangeType VARCHAR,
  OrderID INTEGER, CustomerID INTEGER, SubmittedAt TIMESTAMP, StatusCode VARCHAR, Region VARCHAR, Country VARCHAR, CancelledAt TIMESTAMP
);
CREATE TABLE IF NOT EXISTS stg_order_line (
  SweepID INTEGER, HistoryID BIGINT, ValidFrom TIMESTAMP, ChangeType VARCHAR,
  OrderID INTEGER, LineNumber INTEGER, ProductID INTEGER, Quantity INTEGER, AcceptedUnitPrice DECIMAL(10,2), AcceptedUnitCost DECIMAL(10,2)
);
CREATE TABLE IF NOT EXISTS stg_shipment (
  SweepID INTEGER, HistoryID BIGINT, ValidFrom TIMESTAMP, ChangeType VARCHAR,
  OrderID INTEGER, Carrier VARCHAR, DispatchedAt TIMESTAMP
);
CREATE TABLE IF NOT EXISTS stg_product (
  SweepID INTEGER, HistoryID BIGINT, ValidFrom TIMESTAMP, ChangeType VARCHAR,
  ProductID INTEGER, ProductCode VARCHAR, ProductName VARCHAR, CategoryCode VARCHAR, CurrentUnitPrice DECIMAL(10,2),
  CurrentUnitCost DECIMAL(10,2), IsActive INTEGER
);
CREATE TABLE IF NOT EXISTS stg_customer (
  SweepID INTEGER, HistoryID BIGINT, ValidFrom TIMESTAMP, ChangeType VARCHAR,
  CustomerID INTEGER, CustomerName VARCHAR
);

-- Core (silver): the newest version of every order, line and shipment. SourceHistoryID is the ODS
-- history version a row came from; a merge only ever replaces a row with a newer version.
CREATE TABLE IF NOT EXISTS core_order (
  OrderID INTEGER PRIMARY KEY, CustomerID INTEGER, SubmittedAt TIMESTAMP, StatusCode VARCHAR, Region VARCHAR, Country VARCHAR,
  CancelledAt TIMESTAMP, SourceHistoryID BIGINT, LoadedSweep INTEGER
);
CREATE TABLE IF NOT EXISTS core_order_line (
  OrderID INTEGER, LineNumber INTEGER, ProductID INTEGER, Quantity INTEGER, UnitPrice DECIMAL(10,2), UnitCost DECIMAL(10,2),
  SourceHistoryID BIGINT, LoadedSweep INTEGER, PRIMARY KEY (OrderID, LineNumber)
);
CREATE TABLE IF NOT EXISTS core_shipment (
  OrderID INTEGER PRIMARY KEY, Carrier VARCHAR, DispatchedAt TIMESTAMP, SourceHistoryID BIGINT, LoadedSweep INTEGER
);

-- Type 2 dimensions: one row per version, with its validity period. The first version of each key is
-- valid from 1900-01-01, so facts dated before the history began still find their dimension row.
CREATE SEQUENCE IF NOT EXISTS seq_product_key START 1;
CREATE TABLE IF NOT EXISTS dim_product_history (
  ProductKey INTEGER PRIMARY KEY, ProductID INTEGER, ProductCode VARCHAR, ProductName VARCHAR, CategoryCode VARCHAR,
  UnitPrice DECIMAL(10,2), UnitCost DECIMAL(10,2), IsActive INTEGER, ValidFrom TIMESTAMP, ValidTo TIMESTAMP, IsCurrent BOOLEAN,
  SourceValidFrom TIMESTAMP, SourceHistoryID BIGINT UNIQUE
);
CREATE SEQUENCE IF NOT EXISTS seq_customer_key START 1;
CREATE TABLE IF NOT EXISTS dim_customer_history (
  CustomerKey INTEGER PRIMARY KEY, CustomerID INTEGER, CustomerName VARCHAR, ValidFrom TIMESTAMP, ValidTo TIMESTAMP, IsCurrent BOOLEAN,
  SourceValidFrom TIMESTAMP, SourceHistoryID BIGINT UNIQUE
);

-- Reference data, replaced on every sweep from the ODS lookups and the region mapping file.
CREATE TABLE IF NOT EXISTS ref_lookup (LookupName VARCHAR, Code VARCHAR, Description VARCHAR, PRIMARY KEY (LookupName, Code));
CREATE TABLE IF NOT EXISTS ref_region (StateCode VARCHAR PRIMARY KEY, Region VARCHAR, Division VARCHAR);
