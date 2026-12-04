# Entity Relationship Diagram

![Entity relationship diagram](ERD.svg)

## Purpose and notation

The ERD models the tables of the operational MySQL database: the business tables, sessions and the failure log, the metadata and build tables, and `ProductHistory` as the example of the generated history tables. The 11 history tables are OrderHeaderHistory, OrderLineHistory, ShipmentHistory, ProductHistory, InventoryHistory, UserAccountHistory, CustomerHistory, IndicatorValueHistory, WorkflowTransitionHistory, FormFieldHistory, and RoleEntitlementHistory; each follows the same pattern as `ProductHistory`. Tables show attributes, data types, underlined primary keys (PK), and foreign keys (FK). Named diamonds are used to identify relationships. The Crow's Foot symbols at the entity ends show the lowest and highest levels of participation. Double borders show a weak entity and its identifying relationship. The dashed oval is a derived attribute, and the bracket groups a composite attribute. A dashed line is a logical link without a foreign key. The warehouse and reporting databases are in [WarehouseERD.md](WarehouseERD.md).

## Relationships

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
| Role | RoleEntitlement | 0..* | 1 |
| Role | WorkflowTransition | 0..* | 1 |
| OrderStatus | WorkflowTransition (from and to status) | 0..* | 1 |
| AuditedTable | AuditExcludedColumn | 0..* | 1 |
| Each audited table | Its history table | 1..* | Logical link, no FK |

## Keys and participation rules

- `Role`, `OrderStatus`, `IndicatorValue`, and `ErrorCatalog` are lookup tables. Other coded values (categories, carriers, countries, states) are rows of `IndicatorValue`. The procedures and forms check these codes instead of foreign keys, so adding a new code takes a single INSERT.
- The `OrderLine` is the weak associative entity that resolves the many-to-many relationship between the OrderHeader and the Product. Its primary key is OrderID and LineNumber; LineNumber is the partial key. The UNIQUE index on `(OrderID, ProductID)` makes sure that each product appears on only one line per order.
- `RoleEntitlement`, `WorkflowTransition`, and `AuditExcludedColumn` are also weak entities: each key is the owner's key plus a partial key of its own. The owners' keys are RoleCode; FromStatus and RoleCode; and TableName.
- The `Customer,` `Shipment,` and `Inventory` use the same parent keys. A CUSTOMER account has one customer profile. Other roles have none. An order has a shipment only when its status is SHIPPED. Each product has one inventory row.
- Each order that is accepted has at least one line and its first history version. The system enforces required child rows and role/status conditions within the business transaction.
- Each table listed in `AuditedTable` has a generated history table with the same columns (except excluded ones, such as the password hash). It adds `HistoryID` as its key, `PrevHistoryID` pointing to the previous version, the period when the version was valid (`ValidFrom`, `ValidTo`), and who made the change, from which system and source, and why. History tables have no foreign keys, so old versions stay after a delete, and triggers stop anyone from changing or deleting them.
- Submission references are unique within each customer, and stock adjustment references are unique within the acting account. Each of these fields, `LoginName` and `ProductCode`, is unique.
- The order value is calculated by adding up the `Quantity` times the `AcceptedUnitPrice` for each line on an order (the views `v_order_value` and `v_order_summary`, which also give the cost from `AcceptedUnitCost`). The delivery address groups together the following information: street address, city, region, postal code, and country. Neither adds a stored column. Each order has a list of products, which are shown in order lines. Historical orders show the current product name while keeping the accepted prices and delivery details the same.
