# Technical Design Document

## 1. Project identification

| Item | Information |
| --- | --- |
| Project title | E-commerce Order Tracking Dashboard |
| Prepared by | Bernardo Xie He & Henry Zhou |
| Course | 01:198:437:01 |
| Date | December 4, 2026 |
| Version | 1.7 |
| Requirements baseline | [FRD v1.9](FRD.md) |
| Repository | https://github.com/annberjin/E-commerce-tracking-dashboard |

## 2. Design overview

One web application and one MySQL database manage accounts, products, inventory, orders, shipments, and audit history using the ERD's business tables. Customers place and track their orders; staff manage stock and fulfillment; administrators maintain accounts and review reports. Database constraints and controlled procedures enforce the FRD. Each business operation commits with its successful audit records or rolls back completely. The database resolves the acting person from a session it issues at sign-in, uses its own clock, and keeps every version of every audited row in a history table. Screens, validation rules, and the order workflow are read from metadata tables. A separate DuckDB warehouse is loaded from the history tables in intraday sweeps and publishes the reporting database that Power BI would import.

## 3. Technical environment

| Component | Design target | Purpose |
| --- | --- | --- |
| Database | MySQL 8.4 with InnoDB | Relational storage, transactions, constraints, and SQL objects. |
| SQL tools | MySQL 8.4 `mysql` and `mysqldump` clients | Build, validation, backup, and restoration. |
| Application | Python 3.12, Flask 3.1, MySQL Connector/Python | One backend serving HTML pages and JSON endpoints; parameterized SQL calls. |
| Interface | HTML, CSS, and plain JavaScript modules | Dashboard, paged grids, forms generated from metadata, charts, and reports. |
| Authentication libraries | Werkzeug password helpers; database-issued sessions referenced from a signed Flask cookie; Flask-WTF | Password hashes, revocable sessions, and CSRF protection. |
| Warehouse and reporting | DuckDB 2.0 (Python package, no server) | Columnar warehouse and reporting databases. |
| Modeling | diagrams.net | Editable ERD and system design drawings. |
| Source and build | Git/GitHub, Bash, Python virtual environment | Versioned documents, ordered SQL build, and application dependencies. |
| Operating environment | Linux or Windows with WSL | Local development and demonstration. |

Pin application dependencies. Configuration supplies database connection settings, application secret, warehouse directory, and log file. Keep secrets outside Git.

Use `utf8mb4`, strict SQL mode including `STRICT_TRANS_TABLES` and `ONLY_FULL_GROUP_BY`, and UTC database connections. Use persistent database storage with `innodb_flush_log_at_trx_commit=1` and, when binary logging is enabled, `sync_binlog=1`. Business writes use explicit transactions; no business procedure performs DDL.

## 4. Architecture and scope

The browser calls one Flask application, which serves pages, checks authentication/permissions, and calls MySQL. MySQL stores business data, history, sessions, and the protected failure log. A separate sweep copies changes from MySQL into the DuckDB warehouse and reporting databases.

The system supports one retailer, one inventory location, USD prices, UTC event times, manually entered shipment information, and fictional demonstration data. Payments, carrier integration, returns, and refunds are outside scope.

### 4.1 Architecture, data flow, and wireframes

![System architecture, order and warehouse data flows, and dashboard wireframes](SystemDesign.svg)

Editable source: [SystemDesign.drawio](SystemDesign.drawio).

The drawing shows application/database boundaries, request/result flows, the intraday warehouse flow, and role-specific page layouts. Screenshots of each page are in `docs/evidence/screenshots/`. All pages provide sign-out and operation/error messages. The backend enforces permissions and confirms success only after commit; unavailable data is not displayed as an empty result.

### 4.2 API design

All routes below use the authenticated session except sign-in. The database resolves the actor from the session token on every call; the backend never sends an actor, a role, or a time. JSON amount values use decimal strings. Write requests require a CSRF token. Each route checks current active state and its listed role.

| Method and path | Access | Input and result |
| --- | --- | --- |
| `POST /login`; `POST /logout` | Sign-in; signed-in user | Verify the password hash, then open a database session; sign-out closes it. |
| `GET /api/me` | Signed-in user | The person, role, and entitlements resolved by the database. |
| `GET /api/indicators/{name}`; `GET /api/forms/{code}` | Signed-in user | One generic endpoint for every coded list (from `v_lookup`); the fields and rules of a form (from `FormField`). |
| `GET /api/grids/{key}`, `/rows`, `/count` | The grid's screens | Grid definition (columns and allowed filters for the role); one page of rows (keyset cursor, or page number for the audit grid); the count for the same filters, cached briefly. Grids: orders, products, accounts, audit, rejected. |
| `GET /api/dashboard` | Staff/Administrator | RQ-05 for one UTC day. |
| `GET /api/orders/{id}`; `POST /api/orders` | Customer: owned; Staff/Administrator: all; Customer submits | RQ-01 detail with the actions the role may take; order submission as before. |
| `POST /api/orders/{id}/actions/{action}` | Staff (and customers for actions the workflow allows them) | Mark ready, dispatch, cancel, correct tracking, or any action added to `WorkflowTransition`, with the inputs its form defines. |
| `GET /api/products/{id}`; `POST /api/products`; `POST /api/products/{id}`; `POST /api/products/{id}/stock-adjustments` | Staff (Administrator reads) | Product detail with recent adjustments; create and update; adjust stock with a reference. |
| `GET /api/accounts/{id}`; `POST /api/accounts`; `POST /api/accounts/{id}` | Administrator | Account detail; create and update. Role and identifiers remain fixed. |
| `GET /api/audit/record`; `GET /api/audit/snapshot` | Administrator | RQ-04: one record's history across its tables; the record as it was at a chosen time. |
| `GET /api/reports/monthly-sales` | Administrator | RQ-03 with UTC start/end dates. |
| `GET /api/warehouse/status`; `POST /api/warehouse/sweep`; `GET /api/warehouse/report/{name}` | Administrator | Warehouse status, an on-demand sweep, and RQ-06 reports. |
| `GET /api/metadata` | Administrator | The metadata tables, for display. |
| `GET /api/control`; `POST /api/control/plan`; `POST /api/control/direct-writes`; `POST /api/control/unentitled-action` | Administrator | The Control page's checks (FR-29): the EXPLAIN ANALYZE plan of a listed query as the application runs it; two direct table writes by the application account, each in a transaction that is rolled back; and `sp_order_action` called for the administrator's own role. Every statement is fixed in `app/control.py`. |

Successful reads and replays return 200; new records return 201. Invalid input returns 400, an invalid session 401, forbidden operations 403, and missing or unowned records 404. Reference or lifecycle conflicts return 409. Database unavailability or an unconfirmed commit returns 503 with a distinct `unavailable` or `unconfirmed` outcome and the original reference when available. Errors contain a safe message and context reference, without SQL details. List endpoints return bounded pages in the report's specified order. Each error's class, status, message, and caller action come from `ErrorCatalog` (Section 12.4).

### 4.3 Screens generated from metadata

| Metadata | What it drives | Where it is enforced |
| --- | --- | --- |
| `IndicatorValue` (through `v_lookup`) | Every combo box (categories, carriers, countries, states, change sources) and the decoding of codes in grids and reports. | Browser lists, backend validation, and procedure checks (`fn_indicator_ok`, `fn_lookup_ok`). |
| `FormField` | Each form's fields, labels, input types, required flags, lengths, ranges, show-when conditions, read-only fields, and lists. A list can depend on another field (the states of the chosen country). | Browser, backend (`app/metadata.py`), and database (`sp_validate_form` for workflow actions). |
| `WorkflowTransition` | The action buttons on an order, their labels, the form each opens, and which role may take which action from which status. | Backend (offers only allowed actions), `sp_order_action`, and the status guard trigger. |
| `RoleEntitlement` | The menu, every page and endpoint, and every procedure. | Backend and `sp_begin_operation` inside each procedure. |

A row inserted into these tables takes effect on the next page load, with no code change or restart.

## 5. Entity-relationship design

The ERD source, export, and explanation are [ERD.drawio](ERD.drawio), [ERD.svg](ERD.svg), and [ERD.md](ERD.md). The warehouse and reporting databases are in [WarehouseERD.drawio](WarehouseERD.drawio), [WarehouseERD.svg](WarehouseERD.svg), and [WarehouseERD.md](WarehouseERD.md).

Entity purposes and attributes are specified in Section 7. The relationships are:

| Parent | Child | Children per parent | Parents per child |
| --- | --- | --- | --- |
| Role | UserAccount | 0..* | 1 |
| UserAccount | Customer | 0..1 | 1 |
| Customer | OrderHeader | 0..* | 1 |
| OrderStatus | OrderHeader | 0..* | 1 |
| OrderHeader | Shipment | 0..1 | 1 |
| OrderHeader | OrderLine | 1..* | 1 |
| Product | OrderLine | 0..* | 1 |
| Product | Inventory | 1 | 1 |
| Product | StockAdjustment | 0..* | 1 |
| UserAccount | StockAdjustment | 0..* | 1 |
| UserAccount | AppSession | 0..* | 1 |
| UserAccount | RejectedOperation | 0..* | 0..1 |
| Role | RoleEntitlement, WorkflowTransition | 0..* | 1 |
| OrderStatus | WorkflowTransition (from and to status) | 0..* | 1 |
| Each audited table | Its history table | 1..* versions | Logical link, no FK |

`OrderLine` resolves the many-to-many relationship between orders and products. It is a weak entity identified by its parent order and the partial key `LineNumber`. `Role` and `OrderStatus` are lookup tables. Shared parent keys identify `Customer`, `Inventory`, and `Shipment`. Every CUSTOMER account has one profile, every product has one inventory row, and every committed SHIPPED order has one shipment. Other accounts have no customer profile; other order statuses have no shipment.

## 6. Relational schema

**Role**(RoleCode, RoleName, DisplayOrder)

PK: (RoleCode).

**UserAccount**(AccountID, LoginName, DisplayName, ContactEmail, PasswordHash, RoleCode, IsActive)

PK: (AccountID). FK: RoleCode → Role.RoleCode. UQ: (LoginName).

**Customer**(CustomerID, CustomerName)

PK: (CustomerID). FK: CustomerID → UserAccount.AccountID.

**OrderStatus**(StatusCode, StatusName, DisplayOrder)

PK: (StatusCode).

**OrderHeader**(OrderID, CustomerID, SubmissionReference, SubmittedAt, StatusCode, RecipientName, StreetAddress, City, Region, PostalCode, Country, CancellationReason, CancelledAt)

PK: (OrderID). FK: CustomerID → Customer.CustomerID; StatusCode → OrderStatus.StatusCode. UQ: (CustomerID, SubmissionReference).

**Shipment**(OrderID, Carrier, TrackingNumber, DispatchedAt)

PK: (OrderID). FK: OrderID → OrderHeader.OrderID.

**OrderLine**(OrderID, LineNumber, ProductID, Quantity, AcceptedUnitPrice, AcceptedUnitCost)

PK: (OrderID, LineNumber). FK: OrderID → OrderHeader.OrderID; ProductID → Product.ProductID. UQ: (OrderID, ProductID).

**Product**(ProductID, ProductCode, ProductName, CategoryCode, CurrentUnitPrice, CurrentUnitCost, IsActive)

PK: (ProductID). UQ: (ProductCode).

**Inventory**(ProductID, AvailableQuantity, LowStockThreshold)

PK: (ProductID). FK: ProductID → Product.ProductID.

**StockAdjustment**(AdjustmentID, ProductID, ActorAccountID, AdjustmentReference, QuantityChange, BeforeQuantity, AfterQuantity, Reason, AdjustedAt, ContextReference)

PK: (AdjustmentID). FK: ProductID → Product.ProductID; ActorAccountID → UserAccount.AccountID. UQ: (ActorAccountID, AdjustmentReference).

**AppSession**(SessionID, TokenHash, AccountID, SystemUser, ChangeSource, OpenedAt, ExpiresAt, ClosedAt, CloseReason)

PK: (SessionID). FK: AccountID → UserAccount.AccountID. UQ: (TokenHash).

**RejectedOperation**(RejectionID, OccurredAt, OperationName, AccountID, ActingSystem, ErrorCode, MySqlErrno, SqlStateCode, ErrorMessage, ContextReference, TargetKey)

PK: (RejectionID). FK: AccountID → UserAccount.AccountID (optional).

**IndicatorValue**(IndicatorName, IndicatorValue, Description, DisplayOrder, IsActive, CreatedAt, ModifiedAt). PK: (IndicatorName, IndicatorValue).
**WorkflowTransition**(WorkflowName, ActionCode, FromStatus, ToStatus, RoleCode, ActionLabel, FormCode, DisplayOrder, IsActive). PK: (WorkflowName, FromStatus, ActionCode, RoleCode). FK: FromStatus, ToStatus → OrderStatus.StatusCode; RoleCode → Role.RoleCode.
**FormField**(FormCode, FieldName, FieldLabel, InputType, IndicatorName, IsRequired, IsReadOnly, MaxLength, MinimumValue, MaximumValue, ShowWhenField, ShowWhenValue, HelpText, DisplayOrder, IsActive). PK: (FormCode, FieldName).
**RoleEntitlement**(RoleCode, AssetType, AssetName, Description). PK: (RoleCode, AssetType, AssetName). FK: RoleCode → Role.RoleCode.
**ErrorCatalog**(ErrorCode, ErrorClass, HttpStatus, UserMessage, CallerAction). PK: (ErrorCode).
**AuditedTable**(TableName, RootEntity, RootKeyColumn, DisplayOrder, IsActive). PK: (TableName). **AuditExcludedColumn**(TableName, ColumnName, Reason). PK: (TableName, ColumnName). FK: TableName → AuditedTable.TableName.
**SchemaVersion**(SchemaVersionID, VersionTag, CommitSHA, RunID, AppliedAt, Description). PK: (SchemaVersionID).

**<Table>History**(HistoryID, every column of the audited table except excluded ones, PrevHistoryID, ValidFrom, ValidTo, ChangeType, ChangedByAccountID, ActingSystem, ChangeSource, CorrelationID, ChangeReason)

PK: (HistoryID). UQ: (PrevHistoryID). One per row of `AuditedTable`: OrderHeader, OrderLine, Shipment, Product, Inventory, UserAccount, Customer, IndicatorValue, WorkflowTransition, FormField, and RoleEntitlement. History tables have no foreign keys, so a version survives a later delete.

All foreign keys use restrictive update/delete behavior; identifiers remain fixed. There are no cascading deletes. Additional required-child conditions are enforced by the procedures, since an FK alone does not require a parent to have a child. The order reference displayed to users is `OrderHeader.OrderID`.

## 7. Table and attribute specifications

### 7.1 Storage conventions

PK means primary key, FK means foreign key, UQ means unique key, and UQ* marks a column in a composite unique key.

Use utf8mb4 text. LoginName and ProductCode are stored after trimming and compared using utf8mb4_0900_as_ci, which is case insensitive and accent sensitive. RoleCode, StatusCode, indicator codes, submission/adjustment references and history keys use utf8mb4_0900_bin for exact case sensitive comparison. Required text is trimmed and nonblank. Optional Region and reasons use NULL when absent. Reject values beyond the documented lengths rather than truncating them. Display names and contact emails are not unique.

All DATETIME(6) values are UTC and come from the database clock (`UTC_TIMESTAMP(6)`); procedures accept no time from the caller. BOOLEAN columns are restricted to 0 and 1. Prices use DECIMAL(10,2); reject input with more than two decimal places before assignment rather than relying on conversion rounding. Quantities use INT with the positive/nonnegative checks stated below. Defaults apply only where listed; otherwise the operation must supply the value.

### 7.2 Business tables

#### Role

One fixed application role.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| RoleCode | `VARCHAR(16)` | No | PK | None | CUSTOMER, STAFF or ADMINISTRATOR. |
| RoleName | `VARCHAR(40)` | No | — | None | Readable role name. |

Seed the three fixed codes. Runtime operations cannot add, edit or delete role definitions.

Requirements: FR-01, FR-02; BR-02.

#### UserAccount

One application identity and its current contact information.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| AccountID | `INT UNSIGNED` | No | PK | AUTO_INCREMENT | Permanent account identifier. |
| LoginName | `VARCHAR(100)` | No | UQ | None | Trimmed; case insensitive unique login. |
| DisplayName | `VARCHAR(100)` | No | — | None | Account display label; duplicates allowed. |
| ContactEmail | `VARCHAR(254)` | No | — | None | Current contact email; duplicates allowed. |
| PasswordHash | `VARCHAR(255)` | No | — | None | Encoded salted password hash; never plaintext. |
| RoleCode | `VARCHAR(16)` | No | FK | None | References Role.RoleCode; immutable after creation. |
| IsActive | `BOOLEAN` | No | — | TRUE | Only 0 or 1. |

Create the account and, for CUSTOMER only, its Customer row in one audited transaction. Recheck active state and role for protected operations. Signing out also invalidates the session in the application.

Requirements: FR-01, FR-02; BR-01, BR-02; SEC-01, SEC-04.

#### Customer

One customer profile, identified by its customer account.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| CustomerID | `INT UNSIGNED` | No | PK/FK | None | References UserAccount.AccountID; shared primary key. |
| CustomerName | `VARCHAR(100)` | No | — | None | Customer contact name, distinct from the account display label. |

Exactly one profile for every CUSTOMER account; none for STAFF or ADMINISTRATOR. Contact email is read from UserAccount.ContactEmail and stored only there.

Requirements: FR-02, FR-05; BR-02.

#### OrderStatus

One fixed order lifecycle status.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| StatusCode | `VARCHAR(16)` | No | PK | None | PENDING, READY_TO_SHIP, SHIPPED or CANCELLED. |
| StatusName | `VARCHAR(30)` | No | — | None | Readable status name. |

Seed the four fixed codes. Runtime operations cannot change the definitions. Valid codes alone do not enforce valid transitions.

Requirements: FR-08 through FR-11; BR-09.

#### OrderHeader

One accepted order with its delivery snapshot and current status.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| OrderID | `INT UNSIGNED` | No | PK | AUTO_INCREMENT | Permanent identifier; also the displayed order reference. |
| CustomerID | `INT UNSIGNED` | No | FK | None | References Customer.CustomerID. |
| SubmissionReference | `VARCHAR(64)` | No | UQ* | None | Unique together with CustomerID; case sensitive. |
| SubmittedAt | `DATETIME(6)` | No | — | None | UTC acceptance time from the database clock. |
| StatusCode | `VARCHAR(16)` | No | FK | 'PENDING' | References OrderStatus.StatusCode. |
| RecipientName | `VARCHAR(100)` | No | — | None | Accepted delivery recipient. |
| StreetAddress | `VARCHAR(255)` | No | — | None | Accepted street/address text. |
| City | `VARCHAR(100)` | No | — | None | Accepted city or locality. |
| Region | `VARCHAR(100)` | Yes | — | NULL | State/region code; required when the country has a region list (`REGION_US`), otherwise optional. |
| PostalCode | `VARCHAR(20)` | No | — | None | Text preserves leading zeros and letters. |
| Country | `VARCHAR(100)` | No | — | None | Accepted country name. |
| CancellationReason | `VARCHAR(255)` | Yes | — | NULL | Required only when status is CANCELLED. |
| CancelledAt | `DATETIME(6)` | Yes | — | NULL | UTC cancellation time; required only when CANCELLED. |

At least one OrderLine is required at commit. Customer, submission reference/time and delivery fields are immutable after acceptance. Cancellation fields are both NULL unless CANCELLED; then both are required and CancelledAt >= SubmittedAt. Order value is calculated from its lines.

Requirements: FR-05 through FR-10; BR-03, BR-08 through BR-12, BR-16, BR-18.

#### Shipment

The single dispatch record for an order.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| OrderID | `INT UNSIGNED` | No | PK/FK | None | References OrderHeader.OrderID; prevents a second shipment. |
| Carrier | `VARCHAR(80)` | No | — | None | Current carrier text. |
| TrackingNumber | `VARCHAR(100)` | No | — | None | Current tracking number; not globally unique. |
| DispatchedAt | `DATETIME(6)` | No | — | None | UTC dispatch time; immutable after dispatch. |

Create only for a READY_TO_SHIP order, and set SHIPPED in the same transaction. Dispatch is not earlier than acceptance or readiness. Later carrier/tracking corrections require a reason and audit values.

Requirements: FR-10, FR-11; BR-10, BR-13, BR-18.

#### OrderLine

One product and its accepted quantity and price within an order.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| OrderID | `INT UNSIGNED` | No | PK/FK | None | References OrderHeader.OrderID; first part of the key. |
| LineNumber | `INT UNSIGNED` | No | PK | None | Positive number meaningful only inside the order. |
| ProductID | `INT UNSIGNED` | No | FK/UQ* | None | References Product.ProductID; unique within the order. |
| Quantity | `INT` | No | — | None | Positive whole number. |
| AcceptedUnitPrice | `DECIMAL(10,2)` | No | — | None | Positive accepted USD unit price. |
| AcceptedUnitCost | `DECIMAL(10,2)` | No | — | None | Product's current unit cost copied at acceptance; used for profit. |

Primary key is (OrderID, LineNumber). UNIQUE(OrderID, ProductID) separately prohibits duplicate product lines. Lines remain unchanged after acceptance, including cancellation. Product names are read from Product.ProductName.

Requirements: FR-05; BR-03 through BR-05, BR-08, BR-12.

#### Product

One catalogue product and its current name and price.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| ProductID | `INT UNSIGNED` | No | PK | AUTO_INCREMENT | Permanent product identifier. |
| ProductCode | `VARCHAR(40)` | No | UQ | None | Trimmed; case insensitive unique product code. |
| ProductName | `VARCHAR(150)` | No | — | None | Current name, including when shown on old orders. |
| CategoryCode | `VARCHAR(30)` | No | — | None | Active `PRODUCT_CATEGORY` code. |
| CurrentUnitPrice | `DECIMAL(10,2)` | No | — | None | Positive current USD price. |
| CurrentUnitCost | `DECIMAL(10,2)` | No | — | None | Positive current USD cost. |
| IsActive | `BOOLEAN` | No | — | TRUE | Only 0 or 1; only active products can be ordered. |

Create Product and Inventory together. Product identifiers/codes are immutable. Deactivation preserves the product, inventory and existing order lines.

Requirements: FR-03, FR-05; BR-01, BR-04, BR-05, BR-14; RQ-01.

#### Inventory

The current available quantity and low-stock threshold for one product.

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| ProductID | `INT UNSIGNED` | No | PK/FK | None | References Product.ProductID; shared primary key. |
| AvailableQuantity | `INT` | No | — | 0 | Nonnegative whole number. |
| LowStockThreshold | `INT` | No | — | None | Nonnegative whole number supplied when creating the product. |

Exactly one row per product. Acceptance reduces available quantity; eligible cancellation restores it once. Readiness, dispatch and tracking correction do not change it. Low stock means AvailableQuantity <= LowStockThreshold.

Requirements: FR-03, FR-04, FR-05, FR-09, FR-17; BR-06, BR-07, BR-19.

#### StockAdjustment

One manual stock adjustment and its recorded result (part one kept this inside AuditLog).

| Column | MySQL type | Null? | Key | Default | Meaning / constraint |
| --- | --- | --- | --- | --- | --- |
| AdjustmentID | `BIGINT UNSIGNED` | No | PK | AUTO_INCREMENT | Adjustment identifier. |
| ProductID | `INT UNSIGNED` | No | FK | None | References Product.ProductID. |
| ActorAccountID | `INT UNSIGNED` | No | FK/UQ* | None | Staff account, resolved from the session. |
| AdjustmentReference | `VARCHAR(64)` | No | UQ* | None | Unique with ActorAccountID; a matching retry returns the original result. |
| QuantityChange | `INT` | No | — | None | Nonzero signed change. |
| BeforeQuantity, AfterQuantity | `INT` | No | — | None | AfterQuantity = BeforeQuantity + QuantityChange and is nonnegative. |
| Reason | `VARCHAR(255)` | No | — | None | Required reason. |
| AdjustedAt | `DATETIME(6)` | No | — | None | Database clock. |
| ContextReference | `VARCHAR(64)` | No | — | None | Request context reference. |

Requirements: FR-04, FR-13; BR-06, BR-16.

### 7.3 Sessions and the failure log

**AppSession** stores one database-issued session: SessionID (PK), TokenHash (UQ; SHA-256 of the token the browser holds), AccountID (FK), SystemUser (the MySQL account allowed to use the session), ChangeSource, OpenedAt, ExpiresAt (8 hours), ClosedAt, and CloseReason (sign-out or deactivation). The runtime account cannot read it; it only calls `sp_open_session`, `sp_close_session`, and `sp_session_info`. Requirements: FR-01; SEC-01, SEC-03, SEC-04.

**RejectedOperation** is the protected failure log of FRD 9.2: RejectionID (PK), OccurredAt, OperationName, AccountID (FK, NULL when unknown), ActingSystem, ErrorCode, MySqlErrno, SqlStateCode, ErrorMessage (safe text only), ContextReference (the reference the user saw), and TargetKey. A procedure's exit handler writes it after the rollback, in its own transaction; the backend writes denied pages and failed sign-ins through `sp_record_denial`. Requirements: FR-12; SEC-06.

### 7.4 Metadata tables

| Table | Key | Columns and rules |
| --- | --- | --- |
| IndicatorValue | (IndicatorName, IndicatorValue) | Description, DisplayOrder, IsActive, CreatedAt, ModifiedAt. Lists: PRODUCT_CATEGORY, CARRIER, COUNTRY, REGION_US, ACTIVE_FLAG, CHANGE_SOURCE, CHANGE_TYPE. |
| WorkflowTransition | (WorkflowName, FromStatus, ActionCode, RoleCode) | ToStatus, ActionLabel, FormCode, DisplayOrder, IsActive. FromStatus and ToStatus reference OrderStatus; RoleCode references Role. |
| FormField | (FormCode, FieldName) | FieldLabel; InputType (TEXT, TEXTAREA, SELECT, INTEGER, MONEY, EMAIL, PASSWORD); IndicatorName (may name another field's value, such as `REGION_{country}`); IsRequired; IsReadOnly; MaxLength; MinimumValue; MaximumValue; ShowWhenField; ShowWhenValue; HelpText; DisplayOrder; IsActive. |
| RoleEntitlement | (RoleCode, AssetType, AssetName) | AssetType is PROCEDURE, SCREEN, or REPORT; Description. |
| ErrorCatalog | ErrorCode | ErrorClass (WARNING, RETRYABLE, REJECTED, CRITICAL), HttpStatus, UserMessage, CallerAction (Section 12.4). |
| AuditedTable, AuditExcludedColumn | TableName; (TableName, ColumnName) | Which tables get a history table and how their rows roll up to a root record (an order line under its order); columns never copied into history (UserAccount.PasswordHash). |

`IndicatorValue`, `WorkflowTransition`, `FormField`, and `RoleEntitlement` are audited like the business tables. Requirements: FR-24, FR-25.

### 7.5 History tables (replacing AuditLog)

Each history table mirrors its table's columns and types and adds:

| Column | MySQL type | Null? | Meaning |
| --- | --- | --- | --- |
| HistoryID | `BIGINT UNSIGNED` | No | PK, AUTO_INCREMENT. |
| PrevHistoryID | `BIGINT UNSIGNED` | Yes | Previous version of the same row (UQ). |
| ValidFrom, ValidTo | `DATETIME(6)` | No, Yes | When the version became current and stopped being current (NULL while current). |
| ChangeType | `VARCHAR(6)` | No | INSERT, UPDATE, or DELETE. |
| ChangedByAccountID | `INT UNSIGNED` | Yes | The person; NULL for build, backfill, or maintenance changes. |
| ActingSystem | `VARCHAR(288)` | No | The MySQL account (`SESSION_USER()`). |
| ChangeSource | `VARCHAR(16)` | No | UI, BATCH, BUILD, BACKFILL, BASELINE, or MANUAL. |
| CorrelationID | `VARCHAR(64)` | Yes | The request context reference. |
| ChangeReason | `VARCHAR(255)` | Yes | The reason entered for the operation. |

History rows are written only by the capture triggers and can never be edited or deleted (Section 9.5). Requirements: FR-04, FR-12 through FR-15; BR-15; SEC-05; RQ-04.

## 8. Normalization analysis

| Normal form | Evidence |
| --- | --- |
| 1NF | One product per OrderLine; address components occupy separate fields; each history row is one version of one row. No lists of product IDs or repeating line columns. |
| 2NF | Quantity and AcceptedUnitPrice depend on the complete OrderLine key `(OrderID, LineNumber)`. Current product facts remain in Product. Other tables use a single-column PK. |
| 3NF | RoleName depends on RoleCode in Role; StatusName depends on StatusCode in OrderStatus. ContactEmail belongs only to UserAccount. Current product name/price and stock facts remain in their own relations. Header delivery fields describe the accepted order, not the customer's current profile. |

Each primary or alternate key in Section 6 determines its row. ContextReference is nonunique. Accepted prices, delivery snapshots, and prior/new audit values preserve historical facts. CustomerName is a contact name; DisplayName is an account label. Derived order values and reporting joins are defined in Sections 10–11. `IndicatorValue` keeps many small coded lists in one table instead of one table per list; the cost is that a coded column cannot have a foreign key to its list, so procedures and forms validate codes against the active rows, and the gain is that a new list or code needs no DDL. History tables repeat each version's values on purpose: they record past states, and nothing reads them to decide the current state.

## 9. Integrity, validation, and business-rule enforcement

### 9.1 Rule mapping

| FRD rule | Enforcement | Verification |
| --- | --- | --- |
| BR-01 | PK/FK/UNIQUE/NOT NULL; trimmed nonblank text; fixed identifiers and ownership; specified collations. | T-01 through T-05, T-09. |
| BR-02 | Fixed roles; account/profile creation procedure; current active state and role checks. | T-06 through T-09. |
| BR-03 | Positive quantities/line numbers; order-line PK and product UQ; at least one line before commit. | T-10 through T-13. |
| BR-04, BR-05 | Lock product and stock rows; validate activity/quantity; copy the stored current price and cost; exact decimal calculations. | T-11, T-14, T-15, T-18. |
| BR-06, BR-07 | Nonnegative inventory CHECK; zero initial stock; controlled signed adjustment, acceptance, and cancellation. | T-16 through T-18, T-23, T-26. |
| BR-08, BR-15 | One transaction per operation; exception handler rolls back every business and successful-audit write. | T-19, T-20, T-32. |
| BR-09, BR-10 | Lock OrderHeader; transitions only from active `WorkflowTransition` rows, checked by `sp_order_action` and by the status guard trigger; Shipment PK/FK; shipment trigger. | T-21 through T-25, T-58, T-60. |
| BR-11 | Staff cancellation from PENDING/READY_TO_SHIP only; no shipment; required reason; stock restoration and status change together. | T-26 through T-28. |
| BR-12 through BR-14 | Runtime executes fixed procedures; no direct table writes; immutable accepted facts and append-only history; deactivation instead of deletion. | T-15, T-29 through T-31, T-63. |
| BR-16 | Scoped reference UQs; account lock, stored-content comparison, and original-result replay. | T-33 through T-36. |
| BR-17 | Account/order/product/inventory row locks; current validation; full rollback on deadlock/lock timeout. | T-37 through T-39. |
| BR-18 | UTC times; cancellation CHECK; dispatch/readiness comparison; inclusive date filtering. | T-25, T-41. |
| BR-19, BR-20 | Reporting views and queries use threshold comparison and shipped order values grouped by dispatch month. | T-40 through T-42. |
| BR-21 | Confirm commit before success; resolve saved results under the same serialization locks before retrying. | T-43, T-44. |

Implement the column and cancellation constraints in Section 7 with PK, FK, UNIQUE, NOT NULL, and CHECK. Conditional CHECKs explicitly test NULL. Adjustments, cancellations, and tracking corrections require reasons, which the history versions keep. Procedures enforce required children and shipment/status agreement because [MySQL CHECK constraints](https://dev.mysql.com/doc/refman/8.4/en/create-table-check-constraints.html) cannot query other tables.

### 9.2 Transaction boundaries

Public write procedures own `START TRANSACTION` and `COMMIT`. Each starts with `sp_begin_operation`, which resolves the person from the session, locks the account, and checks its active state and `RoleEntitlement`. Their `EXIT HANDLER FOR SQLEXCEPTION` executes `ROLLBACK`, records the attempt in `RejectedOperation` in its own transaction, and `RESIGNAL`s. Call them without an outer transaction and consume their result sets before connection reuse. Helpers never commit. Validation failures use `SIGNAL SQLSTATE '45000'`, mapped to safe API errors. Return success only after commit.

| Operation | Work committed together |
| --- | --- |
| Create/update account | Account changes, required CUSTOMER profile, and relevant nonsecret audit fields. |
| Create/update product | Product changes, the inventory row/threshold, and audit fields; new quantity is zero. |
| Adjust stock | Validate reference and signed change; update quantity; insert exactly one StockAdjustment row containing the recorded before/after result. |
| Place order | Validate every line; create header/lines with accepted prices and address; deduct stock; record acceptance, line, and stock audits. |
| Mark ready | Validate PENDING; set READY_TO_SHIP and append the status audit. |
| Dispatch | Validate READY_TO_SHIP and no shipment; insert Shipment; trigger sets SHIPPED; append shipment and status audits. This is separate from readiness. |
| Cancel | Validate PENDING/READY_TO_SHIP and no shipment; restore each line quantity; set cancellation fields/status; append stock/status audits. Lines remain unchanged. |
| Correct tracking | Validate SHIPPED, reason, and changed values; update carrier/tracking and audit old/new values. Dispatch time remains fixed. |

The audit writes in this table are history versions written by the capture triggers in the same transaction, and stock adjustments also insert their StockAdjustment row. Mark ready, dispatch, cancel, and correct tracking are actions of `sp_order_action`, the one procedure for order status changes.

### 9.3 Concurrency

Writes use READ COMMITTED and current [SELECT ... FOR UPDATE](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html) reads; stock-adjustment replay reads use FOR SHARE on immutable StockAdjustment rows. Lock required existing UserAccount rows in AccountID order, including the actor, and recheck active state/role. Next lock the affected existing order, then Product and Inventory one product at a time in ProductID order, always Product before Inventory. Hold locks until commit/rollback; product maintenance follows the same order.

Validate activity, price, and stock under these locks; update stock arithmetically from its current value. The order lock serializes dispatch/cancellation; the account lock orders deactivation against protected writes. Deadlocks/timeouts roll back the entire operation. Retry only after confirmed rollback, using the same reference and fresh validation. Do not wait for user input or external responses while holding locks. Multi-query order details use a read-only REPEATABLE READ transaction.

### 9.4 Reference reuse and uncertain results

`(CustomerID, SubmissionReference)` identifies an accepted order. Compare product/quantity pairs as a set and the stored delivery fields; ignore later catalogue changes. A matching replay returns OrderID, accepted value, and initial PENDING status. Current status remains available separately.

`(ActorAccountID, AdjustmentReference)` identifies exactly one StockAdjustment row. Compare product, reason, and signed change. A matching replay returns the saved before/after quantities. Changed content for either reference produces a conflict while preserving access to the original result; replays add no business changes or successful mutation audits.

Retain the original reference/content after a lost response. Acquire the initiating account lock and perform a current locking reference lookup before retrying. This waits for any earlier operation to commit or roll back. A still-absent result then permits a validated retry. An independent not-found lookup does not prove failure; unavailable storage or an unobtainable lock leaves the result unresolved with no new changes.

Resolve other operations from the affected record and audit context under the same account/order locks. Keep an indeterminate outcome unconfirmed; never repeat a terminal transition, stock restoration, or shipment.

### 9.5 Audit design

The final project replaces AuditLog with one history table per audited table, as the November 9 requirement asks. `AuditedTable` lists the audited tables, and the build step `database/01_schema/060_history_tables.py` generates, for each one: the history table (Section 7.5) with indexes on (root key, HistoryID), (ValidFrom, HistoryID), (ChangedByAccountID, ValidFrom), and (ChangeSource, ValidFrom); three AFTER triggers that open a version on insert, close the open version and open the next on an update that changes a value, and close it with a DELETE version on delete; two BEFORE triggers on the history table that reject any edit or delete except closing a version, even by the build account; and the audit grid views. The generator reads `information_schema` and applies only the differences, so it is safe to rerun: a new column on a table becomes a new column on its history table, and it never drops history columns (test T-94).

Per-table history fits this system because the questions it has to answer are about one record or one table: who changed this order, what it looked like when it became ready, and what changed today for the warehouse sweep. A history table with the same typed columns answers each of them with an ordinary indexed query and can rebuild a record as of any moment, which the single AuditLog of part one, with its values stored as text, could not. The cost is one table and five triggers for each audited table, and the generator writes them.

Each procedure sets the person (from the session), the change source, the request context, and the reason in session variables, and clears them at the end and in its exit handler; the triggers record those values with `SESSION_USER()` and `UTC_TIMESTAMP(6)`. A caller cannot preset the person, because `sp_begin_operation` overwrites the variables from the session.

`v_audit_grid` turns versions into one row per changed attribute by joining each version to its previous version through `PrevHistoryID`. `v_audit_grid_lag` gives the same rows with `LAG()`, the form shown in the lecture; test T-65 checks that they agree. The screen uses the pointer form because of a measurement: for one record both are fast (2.4 against 4.0 ms), but for a time range the pointer form uses each table's ValidFrom index (27 ms for the intraday changes) while the `LAG()` form must window every record's whole history first (13.9 seconds). The views keep the root record's key in two typed columns, RootID for numeric keys and RootCode for codes; our first version mixed both in one column, which stopped MySQL from pushing the record filter into each table, and one order's timeline took 7.5 seconds instead of 2.9 ms.

The record view rebuilds a record as of a time T from each of its tables' history with `ValidFrom <= T AND (ValidTo IS NULL OR ValidTo > T)`. Successful history commits with its change; a failed attempt is logged in `RejectedOperation` after the rollback, so the record survives it.

## 10. Database objects and SQL design

### 10.1 Required objects

| Object | Purpose and inputs | Requirements |
| --- | --- | --- |
| `sp_open_session`, `sp_close_session`, `sp_session_info`, `sp_record_denial` | Open a database session for a person whose password the backend verified, close it, resolve the person and role for a request, and log a denied page or failed sign-in. | FR-01; SEC-06. |
| `sp_create_account`, `sp_update_account` | Session token, context, account/profile data, password hash on creation; create fixed-role account or update allowed fields (deactivation closes the account's sessions). | FR-02. |
| `sp_create_product`, `sp_update_product` | Session token, context, product fields (category, price, cost), threshold; create product/inventory or update allowed fields. | FR-03. |
| `sp_adjust_stock` | Session token, context, product, signed change, reason, adjustment reference; return original or new before/after result. | FR-04, FR-13. |
| `sp_place_order` | Session token, context, submission reference, delivery fields, JSON array of product/quantity lines; copies price and cost; return accepted order result. The JSON is input only, not a stored column. | FR-05, FR-12, FR-13. |
| `sp_order_action` | Session token, context, order, action, JSON inputs; the one procedure for order status changes, following `WorkflowTransition` and the action's form. Replaces part one's four status procedures. | FR-08 through FR-11, FR-25. |
| `sp_begin_operation`, `sp_validate_form`, `sp_log_rejection`, `sp_clear_audit_context` | Private helpers; not executable by the runtime account. | FR-01, FR-12, FR-24. |
| `fn_indicator_ok`, `fn_indicator_domain_exists`, `fn_lookup_ok` | Check a coded value against the active `IndicatorValue` rows. | FR-24. |
| `trg_shipment_after_insert` | Update the parent OrderHeader from READY_TO_SHIP to SHIPPED when a valid shipment is inserted. | FR-10; C-04. |
| `trg_orderheader_status_guard` | Reject a status change that has no active `WorkflowTransition` row. | FR-25; BR-09. |
| Generated history tables, triggers, and `v_audit_grid`/`v_audit_grid_lag` | Section 9.5. | FR-14, FR-15. |
| `v_lookup` | Every coded list in one view (indicator values plus statuses, roles, and audited tables). | FR-24. |
| `v_order_value` | One row per order: OrderID, SUM(Quantity × AcceptedUnitPrice), and the order cost. | FR-06, FR-07, FR-16. |
| `v_order_summary` | Join header, customer, current status, order value, and optional shipment for lists/tracking. No audit join that multiplies rows. | RQ-01. |
| `v_low_stock` | Join active Product and Inventory with AvailableQuantity <= LowStockThreshold. | RQ-02. |
| `v_shipped_order_value` | One row per SHIPPED order with its dispatch time and calculated merchandise value. | RQ-03. |
| `v_order_status_timeline` | An order's status versions for the customer timeline. | FR-06. |
| `v_role_entitlement` | Each role with the screens, procedures, and reports it may use, in one SELECT. | SEC-03. |

Order input line numbers are assigned from the submitted line sequence; locking uses ProductID order independently. Validate the JSON array structure and each product/quantity before writing.

The procedures resolve the actor from `AppSession` and recheck role, entitlement, and active state; there is no actor argument. The application uses parameter binding for every input. Views are read-only report sources in the application; they do not themselves establish customer ownership. The customer query includes `CustomerID = authenticated AccountID`.

After header locking and readiness/time validation, dispatch inserts Shipment using `VALUES`. Its [AFTER INSERT trigger](https://dev.mysql.com/doc/refman/8.4/en/trigger-syntax.html) changes exactly one eligible READY_TO_SHIP header to SHIPPED or raises an error. The capture triggers write the shipment and status history; the procedure does not repeat the update. Any failure rolls back the shipment, trigger update, and audits together.

### 10.2 Index design

Primary and unique keys provide the indexes stated in Section 6. Each foreign key has an index with the FK columns as its leftmost columns; reuse an existing suitable index instead of creating a duplicate.

| Table | Index columns | Use | Measured without → with |
| --- | --- | --- | --- |
| OrderHeader | (SubmittedAt, OrderID) | Orders grid sort and keyset paging; dashboard day queries. | First page 49.4 → 1.6 ms; orders placed today 18.2 → 1.8 ms. |
| OrderHeader | (CustomerID, SubmittedAt, OrderID) | Customer order history and its sort order. | 4.9 → 1.2 ms. |
| OrderHeader | (StatusCode, SubmittedAt, OrderID) | Staff status-filtered orders and their counts. | Count of cancelled orders 15.7 → 1.3 ms. |
| Shipment | (DispatchedAt, OrderID) | Shipped today on the dashboard; monthly shipped sales. | Shipped today 18.2 → 1.7 ms. For a whole month of RQ-03 it gives no gain (43.1 → 45.9 ms): finding the month's shipments is cheap either way, and the time goes into joining their order lines. |
| Each history table | (root key, HistoryID) | One record's audit timeline; finding the open version in the triggers. | Order timeline 541 → 3.3 ms. |
| Each history table | (ValidFrom, HistoryID); (ChangedByAccountID, ValidFrom); (ChangeSource, ValidFrom) | Audit trail date, person, and source filters. | Default audit view 3.6 ms. |
| Product | (CategoryCode, ProductCode) | Category filters on products. | Small table. |
| RejectedOperation | (OccurredAt, RejectionID); (AccountID, OccurredAt) | Rejected operations grid. | Small table. |

The measurements come from `docs/evidence/performance-study.md` (120,000 generated orders; each index made invisible for the "without" run). The study also changed one query: the orders grid's category filter is an EXISTS subquery that MySQL ran as a semijoin, collecting and sorting every matching order before taking one page (177 ms); asking for `NO_SEMIJOIN` lets it walk the (SubmittedAt, OrderID) index and stop when the page is full (2.3 ms).

Indexes add storage and write cost. Use EXPLAIN and measured report queries to justify additions.

### 10.3 Build and initialization

Use `build/`, `database/`, and `docs/`. The ordered `database/manifest.txt` creates the database and MySQL identities/role, reference/core/relationship tables and constraints, views/procedures/trigger, grants, seed data, then validation. An operational BuildLog records script attempts, tag, commit SHA, start/end times, outcome, and sanitized errors; retain file logs when database logging fails.

`build/build_database.sh` validates tools, configuration, connectivity, the exact Git tag, and manifest entries before creating the target. Reject unsafe, missing, duplicate, or misordered entries; stop on script/validation failure. Record the resolved commit. Require explicit confirmation before replacing an existing database. Do not use `--force` or assume DDL can roll back the entire build.

The manifest runs the history table generator after the schema scripts; it loads before any change, so a broken generator stops the build safely. The build also creates a read-only warehouse account and records the tag and commit in `SchemaVersion`, and every stored routine carries the release tag in its comment. Seed the three roles and four statuses before fictional accounts/products/orders. A local setup command provisions the first administrator from a hidden prompt or environment-supplied password, storing only its hash. Keep default passwords out of Git. Seed business workflows retain successful audits and a bootstrap context.

Validate objects, keys/constraints, lookups, seed counts, required children, orphan checks, shipment/status agreement, and report results. Preserve execution order, timestamps, errors, and validation output in the build evidence.

## 11. Query and report design

All reports use the FRD's role rules. UTC date filters use `timestamp >= start_date` and `timestamp < end_date + INTERVAL 1 DAY`, including the entire final day without wrapping indexed timestamp columns in a function. Reject reversed or invalid dates. Amounts display as USD with two decimal places.

| Query | Tables/view and SQL features | Output and order |
| --- | --- | --- |
| RQ-01 | Orders grid (`app/grids.py`); detail joins OrderLine/Product and optional Shipment; scoped parameterized filters; status versions from OrderHeaderHistory. | Order reference, submitted time, status, value; customer reference/name for staff/admin only. Sort SubmittedAt DESC, OrderID DESC. Detail lines sort LineNumber; the status timeline sorts by HistoryID. Display current product name with accepted quantities/prices and accepted address. |
| RQ-02 | v_low_stock; Product/Inventory JOIN and threshold WHERE. | Active code/name, available quantity, threshold. Sort AvailableQuantity ASC, ProductCode ASC. |
| RQ-03 | v_shipped_order_value; date filter, GROUP BY dispatch year/month, COUNT and SUM. | One count/value per month in ascending month order; each order appears once. Unshipped/cancelled orders excluded. Empty range returns no month rows and overall count/value zero. |
| RQ-04 | `v_audit_grid` (all history tables) joined to UserAccount; the order filter includes line and shipment changes; optional table, attribute, actor, source, and date filters; the record as of a time from the history tables. | Event, actor, UTC time, context, reason and prior/new values, sorted by time and version. |
| RQ-05 | Dashboard (`/api/dashboard`): day-range aggregates over OrderHeader, OrderLine, and Shipment; open statuses from WorkflowTransition; codes decoded through IndicatorValue. | Figures with last week's values, 30-day trend, and breakdowns; each links to the filtered grid. |
| RQ-06 | Reporting database (`warehouse/reports.py`): aggregate tables and the fact table with its dimensions. | Quarter and region; quarter and category; month; top 10 products by profit; data-as-of time. |

The line aggregation occurs before any join to audit history, so multiple lines or events cannot inflate sales counts or values. The customer timeline selects only OrderHeader.StatusCode events and omits actor/reason fields. Order-reference and submission-reference lookups apply the same ownership filter.

The validation query for missing required children uses `NOT EXISTS`, such as finding an OrderHeader with no OrderLine.

Grids are whitelists in `app/grids.py`: the server builds the WHERE clause only from the filters a grid defines, binds every value, and matches text prefixes literally. Scrolling grids use keyset paging: the next page starts after the sort key of the last row the browser holds, so page 2,000 costs the same as page 1 (1.5 ms against 211 ms with OFFSET). The audit grid is a search screen with numbered pages and a depth cap. Counts are a separate request, cached for 30 seconds.

### 11.1 Performance and growth

Our target is the generated volume, 120,000 orders over 18 months (about 440,000 rows, plus their history), with eight people writing at the same time. The study measures each workload below at that size.

| Workload | Design | Measured (`docs/evidence/performance-study.md`) |
| --- | --- | --- |
| Reads | Bound list pages; use stable sort keys and indexed filters. Capture EXPLAIN for customer history, staff status filters, monthly sales, and order audit history; the Control page shows the same plans live (FR-29). | Every grid's first page and filters in 1.0 to 2.2 ms; page 2,000 in 1.5 ms; an order's audit timeline 2.9 ms; the dashboard 88 ms end to end. |
| Updates and deletes | Use keyed row updates in short transactions. Use cancellation/deactivation for business history; runtime deletion is denied. Authorized fixture cleanup occurs only in a disposable test database. | One order action p50 9.6 ms while eight customers order at once. |
| Large batches | Process sample-data loads in bounded committed batches. Each business order and its audits remain one indivisible transaction. Report counts and elapsed time. | 439,550 rows generated in 61 s; 300 orders through the procedure on one connection at 244 per second. |
| High transaction volume | Exercise simultaneous requests using separate connections, especially the same stock row and order. Measure throughput, lock waits, deadlocks, and final invariants; avoid holding locks during page rendering. | Eight connections: 519 orders per second, p95 29.0 ms, no deadlocks; eight connections competing for 200 units sold exactly 200; all invariants 0 afterwards. |
| Large extracts | Apply authorization/date limits, stream or page results, and use a consistent read snapshot when an extract must represent one point in time. Measure returned rows, elapsed time, and memory use. | The first warehouse sweep extracts 546,000 history rows in one snapshot and publishes in 6.0 s; an incremental sweep of about 1,000 rows takes 0.8 s. Quarterly revenue and profit takes 615 ms on MySQL and 17 ms on the warehouse. |

Accommodate growth by tuning measured queries, indexes, page sizes, and host resources.

### 11.2 Warehouse and reporting design

The sweep (`warehouse/sweep.py`) follows the warehouse lecture: watermarks, a fixed upper bound, and an idempotent merge. It connects with the read-only warehouse account and opens `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`, taking the database time as the upper bound. For each source history table (orders, lines, shipments, products, customers) it reads `watermark - 2 minutes < ValidFrom <= upper bound`; the lookback catches a transaction that committed just after the previous sweep. Each extract is written to a CSV file (the landing zone) and copied into its staging table with the sweep number. In one DuckDB transaction the sweep then upserts the newest version of each key into the core tables, replacing a row only when the incoming history version is newer, adds new versions to the type 2 product and customer dimensions, reconciles shipped orders and revenue with the same snapshot, and moves the watermarks. A failure before the commit rolls everything back and logs the sweep as failed. Finally it rebuilds the reporting database in one transaction: `fact_sales` (one row per shipped line, joined to the product version valid at dispatch), the date, region, product, and customer dimensions, the quarterly and monthly aggregates, and the data-as-of time.

The reports page runs a sweep on demand, and `python3 -m warehouse.sweep --every 900` runs one every 15 minutes. `warehouse/powerbi_pull.py` simulates the Power BI import: it opens the reporting database read-only and runs every report query. The tables are described in `docs/WarehouseERD.md`.

## 12. Security, privacy, and backup assumptions

### 12.1 Permissions and database access

| Capability | Customer | Staff | Administrator |
| --- | --- | --- | --- |
| Active catalogue | Read | Read | Read |
| Submit order / read orders | Submit and read own | Read all | Read all |
| Product/stock maintenance | None | Allowed | None |
| Ready, dispatch, cancel, correct tracking | None | Allowed under lifecycle rules | None |
| Account/profile maintenance | None | None | Allowed |
| Low stock | None | Read | Read |
| Sales and complete audit reports | None | None | Read |
| Daily dashboard and order grids | None | Read | Read |
| Warehouse sweep and warehouse reports | None | None | Allowed |
| Delete business history or update/delete audit rows | None | None | None |

The database account used by the backend receives a role `app_runtime` with required SELECT privileges and EXECUTE on the public procedures only, plus SHOW VIEW on the two audit views so their plans can be explained (FR-29). It has no direct INSERT/UPDATE/DELETE, DDL, grant privileges, EXECUTE on the private helpers, or access to session hashes. A separate warehouse account can only read the history tables the sweep extracts, the tables it reconciles against, and the lookups. Write procedures and the trigger use a dedicated SQL SECURITY DEFINER identity with only the table/column privileges they require; its interactive login is locked. Build credentials are separate and are never used by the running application.

Application CUSTOMER/STAFF/ADMINISTRATOR roles are stored in UserAccount. The backend enforces the matrix and ownership for every request; procedures independently resolve the actor from the session and validate its current role, entitlement (`RoleEntitlement`), and status. Clients cannot submit SQL or call procedures directly. The application administrator has no database-administrator privileges. Finalized data can change only through the permitted procedure fields and transitions.

### 12.2 Authentication and request protection

Use Werkzeug salted `scrypt` hashes; never return or audit PasswordHash. The database issues the session and stores only a hash of its token; the signed Flask cookie holds the token. Rotate on sign-in, close the database session on sign-out or deactivation, and recheck account activity/role on protected requests. Old signed-out cookies must fail.

Use HttpOnly/SameSite=Lax cookies, Secure for HTTPS, Flask-WTF CSRFProtect for modifying requests, a strict Content Security Policy, output escaping, bound SQL parameters, and input length/range/precision/field validation. Use HTTPS and verified MySQL TLS for non-local connections. Restrict credentials, session files, logs, keys, and backups. Use fictional data; logs exclude passwords/hashes, cookies/tokens, connection strings, and full addresses.

### 12.3 Backup and recovery

Create a timestamped InnoDB backup with [mysqldump](https://dev.mysql.com/doc/refman/8.4/en/mysqldump.html) using `--single-transaction --routines --triggers`, including schema/data, views, routines, and triggers. Avoid concurrent DDL. Keep a restricted copy separately and preserve the build version and grants/definer configuration; a schema dump does not recreate MySQL accounts.

Restore into a separate empty database with the required MySQL identities, grants, locally supplied secrets, and definer settings. Verify objects, row counts, relationships/required children, audit history, permissions, and smoke tests. Record backup time, restore duration, and results. Recovery reaches the backup timestamp; later changes may be lost. `tests/test_backup_restore.py` runs this procedure end to end against an empty server, and `tests/test_crash_recovery.py` runs the crash test below.

The warehouse and reporting files are rebuilt from the operational history by a sweep, so they need no backup of their own.

Crash tests use intact persistent storage and Section 3's durability settings. Check that committed records/audits survive and incomplete work disappears. Test session termination separately from a server crash; resolve uncertain results under Section 9.4.

### 12.4 Error handling

Every error code is a row of `ErrorCatalog` with one of four classes, an HTTP status, a user message, and what the caller should do. The backend answers every error from it and adds the request reference, which is also the CorrelationID of any history written and the ContextReference of the RejectedOperation row.

| Class | Meaning | HTTP status | Caller action | Examples |
| --- | --- | --- | --- | --- |
| WARNING | Completed, with a note. | 200 or 201 | Show the note. | `warning:replayed`, `warning:low_stock` |
| RETRYABLE | Nothing changed, or the outcome is not known yet. | 503 | Retry with the same reference; for `unconfirmed`, check the record first. | `unavailable`, `unconfirmed`, `mysql:1213`, `mysql:1205`, `failed:sweep` |
| REJECTED | The request must be corrected. | 400, 401, 403, 404, 409 | Fix the input, sign in, or refresh a stale page; a conflict can be retried once the cause is resolved. | `invalid:*`, `unauthenticated`, `forbidden:*`, `not_found:*`, `conflict:*` |
| CRITICAL | A rule was broken or something unexpected failed; the change was rolled back. | 500 | Stop and report it with the reference. | `mysql:3819`, `mysql:1452`, `unexpected` |

Four codes do not follow the table: `forbidden:history_is_append_only` is CRITICAL with status 403, and `conflict:transition`, `conflict:transition_result`, and `conflict:shipment_status` are CRITICAL rather than REJECTED, because they mean a change went around the workflow, not that a page was out of date.

The lookup tries the exact code, then the prefix before the colon, then `unexpected`, so a new detailed code still gets a sensible class.

## 13. Test plan and acceptance criteria

Use a disposable database with fictional accounts for each role, including two customers/staff, active/inactive products, boundary stock levels, all order statuses, and dispatches at date/month boundaries. The $55 order contains two $20 units and one $15 unit; another shipped order worth $40 gives $95 total.

Results for version 1.7 are in `docs/evidence/test-results.txt`: a fresh build of the release tag followed by the database (96 checks), application (70), warehouse (22), and build (13) suites in `tests/`. Each PASS line there is the actual result of the test with that ID; the SQL, procedure calls, and HTTP requests it ran are in the named suite. The performance study (T-50) is in `docs/evidence/performance-study.md`. Server crash recovery (T-44) and backup restoration (T-45) need control of the MySQL server, so they run on their own (`tests/test_crash_recovery.py`, `tests/test_backup_restore.py`); their results are in `docs/evidence/crash-recovery.txt` and `docs/evidence/backup-restore.txt`. Part one's results are in `docs/evidence/database-verification.txt`. Record setup, SQL/HTTP action, expected/actual result, pass/fail, and query/log evidence for every test and parameter variant. Use an isolated identity for constraint tests and the actual runtime identity for permission tests. Inject failures only in the disposable environment.

| Test | FRD acceptance | Action | Expected result |
| --- | --- | --- | --- |
| T-01 | AC-01, AC-15 | Insert a duplicate primary key. | PK violation; existing row unchanged. |
| T-02 | AC-01, AC-15 | Insert a row with a missing FK parent. | FK violation; no orphan. |
| T-03 | AC-01, AC-02 | Reuse a login/product code with case and surrounding-space variations. | Duplicate rejected after normalization. |
| T-04 | AC-01, AC-15 | Supply NULL and, separately, blank required text. | Each invalid input rejected. |
| T-05 | AC-02, AC-15 | Supply invalid boolean/domain values and overlength text. | Each rejected without truncation or partial changes. |
| T-06 | AC-01 | Administrator creates one account for each role. | CUSTOMER has one profile; other roles have none; changes audited. |
| T-07 | AC-01, AC-11 | Attempt invalid-password sign-in and an unlisted role operation. | Each denied with safe error and protected failure entry. |
| T-08 | AC-01, AC-11 | Deactivate an account; separately sign out and replay its previous cookie. | Next protected request denied in each case. |
| T-09 | AC-01, AC-09 | Attempt to change role, identifiers, or customer ownership. | Rejected; original links retained. |
| T-10 | AC-03 | Submit the $55 fixture order. | One PENDING order, correct lines/value, stock deducted once, audits present. |
| T-11 | AC-02, AC-03 | Submit zero/negative/fractional quantities; zero/negative or overprecision prices. | Each invalid value rejected. |
| T-12 | AC-03 | Submit an order with no lines. | Entire request rejected. |
| T-13 | AC-03 | Repeat a product in two order lines. | Entire request rejected; no stock effect. |
| T-14 | AC-03 | Include an inactive or insufficient-stock product among valid lines. | Entire order rejected, including its otherwise valid lines. |
| T-15 | AC-03, AC-04 | Change current product name/price and customer details after acceptance. | Current name displayed; accepted price, quantity, and delivery details unchanged. |
| T-16 | AC-02 | Create a product with a valid threshold. | Exactly one inventory row with quantity zero; creation audited. |
| T-17 | AC-02 | Apply a valid positive and a valid negative adjustment. | Correct before/after values, reference and reason retained per operation. |
| T-18 | AC-02 | Adjust to exactly zero; separately attempt negative result, zero change, or missing reason. | Zero result accepted; each invalid case rejected. |
| T-19 | AC-07 | Force a write failure after an order header/stock change but before commit. | Header, lines, stock changes and successful audits all rolled back. |
| T-20 | AC-07 | Force required audit insertion to fail. | Entire associated business operation rolled back. |
| T-21 | AC-05 | Mark a pending order ready. | READY_TO_SHIP and status audit committed; no stock change. |
| T-22 | AC-05 | Attempt skipped/backward/terminal transitions or an unknown status. | Each rejected without state changes. |
| T-23 | AC-05, AC-15 | Dispatch a ready order with valid shipment details. | One Shipment; trigger updates header to SHIPPED; no stock deduction; audits present. |
| T-24 | AC-05 | Fail dispatch after readiness committed; separately attempt missing tracking or a second shipment. | Readiness retained on failed dispatch; no partial shipment/status/audits; invalid duplicates rejected. |
| T-25 | AC-05 | Try to supply the dispatch time in the dispatch form, then dispatch. | The time field is refused as unknown; the dispatch time comes from the database clock, so it cannot be earlier than readiness. |
| T-26 | AC-06 | Cancel an eligible order with a reason. | Header CANCELLED; stock restored once; lines retained; audits present. |
| T-27 | AC-06 | Cancel the same order again. | No additional stock or audit mutation. |
| T-28 | AC-06 | Cancel a shipped order, omit reason, or use an unauthorized role. | Each denied without changes. |
| T-29 | AC-05 | Correct shipped tracking with a reason. | Only requested carrier/tracking fields change; dispatch time fixed; prior/new values audited. |
| T-30 | AC-04, AC-11 | Customer requests another customer's order, shipment, or submission result. | No other-customer data; own timeline omits actor/reason. |
| T-31 | AC-09, AC-11 | Runtime/admin role attempts direct writes, history deletion, or audit modification. | Denied by grants or controlled operation rules. |
| T-32 | AC-07, AC-15 | Kill a database session after uncommitted business and audit writes. | Its full transaction rolls back; earlier committed data remains. |
| T-33 | AC-08 | Replay a committed order and adjustment with identical content. | Original results returned; no new records, stock changes, or successful mutation audits. |
| T-34 | AC-08 | Reuse either reference with changed content. | Conflict; original result remains accessible to its owner. |
| T-35 | AC-08 | Different customers/staff use the same reference text. | Independent scoped results; no cross-account disclosure. |
| T-36 | AC-08 | Retry a fully rolled-back request using its original reference. | One valid new result after revalidation. |
| T-37 | AC-08 | Two customers compete for the last unit. | Exactly one success; final stock zero. |
| T-38 | AC-08 | Concurrent stock adjustments; inject a lock timeout/deadlock in a separate case. | No lost committed change; failed transaction fully rolled back. |
| T-39 | AC-08 | Race dispatch against cancellation; separately race two dispatches. | One permitted terminal outcome and at most one shipment. |
| T-40 | AC-10 | Threshold 3 with stock 2, 3, and 4, including an inactive product. | Only active quantities 2 and 3 appear, correctly ordered. |
| T-41 | AC-10 | Query $55/$40 shipped orders at date/month boundaries; include unshipped/cancelled controls. | Two shipped orders total $95 in correct UTC groups; inclusive final day; controls excluded. |
| T-42 | AC-10 | Query empty reports and an invalid date range. | Defined empty/zero output; reversed range rejected. |
| T-43 | AC-12 | Lose the commit response while the original transaction is still resolving; retry same reference. | Unconfirmed first response; serialization yields one committed result or safe retry, never duplicates. |
| T-44 | AC-12 | Stop the database abruptly with committed and incomplete transactions; restart on intact storage. | Committed rows/audits survive; incomplete effects absent; outage shown as unavailable. |
| T-45 | AC-13 | Backup and restore to an empty database; run data/access checks. | Data, objects, relationships, audit history and access controls restored to the recorded backup point. |
| T-46 | AC-11 | Submit SQL-like text and missing/invalid CSRF tokens to direct endpoints. | Text cannot change SQL structure; invalid CSRF requests rejected. |
| T-47 | AC-14 | Build from a selected valid tag into a fresh database. | Recorded tag/commit/order, required objects/data, and passing validation. |
| T-48 | AC-14 | Exercise each prerequisite/tag/manifest/connectivity/script/validation failure and unapproved database replacement. | Build stops safely; usable sanitized failure log; existing target protected. |
| T-49 | AC-09 | Query an order audit including stock/shipment events; filter another record, actor, and dates. | Complete correctly ordered matching events; no secret values. |
| T-50 | AC-15 | Run indexed reports on larger reproducible fixtures and exercise batch/concurrent/extract workloads. | Correct results; recorded row counts, plans, timings, and justified index choices. |
| T-51 | AC-11, AC-15 | Complete each permitted workflow through its role's page and direct endpoint. | Matching permissions/validation/results; denied roles cannot bypass the UI. |
| T-52 | AC-01 | Use a forged session token, and a real token from another MySQL account. | Refused; the attempt is logged with an unknown actor. |
| T-53 | AC-01, AC-18 | Preset the audit actor variable before calling a procedure. | History records the session's person and the application's MySQL account. |
| T-54 | AC-01 | Delete a RoleEntitlement row, call the procedure, restore the row. | Refused while the row is missing; allowed after. |
| T-55 | AC-17 | Use an unknown category, then insert it into IndicatorValue. | Refused, then accepted with no other change. |
| T-56 | AC-17 | Use a region outside REGION_US and a country outside COUNTRY, in the procedure and through the API. | Each refused, naming the field. |
| T-57 | AC-01 | Staff try to place an order. | Refused by entitlement. |
| T-58 | AC-05, AC-17 | A customer takes a staff action; anyone uses an unknown action. | Refused (`forbidden:transition`, then `conflict:status` or `invalid:action`). |
| T-59 | AC-17 | Dispatch without tracking, with an extra field, or with an unknown carrier; cancel without a reason. | Each refused, naming the field. |
| T-60 | AC-17 | Change OrderHeader.StatusCode directly to a status with no transition. | The status guard trigger refuses it. |
| T-61 | AC-17 | Customer cancels with the customer row inactive, then another customer's order, then with the row active. | Refused; not found; then cancelled with stock restored. |
| T-62 | AC-07 | Make a procedure fail after its writes. | The attempt is in RejectedOperation although the transaction rolled back. |
| T-63 | AC-18 | The build account updates or deletes history rows. | Refused (`forbidden:history_is_append_only`). |
| T-64 | AC-01 | Resolve a session; use a signed-out token. | The signed-in person; then refused. |
| T-65 | AC-18 | Compare every live row with its open history version; compare the two audit grid views. | No differences; same rows. |
| T-66 | AC-01, AC-11 | Sign in with a wrong password, an unknown login, and each role. | Same refusal for both failures, both logged; each role lands on its first screen. |
| T-67 | AC-01, AC-11 | Read a role's menu; open an unentitled page; delete and restore an entitlement row. | Only entitled screens; refusal logged; screen closes and reopens with the row. |
| T-68 | AC-16 | Page through the orders grid three rows at a time; send a malformed cursor. | Pages join with no gap or duplicate in SQL order; cursor refused. |
| T-69 | AC-16 | Request a grid count twice. | Matches SQL; the second answer comes from the cache. |
| T-70 | AC-16 | Ask the audit grid for page 100,000. | Capped at page 200. |
| T-71 | AC-17 | Insert a carrier, dispatch with it, deactivate it, use it again. | Offered and accepted at once; refused after deactivation. |
| T-72 | AC-17 | Submit a product form with bad values and an undefined field. | 400 with one message per field. |
| T-73 | AC-17 | Compare offered actions per role; activate the customer cancel row. | Actions match the active rows; customers can then cancel with no code change. |
| T-74 | AC-07, AC-11 | Trigger insufficient stock and a stale-page action through the API. | Catalog class, status, and message; the reference matches the RejectedOperation row. |
| T-75 | AC-11 | Read the headers of a page, an API response, and the sign-in response. | Content Security Policy and framing protection; no caching of API responses; HttpOnly, SameSite cookie. |
| T-76 | AC-11 | Call the API and a page without a session. | 401 with `unauthenticated`; redirect to sign-in. |
| T-77 | AC-18 | Open an order's history, its record as of the ready time, the filtered audit grid, and a metadata change. | Every status change with person and source; the action's reference is the correlation ID; the past record shows READY_TO_SHIP and no shipment; the metadata change is audited. |
| T-78 | AC-16 | Read the dashboard for today; send a malformed date. | Counts match SQL; open statuses come from the workflow; date refused. |
| T-79 | AC-01 | Edit a customer account, changing the profile name. | Saved; the read-only role comes from the stored record. |
| T-80 | AC-19 | Read the warehouse status before any sweep; run a sweep that cannot connect. | No sweep yet; then `failed:sweep` and the failed sweep listed with its reason. |
| T-81 | AC-19 | Run the first sweep. | Every history row extracted up to the upper bound; core counts equal the operational database; reconciliation MATCH. |
| T-82 | AC-19 | Run a sweep with no new changes. | Core and dimensions unchanged; watermarks at the new upper bound. |
| T-83 | AC-19 | Place, ship, and cancel orders; sweep. | Each order at its latest status; MATCH. |
| T-84 | AC-19 | Replay the first sweep's staged rows on top of newer data. | Nothing rolls back or duplicates. |
| T-85 | AC-19 | Change a product's category between two shipped orders; sweep. | A new product version; each sale keeps the category at its dispatch. |
| T-86 | AC-19 | Fail a sweep at connect time and after loading; then sweep normally. | Logged as failed; no watermark or staged row changes; the next sweep catches up. |
| T-87 | AC-19 | Read the reporting database and every report. | Data-as-of recorded; quarterly totals equal the operational shipped revenue and profit. |
| T-88 | AC-19 | Use the warehouse account to read accounts or sessions, write, or call a procedure. | Every attempt refused. |
| T-89 | AC-19 | Run the Power BI pull from the command line. | Every report printed with its data-as-of time and saved as evidence. |
| T-90 | AC-19 | Inspect the landing zone of the first sweep. | One CSV per table with the extracted row count. |
| T-91 | AC-21 | Open the Control page as staff and as an administrator; request every listed plan and one that is not listed. | Staff refused; every listed plan returned (the `LAG()` plan without running it); the unlisted query refused. |
| T-92 | AC-21 | Run the direct writes. | Both refused by MySQL with error 1142; the price and the history rows unchanged. |
| T-93 | AC-21 | Call the workflow procedure as the administrator for a pending order. | Refused with `forbidden`; the order still PENDING; the attempt in RejectedOperation with the request's reference. |
| T-94 | AC-07, AC-14 | Add a column to an audited table on a built database, and run the history table generator twice. | The history table, its triggers, and the audit views gain the column; the second run finds nothing to do; the recorded versions are kept, and the next change records the new column. |

## 14. Requirement traceability

| Requirement | Main data/objects | Enforcement/design | Test evidence |
| --- | --- | --- | --- |
| FR-01 | UserAccount, Role | Session, active/role checks; Section 12. | T-07 through T-09, T-30, T-46, T-52, T-64, T-66, T-76. |
| FR-02 | UserAccount, Customer, account procedures, history tables | Fixed role; shared profile key; audited atomic changes. | T-03 through T-09. |
| FR-03 | Product, Inventory, product procedures | Unique code; valid prices; one inventory row; deactivation. | T-03, T-05, T-15, T-16. |
| FR-04 | Inventory, StockAdjustment, sp_adjust_stock | Locked signed change; reason; scoped reference/result. | T-17, T-18, T-33 through T-38. |
| FR-05 | OrderHeader, OrderLine, Product, Inventory, sp_place_order | Accepted snapshots; stock validation; complete audited transaction. | T-10 through T-15, T-19. |
| FR-06, FR-07 | Orders grid, OrderLine, Shipment, OrderHeaderHistory | RQ-01; ownership and role filters. | T-15, T-30, T-51. |
| FR-08 | OrderHeader, WorkflowTransition, sp_order_action | Locked PENDING to READY_TO_SHIP. | T-21, T-22. |
| FR-09 | OrderHeader, OrderLine, Inventory, sp_order_action | One restoration and terminal cancellation. | T-26 through T-28, T-39. |
| FR-10 | Shipment, OrderHeader, sp_order_action, shipment trigger | Unique shipment and atomic SHIPPED transition. | T-23 through T-25, T-39. |
| FR-11 | Shipment, history tables, sp_order_action | Allowed fields only; reason; immutable dispatch time. | T-29. |
| FR-12 | All write procedures and InnoDB tables | Exception rollback including successful audits. | T-19, T-20, T-24, T-32. |
| FR-13 | Scoped UQs, row locks, procedure reference checks | Replay/content conflict; serialization. | T-33 through T-39, T-43. |
| FR-14 | History tables, generated capture triggers | Versions with actor, database account, context, and time; append-only; atomic with the change. | T-06, T-10, T-16, T-17, T-20, T-49, T-53, T-63, T-65, T-94. |
| FR-15 | v_audit_grid, history tables, UserAccount, RQ-04 | Administrator-only history, filters, and record as of a time. | T-31, T-49, T-77. |
| FR-16 | v_order_value, v_shipped_order_value, RQ-03 | One order value before monthly aggregation. | T-41, T-42. |
| FR-17 | v_low_stock, RQ-02 | Active products at/below threshold. | T-40, T-42. |
| FR-18 | Flask routes, page forms/reports | Section 4; consistent safe API/UI results. | T-07, T-08, T-30, T-46, T-51. |
| FR-19, FR-20 | InnoDB durability, locks, saved references/history | Crash recovery; availability and uncertain-result handling. | T-32, T-43, T-44. |
| FR-21 | Backup/restore process and grants | Section 12.3; separate protected copy and verification. | T-45. |
| FR-22 | Dashboard endpoint, orders grid | RQ-05; figures link to filtered grids. | T-78; dashboard screenshots. |
| FR-23 | `app/grids.py`, grid endpoints | Whitelisted filters, keyset paging, cached counts, server-side customer scope. | T-30, T-46, T-68 through T-70. |
| FR-24 | IndicatorValue, FormField, v_lookup, form validation | Section 4.3; same rules in browser, backend, and database. | T-55, T-56, T-59, T-71, T-72, T-79. |
| FR-25 | WorkflowTransition, sp_order_action, status guard trigger | Section 4.3; choke point and trigger. | T-58, T-60, T-61, T-73. |
| FR-26 | `warehouse/sweep.py`, warehouse tables | Section 11.2. | T-80 through T-86, T-88, T-90. |
| FR-27 | Reporting database, `warehouse/reports.py`, `warehouse/powerbi_pull.py` | Section 11.2. | T-87, T-89. |
| FR-28 | `tools/generate_data.py`, `tools/simulate_activity.py` | Batched backfill with invariant checks. | `docs/evidence/data-generation.txt`; T-50. |
| FR-29 | Control page (`app/control.py`), `RoleEntitlement` CONTROL row, SHOW VIEW on the audit views | Fixed statements only; plans through the application account. | T-91 through T-93. |
| SEC-01 through SEC-03 | Sessions, UserAccount, procedures/scoped queries | Current identity, role, active state, and ownership. | T-06 through T-09, T-28, T-30, T-51, T-52, T-54, T-57, T-67. |
| SEC-04, SEC-05 | Password library, TLS, runtime/definer grants | Protected secrets/sessions; restricted writes/history. | T-08, T-31, T-45, T-51, T-75; inspect hashes, cookies, TLS and grants. |
| SEC-06, SEC-07 | RejectedOperation, ErrorCatalog, validation, bound parameters, CSRF | Safe errors and protected input handling. | T-07, T-19, T-44, T-46, T-62, T-74. |
| C-01 through C-03 | README, docs, scripts, manifest and release tag | Section 3 and Section 10.3. | T-47, T-48; compare documented versions and schema/ERD. |
| C-04, C-05 | Trigger, reports, indexes, architecture/API/wireframes | Sections 4, 8, 10 and 11. | T-23, T-32, T-50, T-51; inspect SQL feature and diagram coverage. |

The final demonstration uses the same test IDs. The executed results, build log, performance plans, and screenshots are in `docs/evidence/`.

## 15. Revision history

| Version | Date | Changes |
| --- | --- | --- |
| 1.3 | October 25, 2026 | Midterm submission. |
| 1.4 | November 26, 2026 | Final project: database-issued sessions and the database clock in every procedure (Sections 9.2, 12.2); per-table history tables replacing AuditLog (Sections 7.5, 9.5); metadata tables, workflow procedure, and error catalog (Sections 4.3, 7.4, 12.4); web application API (Section 4.2); warehouse and reporting design (Section 11.2); measured indexes and performance (Sections 10.2, 11.1); tests T-52 to T-90 and traceability for FR-22 to FR-28. |
| 1.5 | November 27, 2026 | Control page with database checks (Section 4.2, FR-29): query plans, refused direct writes, and a refused workflow action; SHOW VIEW on the audit views (Section 12.1); tests T-91 to T-93. Architecture and wireframes redrawn from the part one drawing (Section 4.1). |
| 1.6 | December 2, 2026 | The remaining planned tests are automated (T-06, T-16, T-21, T-38, T-40, T-43, T-47), and T-25 now checks that the dispatch time comes from the database clock. The low-stock list is sorted as RQ-02 says, and a connection lost in the middle of a change now answers `unconfirmed`, as Section 12.4 describes. |
| 1.7 | December 4, 2026 | An upgrade in place: test T-94 and a demo step add a column to a populated database, and the history table generator brings its history table along (Section 9.5). Orders to a country without a state list are accepted, and malformed grid requests are refused with 400. Corrections to the relational schema, the audited metadata tables, the RQ-01 timeline, the error-class exceptions (Section 12.4), and the traceability matrix. |

Responses to the professor's midterm questions are in [MidtermFeedback.md](MidtermFeedback.md).
