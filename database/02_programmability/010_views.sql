-- Every coded domain in one place. The generic /api/indicators/<name> endpoint, the form
-- validation function fn_lookup_ok, and report decoding all read this view.
CREATE SQL SECURITY INVOKER VIEW v_lookup AS
SELECT IndicatorName AS LookupName, IndicatorValue AS Code, Description, DisplayOrder, IsActive
FROM IndicatorValue
UNION ALL
SELECT 'ORDER_STATUS', StatusCode, StatusName, DisplayOrder, 1 FROM OrderStatus
UNION ALL
SELECT 'ROLE', RoleCode, RoleName, DisplayOrder, 1 FROM Role
UNION ALL
SELECT 'AUDITED_TABLE', TableName, TableName, DisplayOrder, IsActive FROM AuditedTable
UNION ALL
SELECT 'AUDIT_ENTITY', RootEntity, RootEntity, MIN(DisplayOrder), MAX(IsActive) FROM AuditedTable GROUP BY RootEntity;

CREATE SQL SECURITY INVOKER VIEW v_order_value AS
SELECT OrderID,
       SUM(Quantity * AcceptedUnitPrice) AS OrderValue,
       SUM(Quantity * AcceptedUnitCost) AS OrderCost,
       COUNT(*) AS LineCount,
       SUM(Quantity) AS UnitCount
FROM OrderLine GROUP BY OrderID;

CREATE SQL SECURITY INVOKER VIEW v_order_summary AS
SELECT h.OrderID, h.CustomerID, c.CustomerName, h.SubmissionReference,
       h.SubmittedAt, h.StatusCode, s.StatusName, h.Region, h.Country,
       v.OrderValue, v.LineCount, v.UnitCount,
       sh.Carrier, sh.TrackingNumber, sh.DispatchedAt
FROM OrderHeader h
JOIN Customer c ON c.CustomerID=h.CustomerID
JOIN OrderStatus s ON s.StatusCode=h.StatusCode
JOIN v_order_value v ON v.OrderID=h.OrderID
LEFT JOIN Shipment sh ON sh.OrderID=h.OrderID;

CREATE SQL SECURITY INVOKER VIEW v_low_stock AS
SELECT p.ProductID,p.ProductCode,p.ProductName,p.CategoryCode,i.AvailableQuantity,i.LowStockThreshold
FROM Product p JOIN Inventory i ON i.ProductID=p.ProductID
WHERE p.IsActive=1 AND i.AvailableQuantity<=i.LowStockThreshold;

CREATE SQL SECURITY INVOKER VIEW v_shipped_order_value AS
SELECT h.OrderID, sh.DispatchedAt, h.Region, h.Country, v.OrderValue, v.OrderCost
FROM OrderHeader h JOIN Shipment sh ON sh.OrderID=h.OrderID
JOIN v_order_value v ON v.OrderID=h.OrderID
WHERE h.StatusCode='SHIPPED';

-- The customer-facing status timeline: one row each time an order's status changed, read from
-- the order's history. It has no actor or reason columns, so customers never see staff details.
CREATE SQL SECURITY INVOKER VIEW v_order_status_timeline AS
SELECT cur.OrderID, cur.HistoryID, cur.ValidFrom AS ChangedAt, cur.StatusCode, s.StatusName
FROM OrderHeaderHistory cur
LEFT JOIN OrderHeaderHistory prev ON prev.HistoryID=cur.PrevHistoryID
JOIN OrderStatus s ON s.StatusCode=cur.StatusCode
WHERE cur.ChangeType<>'DELETE' AND NOT (cur.StatusCode <=> prev.StatusCode);

-- Everything each role can touch, with readable role names.
CREATE SQL SECURITY INVOKER VIEW v_role_entitlement AS
SELECT e.RoleCode, r.RoleName, e.AssetType, e.AssetName, e.Description
FROM RoleEntitlement e JOIN Role r ON r.RoleCode=e.RoleCode;
