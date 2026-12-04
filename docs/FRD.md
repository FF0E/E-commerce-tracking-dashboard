# Functional Requirements Document

## 1. Project Identification

| Item | Information |
| --- | --- |
| Project title | E-commerce Order Tracking Dashboard |
| Prepared by | Bernardo Xie He & Henry Zhou |
| Course | 01:198:437:01 |
| Date | December 4, 2026 |
| Version | 1.10 |
| Repository | https://github.com/annberjin/E-commerce-tracking-dashboard |

## 2. Business Problem and Project Purpose

### 2.1 Business Problem

The project models an online retailer that stores order and inventory records in different spreadsheets and operational files. Staff must compile information from multiple sources to verify stock, determine order status, and identify record changes. This can result in the ordering of unavailable products, inconsistent status information, and incomplete transaction histories.

### 2.2 Project Purpose

The E-commerce Order Tracking Dashboard will provide a relational database system for managing orders, inventory, shipment information, user access, audit history, and sales reports. Customers will place and track their own orders. Staff will maintain products and inventory and process orders and shipments. Administrators will manage accounts and review sales and audit information.

The system will enforce stock availability, permitted status changes, and role-based access. It will preserve transaction history and support recovery after database interruption. A web dashboard will provide access to the authorized functions and reports. A separate data warehouse, loaded from the operational database during the day, will feed a reporting database for Power BI.

## 3. Scope

### 3.1 In Scope

- User accounts and role-based access.
- Product and inventory management.
- Order placement, processing, cancellation, and tracking.
- Shipment records and tracking information.
- Audit history and operational and sales reports.
- Transaction integrity, recovery, and backup.
- A web dashboard with daily metrics, drill-down grids, and an audit trail screen.
- Screens, validation rules, and the order workflow driven by metadata tables.
- A data warehouse loaded intraday from the operational database, and a reporting database for Power BI.
- Generated sample data at a realistic volume.

### 3.2 Out of Scope

- Live payment processing.
- Automatic shipping carrier integration.
- Returns and refund processing.
- A live Power BI service. The Power BI import is simulated by running the report queries against the reporting database.

## 4. Stakeholders and User Roles

| Role | Responsibilities |
| --- | --- |
| Customer | Browse products, place orders, and view their own order and shipment information. |
| Staff | Maintain products and inventory, prepare and ship orders, cancel eligible orders, and correct shipment tracking. |
| Administrator | Maintain accounts and customer profiles, control user access, and review sales and audit information. |

### 4.1 Access Permissions

| Capability | Customer | Staff | Administrator |
| --- | --- | --- | --- |
| Browse active products and availability | Yes | Yes | Yes |
| Submit an order | Own account only | No | No |
| View order details and tracking | Own orders only | All orders for fulfillment | All orders for review |
| Maintain products and available stock | No | Yes | No |
| Mark ready, dispatch, cancel, correct tracking | No | Yes, under the lifecycle rules | No |
| Create accounts/profiles, update account details, activate/deactivate accounts | No | No | Yes |
| View low-stock list | No | Yes | Yes |
| View monthly sales summary and full audit history | No | No | Yes |
| View the daily metrics dashboard and drill into the order grids | No | Yes | Yes |
| Review rejected operations and the metadata tables | No | No | Yes |
| Run a warehouse sweep and view the warehouse reports | No | No | Yes |
| Run the database checks on the Control page | No | No | Yes |
| Delete orders or alter/delete existing audit entries | No | No | No |

## 5. Functional Requirements

| ID | Functional Requirement | Role |
| --- | --- | --- |
| FR-01 | The system will require authentication for protected operations and will enforce current account status and role. Access to protected operations shall not be granted to invalid credentials, inactive accounts, or signed out sessions. | All roles |
| FR-02 | The system will allow an administrator to create accounts with one permitted role, maintain names and contact details, and activate or deactivate accounts. Creating a customer account will also create its profile. All changes will be audited. | Administrator |
| FR-03 | The system will allow staff to create, update, or deactivate products with a unique code, name, current price, and low-stock threshold. Customers will be able to view active products and their prices and availability. Inactive products will remain in historical orders. | Staff, Customer |
| FR-04 | The system will allow staff to adjust a product's stock under BR-06 and BR-16. The system will record the reason for the adjustment, the adjustment reference, and the quantities before and after the adjustment. Staff will be able to retrieve their own adjustment results by reference. | Staff |
| FR-05 | The system will accept valid customer orders with delivery details, a submission reference, and one or more distinct product lines. It will store the accepted quantities and prices, the address, and the initial pending status. It will also reduce the available stock, calculate the merchandise value from accepted order lines under BR-05, and return the order reference. | Customer |
| FR-06 | The system will allow customers to view their order list, line details, merchandise value, status timeline, and shipment tracking, if available. | Customer |
| FR-07 | The system will allow staff to list and filter orders by status. They will also be able to retrieve an order by reference and access its customer and delivery details, lines, current status, and shipment information. | Staff |
| FR-08 | The system will allow staff to move an order from "Pending" to "Ready to Ship," recording the user and time. Other preparation transitions will be rejected. | Staff |
| FR-09 | The system will allow staff to cancel pending or ready-to-ship orders without shipping them and with a recorded reason. This will restore every ordered quantity exactly once. | Staff |
| FR-10 | The system will allow staff to dispatch a ready-to-ship order by recording a carrier and tracking number, creating a shipment, recording the dispatch time, and setting the order's status to "Shipped." | Staff |
| FR-11 | The system will allow staff to correct the carrier/tracking details of a shipped order with an explanation and previous/new audit values. The order, items, address, and dispatch time will not change. | Staff |
| FR-12 | The system must commit each business operation and its required audit records together or roll back all of that operation’s changes. | System |
| FR-13 | The system will prevent duplicate orders and stock updates on retries. It will also reject changes that would result in overselling inventory, losing a stock update, creating a second shipment, or both shipping and canceling an order. | System |
| FR-14 | The system will audit the events and content defined in Section 9, as well as preserve an order's status history. Each audited table has its own history table that keeps every version of every row with its validity period. | System |
| FR-15 | The system shall let an Administrator retrieve the audit history of a selected order or other affected record using RQ-04, including the whole record as it was at a chosen time. | Administrator |
| FR-16 | The system will provide the monthly summary of shipped merchandise defined in RQ-03. | Administrator |
| FR-17 | The system will provide the low-stock list defined in RQ-02. | Staff, Administrator |
| FR-18 | The system will provide an online interface for authorized operations and reports. This interface will include confirmation messages for successful operations and clear validation or service unavailability messages. | All roles |
| FR-19 | Following an unexpected database shutdown or power outage, the system will preserve committed business transactions and audit records, and eliminate the effects of incomplete transactions under Section 9.3. | System |
| FR-20 | The system shall accurately report database unavailability and unconfirmed transaction results. After reconnection, authorized users shall be able to view saved results and retry without creating duplicate orders, stock, or shipments. | All roles |
| FR-21 | An authorized maintainer shall be able to create a consistent backup of the schema, business data, and audit history, store a protected copy separately, and verify restoration into an empty database under Section 9.3. | Authorized maintainer |
| FR-22 | The system will show the daily operational metrics for a chosen UTC day (RQ-05): orders placed with their value and average value, orders shipped with their revenue and profit, and orders cancelled, with the counts, the placed value, and the average value compared with the same day a week earlier; and open orders by status and low-stock products as they are now. | Staff, Administrator |
| FR-23 | Each dashboard tile and bar will open a grid of the records behind it; the 30-day trend chart chooses the day shown. Grids load one page at a time as the user scrolls, never the whole table, and show the total from a separate request. Customers only receive their own rows. | All roles |
| FR-24 | Forms, their fields and validation rules, and the coded lists that fill them will come from metadata tables (`FormField`, `IndicatorValue`). The browser and the backend apply the `FormField` rules, the procedures enforce the same rules in the database (the workflow procedure reads them from `FormField`), and a new coded value is a single INSERT. | System |
| FR-25 | The order actions offered to each role at each status, and the form each action needs, will come from the workflow metadata (`WorkflowTransition`). Any other status change is rejected. | System |
| FR-26 | A separate columnar warehouse will be loaded from the operational history tables in intraday sweeps. Each sweep reads only the changes since the last successful sweep, in one consistent snapshot, merges them so a repeated sweep changes nothing, and reconciles shipped orders and revenue with the operational database. | System, Administrator |
| FR-27 | Each sweep will publish a reporting database (a star schema with quarterly and monthly aggregates) that Power BI would import, stamped with the time its data is as of. The Power BI pull is simulated with the report queries in RQ-06. | Administrator |
| FR-28 | The project will include a reproducible generator for 18 months of sample activity (120,000 orders) and an intraday activity simulator, so paging, filtering, drill-down, aggregation, and performance can be shown at a realistic volume. | Authorized maintainer |
| FR-29 | An administrator Control page will run three checks against the live database and show what the database answers: the plan of each important query as the application runs it, a direct table change tried with the application's MySQL account, and an order action requested for a role that is not allowed to take it. | Administrator |

## 6. Transaction Flows and Use Cases

Each modifying action constitutes a separate transaction. If an action fails before it is committed, it is rolled back. An uncertain result follows FR-20 and BR-21.

### UC-01 Place an Order

Actor/Trigger: Customer submits the order entry form.
Preconditions: Active customer account/profile, required delivery details, product quantities, and submission reference supplied.
Related requirements: FR-05, FR-12, FR-13, and FR-14.

1. Verify the customer's identity and current authorization. If the submission reference already has a committed result, return that result for matching request content or reject changed content as a reference conflict under BR-16; do not continue with steps 2–5. Resolve an uncertain earlier attempt under BR-21 before applying new changes.
2. Validate all lines, delivery fields, active products, and current stock. Obtain current product prices.
3. Create one pending order and its lines using the submitted address snapshot and current accepted prices.
4. Deduct the ordered quantity of each product and record the linked order, stock, and status audit events.
5. Commit the order and return the order reference, status, and calculated value.

Exceptions: An invalid line, insufficient stock, unauthorized action, or known write failure will reject the entire order, without partial records, stock deductions, or successful audit events. Concurrent purchases cannot exceed the available stock.

Postcondition: A new accepted request creates one pending order, retains the accepted price and address, and deducts stock once. A replay returns the existing acceptance result without changing the order or stock; current order status remains available through RQ-01.

### UC-02 Prepare and Ship an Order

Actor/Trigger: Staff selects a pending order.
Preconditions: Authorized staff account and an existing order.
Related requirements: FR-07, FR-08, FR-10, FR-11, FR-12, FR-13, and FR-14.

Step 1 is the preparation transaction. Steps 2–4 are a separate dispatch transaction. Each commits independently.

1. The staff reviews the order lines and delivery information, and then marks the order as ready to ship. The transition and audit events are committed together.
2. When the order is dispatched, staff provide the carrier and tracking details.
3. The system rechecks that the order is ready to ship and has no shipments.
4. The system creates the shipment, records the dispatch time, changes the order to "Shipped," logs audit events, and commits. No further stock deduction occurs.
5. The customer can retrieve the shipment information. Any later tracking typos can be corrected under FR-11 as a separate audited operation.

Exceptions: Rejection without changes occurs if there is missing tracking data, an invalid state, or an existing shipment. If dispatch fails after preparation has committed, the order remains Ready to Ship and its readiness history is retained; the failed dispatch leaves no shipment, Shipped status change, or successful dispatch audit events. If a cancellation is committed first, the dispatch is rejected and the order remains canceled. An uncertain dispatch result follows BR-21.

Postcondition: One shipment is linked to the shipped order, and its dispatch and status history are retained.

### UC-03 Cancel an Unshipped Order

Actor/Trigger: Staff requests a cancellation and provides a reason.
Preconditions: Pending or Ready to Ship order with no shipment.
Related requirements: FR-09, FR-12, FR-13, and FR-14.

1. Verify staff permission, a non-blank reason, the current status, and the absence of a shipment.
2. Restore the ordered quantity to available stock.
3. Change the order to "Cancelled" and record the reason, actor, time, status change, and stock effects.
4. Commit and confirm the cancellation.

Exceptions: An unauthorized user, missing reason, "Shipped/Cancelled" status, or a dispatch that was committed first will cause rejection. Repeated cancellations never restore stock twice.

Postcondition: OrderHeader is marked Cancelled. Its OrderLine records remain unchanged as historical details, the inventory is restored once, and the history remains readable.

### UC-04 Load the Warehouse and Read the Reports

Actor/Trigger: Administrator starts a sweep from the reports page, or the scheduled sweep runs.
Preconditions: The warehouse's read-only database account can read the history tables.
Related requirements: FR-26 and FR-27.

1. Open one consistent, read-only snapshot of the operational database and take the database time as the sweep's end time.
2. For each source table, read the history versions written since the last successful sweep (plus the two minutes before it, to catch late commits), write them to files, and load them into staging.
3. Merge the newest version of each order, line, and shipment into the warehouse, add new product and customer versions, reconcile shipped orders and revenue with the same snapshot, and move the watermarks forward, all in one transaction.
4. Rebuild the reporting database and record the time its data is as of.
5. The administrator reads quarterly revenue and profit by region and the other reports.

Exceptions: If any step before the commit fails, the warehouse changes roll back, the watermarks stay where they were, the sweep is logged as failed, and the reports keep the last good data. The next sweep picks up everything the failed one missed.

Postcondition: The reports show the data as of the sweep's end time. Running a sweep again with no new changes changes nothing.

## 7. Data Requirements

| Data Subject | Required Information and Relationship |
| --- | --- |
| UserAccount | Each account has a unique login, a display name that need not be unique, one assigned role, protected authentication information, and an active state. A customer-role account has exactly one customer profile; staff and administrator accounts have none. |
| Role | There are three fixed role codes and their meanings. One role can belong to multiple accounts, but each account has only one role. |
| Customer | Name and contact email. Each customer belongs to exactly one customer account. A customer can have zero or more orders. |
| Product | Each product has a unique code, name, category, current unit price, current unit cost, and active state. One product can appear on multiple order lines. |
| Inventory | Available quantity and low-stock threshold. There is exactly one record per product. |
| OrderHeader | Each order has a unique order reference, customer submission reference, submission time, current status, recipient/address snapshot, and, when applicable, cancellation reason and time. Each order belongs to one customer. |
| OrderLine | Parent order, line number, product, quantity, accepted unit price, and accepted unit cost. Each line belongs to one order and one product. |
| OrderStatus | Fixed Pending, Ready to Ship, Shipped, and Cancelled codes and meanings; each order has one current status. |
| Shipment | Parent order, carrier, tracking number, and dispatch time. Each shipment belongs to one order, and each order has either zero or one shipment. |
| History tables (replacing AuditLog) | Each audited table has a history table with the same columns, generated by the build. Each version keeps the row's values, the period it was valid, the change type, the person, the database account that made the change, the change source, the context reference, and the reason. Secrets such as the password hash are not copied. |
| StockAdjustment | Each manual adjustment keeps the product, the staff account, the change, the quantities before and after, the reason, the time, and the adjustment reference, unique within the initiating staff account under BR-16. |
| AppSession and RejectedOperation | A sign-in session issued by the database (a hash of its token, the account, expiry, and closing). The protected failure log: each rejected or failed operation with its time, operation, account if known, error, and context reference. |
| Metadata tables | `IndicatorValue` (coded lists), `WorkflowTransition` (actions per status and role), `FormField` (form fields and their rules), `RoleEntitlement` (procedures, screens, and reports per role), `ErrorCatalog` (error class, status, message, and caller action), and `AuditedTable` (which tables have history). |
| Warehouse and reporting data | Described in `docs/WarehouseERD.md`: staging copies of every extracted version, current orders, lines, and shipments, product and customer history, sweep control tables, and the reporting star schema with its aggregates. |

An accepted order has at least one line. The OrderLine entity resolves the many-to-many relationship between orders and products. It is a weak entity identified by its parent order and a line number that is meaningful only within that order. The Account/Customer and Product/Inventory entities provide one-to-one relationships, while the Customer/Order entity provides a one-to-many relationship.

The history tables will retain the order status timeline and every stock change, as well as support authorized history queries.

Required delivery data: recipient, street address, city/locality, postal code, and country. The region/state is required and must be a listed code when the country has a region list (the United States does); otherwise it is optional.

## 8. Business Rules and Validation

| ID | Rule |
| --- | --- |
| BR-01 | The required records and parent relationships must exist. After trimming and case-insensitive comparison, login identifiers and product codes are unique. Identifiers and account/customer ownership links cannot be reassigned. Required text must not be blank. |
| BR-02 | Protected actions require an active account with one permitted role assigned at the time the account is created. This role cannot be changed. Customer accounts require a linked profile. |
| BR-03 | Each order contains one or more distinct products, each with a positive whole-number quantity. Each order has unique line numbers, and a product cannot appear twice in the same order. |
| BR-04 | A new order requires active products and sufficient stock. The system uses the current prices of the products at the time of acceptance to calculate totals, and client-supplied values cannot override them. |
| BR-05 | Prices are positive amounts in USD with a maximum of two decimal places. Line value is the quantity multiplied by the accepted unit price, and order value is the sum of the line values. Accepted prices are not affected by later product-price changes. The product's current unit cost is copied onto each line at acceptance, and profit is the quantity multiplied by the accepted price minus the accepted cost. |
| BR-06 | Stock and low-stock thresholds are nonnegative whole numbers. New products start with a stock value of zero. Manual adjustments require a change of a non-zero whole number and a reason. They must not produce negative stock and must retain the before and after values. |
| BR-07 | Order acceptance deducts stock once, and an eligible cancellation restores it. Marking an order Ready to Ship, dispatching it, and correcting carrier/tracking details do not change stock. Available stock represents the quantity available for new orders after accepted, non-cancelled orders have been accounted for. It is not a separate physical on-hand count or reserved inventory balance. |
| BR-08 | Acceptance is all-or-nothing across all product lines, stock changes, and required audit events. If one product is unavailable, the entire order is rejected. |
| BR-09 | Only the following lifecycle transitions are permitted, as listed in the workflow metadata: "Shipped" and "Cancelled" have no outgoing status transitions. Unknown values, skipped stages, and backward moves are rejected. |
| BR-10 | A shipment requires a "Ready to Ship" order, non-blank carrier/tracking details, and no existing shipment. Each order can have only one shipment. |
| BR-11 | Only pending or ready-to-ship orders with no shipment and a reason can be canceled by staff. Keep the order and its lines, but never reopen or restore its stock again. |
| BR-12 | The accepted customer, submission time, address, products, quantities, and prices are fixed. To correct an unshipped order, issue an eligible cancellation and create a new customer submission. |
| BR-13 | Staff can only correct the carrier and tracking information for a shipped order with a reason and the new values. The dispatch time and all other finalized order facts are immutable. |
| BR-14 | Business users cannot delete orders, shipments, referenced accounts or products, or audit events. Deactivation prevents future access and purchases without canceling accepted orders or erasing history. |
| BR-15 | Each modification operation is an atomic process that includes the necessary successful audit writes. This includes account/profile creation, product/inventory creation, adjustments, status changes, dispatch, and cancellation. A required audit failure causes a rollback. |
| BR-16 | Order references uniquely identify orders. Submission references are unique to each customer, and adjustment references are unique to each staff account that initiates them. After checking current authorization, reuse of a committed reference with the same request content shall return the original recorded result without new business changes or successful mutation audit events. Reuse with changed content shall be rejected as a reference conflict while preserving authorized access to the original result. Matching order content means the same products, quantities, and delivery details; matching adjustment content means the same product, quantity change, and reason. Later server-side price, stock, or status changes do not change the original request content or result. A fully rolled-back request may be retried. |
| BR-17 | Concurrent actions must not result in overselling, losing stock changes, duplicating shipments, or dispatching and canceling an order. Any conflicting requests are rejected or safely reevaluated against the current state. |
| BR-18 | The system records event times in UTC. Dispatch cannot precede acceptance or readiness. Date filters include the entire selected start and end date range, and the start date must not follow the end date. |
| BR-19 | A product is considered to be in low stock when its available quantity is at or below its configured threshold. |
| BR-20 | Sales are calculated from accepted line prices and represent the value of shipped merchandise, grouped by dispatch month. Only include shipped orders and count each order once. The totals represent merchandise value only. |
| BR-21 | Only show success after the commit is confirmed. After connection loss, distinguish a committed result, a confirmed failed/rolled-back attempt, and an unresolved attempt. A single not-found lookup does not prove failure. Resolve the earlier attempt using its original reference, status, and history. Any retry shall use the original reference; the backend shall resolve or safely serialize against an earlier in-flight attempt before applying new changes. An unresolved attempt must not start a duplicate operation. |

| Current state | Action and next state | Role and condition |
| --- | --- | --- |
| No order | Submit -> Pending | Customer; valid complete order |
| Pending | Mark ready -> Ready to Ship | Staff; order preparation complete |
| Ready to Ship | Dispatch -> Shipped | Staff; one valid shipment created atomically |
| Pending or Ready to Ship | Cancel -> Cancelled | Staff; no shipment and reason provided |
| Shipped or Cancelled | No status change | Authorized viewing remains available; FR-11 permits audited tracking correction on Shipped |

## 9. Security, Entitlements, Auditing, and Recovery

### 9.1 Security Requirements

| ID | Requirement |
| --- | --- |
| SEC-01 | Verify identity, account status, role, and ownership for every protected request. Deactivation or signing out blocks subsequent requests, including those from an already open page. |
| SEC-02 | Access to customer orders and shipments is limited to owned records. When changing request identifiers, do not expose another customer's information. Customer timelines contain statuses and times, not staff identities or internal audit details. |
| SEC-03 | Enforce Section 4 permissions in the database, the controlled backend, or a documented combination of the two. Authorization must be enforced for every protected operation. Block unlisted protected actions and attempts by clients to impersonate other users. |
| SEC-04 | Only store application passwords as salted password hashes using an established password-handling library. Never store plaintext or reversibly encrypted passwords. Keep secrets out of source code, reports, and logs. Protect authentication sessions, and use encrypted connections for non-local access. |
| SEC-05 | Runtime business roles, including the administrator role, cannot alter or delete existing audit records or bypass finalized-record rules. Keep unrestricted build credentials separate from runtime access. |
| SEC-06 | Safely record failed sign-ins, denied protected operations, and failed critical transactions. Return useful error messages without revealing SQL internals, secrets, or another user's data. |
| SEC-07 | User-supplied input shall be treated as data. It shall not change the structure of database commands, bypass sign-in, or expand access. Validate inputs against business rules, and apply the same checks to direct requests as to forms. |

### 9.2 Audit Requirements

Audit account/profile creation and updates, activation/deactivation, product creation, price/status/threshold changes, manual stock adjustments, order acceptance and deductions, readiness, cancellations and restorations, dispatch, and tracking corrections.

Each successful event retains the identified actor, the database account that acted for them, UTC timestamp, event type, affected record, shared transaction/context reference, and meaningful prior and new values. The events are kept as row versions in one history table per audited table. Reasons are required for adjustments, cancellations, and tracking corrections. Linked events allow reconstruction of an order's lifecycle and stock effects.

Successful audit events are committed with their business transactions. A required audit write failure causes a rollback. Known failures shall be recorded separately in a protected log after rollback when logging storage is available. Uncertain outcomes shall be labeled as unconfirmed. Unidentified actors in security failures shall be labeled as unknown.

### 9.3 Recovery Requirements

| Situation | Required outcome |
| --- | --- |
| Known failure before commit | Undo the entire operation, including stock effects and successful audit events, while retaining previously committed work. |
| Unexpected database stop or power loss | After a restart, retain the committed changes and remove the effects of incomplete transactions. |
| Commit response lost | Report an unconfirmed result. Check the saved reference or history before retrying to avoid duplicate effects. |
| Database unavailable | Report the temporary unavailability of database-dependent operations. Preserve authorization, and do not confirm unsaved changes or present unavailable data as empty results. |
| Primary storage lost or corrupt | Restore the last verified backup and use its timestamp as the recovery point. Any changes made after that point may be lost. |

Crash recovery requires persistent data and log storage that remains intact and honors durable writes.

Manual backups shall include the schema, business data, and audit history with a timestamp, as well as a restricted copy on a separate device or service. Verify the contents, relationships, audit history, and access controls when restoring to a separate empty database.

## 10. Reports and Queries

Reports shall enforce role and ownership restrictions, display USD amounts to two decimal places, accommodate empty results, and reject date ranges for which the start date follows the end date.

| ID | Report and Audience | Required Output |
| --- | --- | --- |
| RQ-01 | Order List and Tracking; Customer: owned orders. Staff/Administrator: all orders. | The list includes the order reference, submission time, status, and merchandise value. Staff and administrators can also see the customer reference and name. There is an optional status filter. Sort by submission time in descending order, then by order reference in descending order. Look up by order reference to see lines in line number order, current product names, accepted prices, quantities, address, status timeline, and carrier, tracking, and dispatch time, if present. Customers can also use their original submission reference to check an uncertain result. The customer timeline omits the internal actor and reason fields. |
| RQ-02 | Low-Stock Report; Staff/Administrator. | Include active product code/name, available quantity, and threshold. Include stock at or below the threshold. Sort by quantity in ascending order, then by code in ascending order. |
| RQ-03 | Monthly Sales Summary; Administrator. | For the selected UTC dispatch date range, group by year/month. Show the distinct order count and the total value of shipped merchandise. Sort by month in ascending order. Exclude unshipped and canceled orders, counting each order and its value only once. If there are no matches, there will be no monthly rows, and the overall count and value will be zero. |
| RQ-04 | Audit History Report; Administrator. | The affected record, the optional actor, and the optional UTC date range can all be used as filters. For an order, include related stock and shipment events. Show the event type, actor, time, context, and reason, if applicable, as well as the previous and new values. Sort by time, then by audit identifier in ascending order. The record can also be shown as it was at a chosen time. |
| RQ-05 | Daily Dashboard; Staff/Administrator. | For a chosen UTC day: orders placed, shipped, and cancelled against the same day a week earlier; open orders by status; low-stock count; a 30-day trend; and the day's orders by status, category, and state. Each tile and bar links to the matching grid; the trend chart chooses the day. |
| RQ-06 | Warehouse Reports (the Power BI pull); Administrator. | From the reporting database: quarterly revenue, cost, profit, and margin by region; quarterly revenue and profit by category; monthly revenue and profit; and the 10 most profitable products of the latest complete quarter, each with the time its data is as of. |

## 11. Assumptions and Constraints

### 11.1 Operating Assumptions

- One retailer has one inventory location. Prices and reports are in USD, and timestamps are in UTC.
- Administrators set up accounts and customers place their own orders.
- Shipment information is entered manually. The status is 'shipped' rather than 'confirmed delivery'.
- The application separates backend responsibilities and uses one MySQL database for operations.
- The warehouse is refreshed by intraday sweeps (on demand or on a schedule), and its reports state the time their data is as of.

### 11.2 Project Constraints

| ID | Constraint |
| --- | --- |
| C-01 | Use MySQL with fictional data, and a columnar database (DuckDB) for the warehouse and reporting databases. In the README and TDD, document the server/client versions, prerequisites and configuration. |
| C-02 | Provide the FRD, TDD, ERD and schema scripts, as well as the repository build/initialisation script. Maintain the FRD and TDD in repository Markdown. For each diagram, include the .drawio source, .svg export and explanatory Markdown under the 'docs' folder. The data model shall depict the data requirements in Section 7 using meaningful entities, 3NF, one-to-one, one-to-many and many-to-many relationships, a weak entity, keys, cardinality and optionality. |
| C-03 | Build from a verified Git tag and record its commit SHA. Use the 'build/', 'database/', and 'docs/' directories, as well as an ordered manifest for schema, programmability, security, seed data, and validation. Provide a Bash or PowerShell build script. Check the tools, configuration, connectivity and manifest contents before making any changes to the database. Require explicit authorisation before replacing an existing database. Stop on script or validation failure. Record the tag, commit and timestamps, as well as the script results and errors, in file logs and, where permitted, in a build-log table. Keep credentials out of source code and logs. |
| C-04 | Show the transactions that were successful and those that were not, as well as the key/relationship/uniqueness/null/domain constraints, role and ownership controls, audit history, the trigger that makes an update and transaction rollback. Include joins, updates, subqueries, aggregates and exception handling. Provide realistic sample data, justified indexes and denormalised reporting views, as well as EXPLAIN evidence. Address batch, read, update, delete, high transaction volume and large extract workloads in the TDD. |
| C-05 | Provide a web interface that is connected to the backend and database. Document the system architecture, APIs, data flow, interface wireframes, security controls, encrypted connections and considerations for growth. |

## 12. Acceptance Criteria and Traceability

### 12.1 Acceptance Criteria

| ID | Related Requirements | Data and Controls | Expected Outcome |
| --- | --- | --- | --- |
| AC-01 | FR-01, FR-02; BR-01, BR-02; SEC-01, SEC-03 | UserAccount, Role, Customer; authentication and permissions | The creation of valid accounts/profiles and account updates are audited. Duplicate logins, invalid roles and incomplete required data are rejected. Invalid credentials, inactive accounts and signed-out sessions cannot perform protected actions, nor can unauthorised roles. Deactivation blocks the next protected request. |
| AC-02 | FR-03, FR-04; BR-01, BR-05, BR-06, BR-14, BR-16 | Product, Inventory, StockAdjustment; validation and adjustment references | Products start with a stock level of zero; only active products appear in the customer catalogue. Valid stock adjustments retain the quantities and reasons for the adjustment before and after. Invalid prices, quantities, duplicate product codes and adjustments that would make stock negative are rejected. Reusing a committed adjustment reference with matching content returns the original result without further stock changes or successful mutation audit events; changed content is rejected as a reference conflict. Deactivation retains historical records, and staff can retrieve their own adjustment results. |
| AC-03 | FR-05; UC-01; BR-03 through BR-08, BR-12 | OrderHeader, OrderLine, Product, Inventory; accepted prices and atomic writes | Ordering two items worth \$20 and one item worth \$15 creates one pending order worth \$55 and reduces stock by the accepted quantities. Orders containing empty lines, repeated products, missing delivery data, invalid quantities, inactive products or insufficient stock will fail without partial changes. Accepted prices are taken from the catalogue and later price/profile changes do not affect the order. |
| AC-04 | FR-06, FR-07; RQ-01; SEC-02, SEC-03 | Customer, OrderHeader, OrderLine, Shipment; ownership and scoped queries | Customers can retrieve their own order details, timeline and tracking information. Altered identifiers do not expose the records or internal audit details of other customers. Staff can retrieve orders by reference and status. The returned fields and ordering match RQ-01. After a product is renamed, existing orders display its current name; accepted prices and quantities remain unchanged. |
| AC-05 | FR-08, FR-10, FR-11; UC-02; BR-09, BR-10, BR-12, BR-13 | OrderStatus, OrderHeader, Shipment, history tables; permitted transitions | 'Pending' can become 'Ready to Ship', and then 'Shipped', provided that there is one complete shipment and the stock remains unchanged. Invalid transitions, missing tracking data and duplicate shipments will fail. If dispatch fails after readiness has committed, readiness and its history remain, with no shipment, Shipped status change or successful audit events from the failed dispatch; a separately committed cancellation remains canceled. Tracking corrections retain the original reason and values; accepted order facts and dispatch time remain unchanged. |
| AC-06 | FR-09; UC-03; BR-07, BR-11 | OrderHeader, OrderLine, Inventory, history tables; cancellation transaction | Cancelling a pending or ready-to-ship order and providing a reason restores the stock for each line, marks only OrderHeader as Cancelled, and retains unchanged OrderLine records and history. Repeated cancellations, cancellations without a reason, unauthorised users and cancellations after shipment do not result in any changes. |
| AC-07 | FR-12, FR-14; BR-08, BR-15; SEC-06 | Business records and history tables; transaction boundaries | Controlled failure during a multi-record operation, required audit-write failure and session termination before committing each leave behind no partial business changes or successful audit events. Failure logs distinguish between failure and success and contain no secrets. |
| AC-08 | FR-13; BR-16, BR-17 | Inventory, OrderHeader, Shipment; duplicate and concurrency controls | Reusing a committed submission/adjustment reference with matching content returns the original result without repeated business effects or successful mutation audit events. Changed content produces a reference conflict while the original result remains accessible to its authorized owner. Different customers or staff accounts may independently use the same reference without gaining access to each other's results. Two orders competing for the last unit result in one order being successful and the stock being reduced to zero. Concurrent stock updates do not lose any committed changes. Competing dispatch or cancellation requests produce one valid outcome. |
| AC-09 | FR-14, FR-15; BR-14, BR-15, BR-18; SEC-05, SEC-06; RQ-04 | History tables and affected records; protected history | Events relating to accounts, products, stock and orders retain the required information about the actor, time, context, reasons and prior/new values. An administrator can reconstruct an order's lifecycle and the effect on stock. Attempts to alter or delete audit history or protected finalised records at runtime fail. RQ-04 filters return matching events. |
| AC-10 | FR-16, FR-17; BR-18 through BR-20; RQ-01 through RQ-04 | Product, Inventory, OrderHeader, OrderLine, Shipment; report calculations | With a threshold of 3, stock quantities of 2 and 3 appear as 'low stock'; quantity 4 does not. Shipped orders worth \$55 and \$40 in the selected month count as 2 and have a value of \$95. Unshipped and cancelled orders are excluded. Report fields, date boundaries, ordering and empty results match those in Section 10; invalid date ranges are rejected. |
| AC-11 | FR-18; SEC-01 through SEC-07; C-05 | Web interface, backend, credentials, and sessions | Each role can complete its authorised workflows and reports, with clear confirmation or error messages. The same permissions and validation apply to forms and direct requests. SQL-like input cannot alter the behaviour or access of commands. Credentials, sessions and non-local connections comply with SEC-04. |
| AC-12 | FR-19, FR-20; BR-15 through BR-17, BR-21; Section 9.3 | Persistent business/audit data; recovery and result lookup | After a controlled, abrupt stop and restart of the database, committed records and audits remain, and uncommitted effects are absent. During an outage, the interface reports unavailability. A lost commit response can be resolved by referring to the original record; a single not-found result does not prove failure. The system distinguishes committed, confirmed failed/rolled-back and unresolved attempts, and checking or retrying with the original reference will not result in duplicate stock, orders or shipments. |
| AC-13 | FR-21; Section 9.3 | Protected backup and restored database | A consistent backup includes a timestamp and a restricted copy stored separately. The restoration process recreates the backed-up records, relationships, audit history and access controls in an empty database. The recovery point matches the backup. |
| AC-14 | C-01 through C-03 | Repository, manifest, build script, schema, and logs | The README instructions explain how to reproduce the database from a selected Git tag, including the recorded commit, required objects, seed data and passing validation. Missing prerequisites/files, repository/tag retrieval failure, tag mismatch, connection failure, empty/invalid/misordered manifests and script/validation failures will stop the build, providing useful logs. Existing databases are protected from unauthorised replacement and logs contain no sensitive information. |
| AC-15 | C-02, C-04, C-05 | ERD, TDD, schema objects, queries, and interface | The deliverables demonstrate the 3NF, the required relationship types and weak entity, the enforced constraints, the update trigger and the required SQL operations. Reproducible query data, index rationale and EXPLAIN evidence support performance analysis. The architecture, API/data flow, wireframes and security documentation match the implemented system. |
| AC-16 | FR-22, FR-23; RQ-05 | Dashboard and grids | The dashboard figures for a day match SQL totals for that day, and each opens the grid of exactly the records behind it. Consecutive grid pages join with no gap or duplicate, a deep page costs the same as the first, counts match SQL, and a customer's grid returns only that customer's rows. |
| AC-17 | FR-24, FR-25; BR-09 | Metadata tables | A code added to `IndicatorValue` is offered and accepted at once, and refused once deactivated. A field outside the form is refused with a message on that field. Activating a `WorkflowTransition` row gives a role a new action without a code change, and a status change not listed there is rejected. |
| AC-18 | FR-14, FR-15; RQ-04 | History tables | Every change appears in history with the person, the database account, and the context reference returned to the caller. The record as of a chosen time matches what it was then. History rows cannot be edited or deleted. |
| AC-19 | FR-26, FR-27; RQ-06 | Warehouse and reporting databases | The first sweep loads all history and reconciles. A sweep with no new changes changes nothing, and later changes appear in the next sweep. A failed sweep moves no watermark and the next sweep catches up. Report totals equal the operational shipped revenue and profit, and the reporting database records its data-as-of time. |
| AC-20 | FR-28; C-04 | Generator and performance study | The generator produces 120,000 orders over 18 months with every invariant check at zero. The performance study records row counts, plans, timings, index comparisons, and concurrent writes on that data. |
| AC-21 | FR-29; SEC-03, SEC-05 | Control page | Every listed query returns its plan through the application account. Both direct writes are refused by MySQL and change nothing. The workflow action is refused by the procedure, recorded in `RejectedOperation`, and leaves the order unchanged. Other roles cannot open the page. |

### 12.2 Traceability and Change Impact

The TDD shall map the significant requirements and acceptance criteria to schema objects, enforcement methods, test scripts and demonstration evidence. The test plan shall split grouped acceptance criteria into individual positive, negative, boundary and exception cases, including setup, executed actions or SQL, expected and actual results, and pass/fail evidence.

If a requirement changes, all linked rules, workflows, data, permissions, reports, implementation and tests must be reviewed and updated. Any affected tests must be repeated, and schema or build changes require fresh-build validation. All changes and verification results must be recorded in version control.

## 13. Revision History

| Version | Date | Changes |
| --- | --- | --- |
| 1.7 | October 19, 2026 | Midterm submission. |
| 1.8 | November 26, 2026 | Final project additions: dashboard and drill-down grids (FR-22, FR-23, RQ-05), metadata-driven forms and workflow (FR-24, FR-25), per-table history tables in place of AuditLog (FR-14, FR-15, Section 7), warehouse and reporting database (FR-26, FR-27, UC-04, RQ-06), sample data at volume (FR-28), product cost for profit reporting (BR-05). |
| 1.9 | November 27, 2026 | Control page with database checks (FR-29, AC-21, Section 4.1). |
| 1.10 | December 4, 2026 | FR-22, FR-23, FR-24, and RQ-05 now describe the dashboard and the form rules as built. |

The professor's midterm questions, our answers at the time, and what we changed for the final are in [MidtermFeedback.md](MidtermFeedback.md).
