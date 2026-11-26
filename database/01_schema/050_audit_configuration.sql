-- Tables that get a generated history table, and how their rows roll up in the audit grid.
-- The history generator (01_schema/060_history_tables.py) runs right after this script.
-- StockAdjustment, RejectedOperation, AppSession, BuildLog and SchemaVersion are append-only
-- records of events; their rows never change, so a history table would only duplicate them.
START TRANSACTION;
INSERT INTO AuditedTable (TableName, RootEntity, RootKeyColumn, DisplayOrder) VALUES
  ('OrderHeader', 'Order', 'OrderID', 10),
  ('OrderLine', 'Order', 'OrderID', 20),
  ('Shipment', 'Order', 'OrderID', 30),
  ('Product', 'Product', 'ProductID', 40),
  ('Inventory', 'Product', 'ProductID', 50),
  ('UserAccount', 'Account', 'AccountID', 60),
  ('Customer', 'Account', 'CustomerID', 70),
  ('IndicatorValue', 'Indicator', 'IndicatorName', 80),
  ('WorkflowTransition', 'Workflow', 'WorkflowName', 90),
  ('FormField', 'Form', 'FormCode', 100),
  ('RoleEntitlement', 'Role', 'RoleCode', 110);
INSERT INTO AuditExcludedColumn (TableName, ColumnName, Reason) VALUES
  ('UserAccount', 'PasswordHash', 'Credential hashes are secrets and are never copied into history.');
COMMIT;
