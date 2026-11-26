DELIMITER $$
CREATE PROCEDURE sp_validate_reports()
BEGIN
IF (SELECT COUNT(*) FROM v_shipped_order_value)<>2 OR (SELECT SUM(OrderValue) FROM v_shipped_order_value)<>95.00 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:sales'; END IF;
IF (SELECT SUM(OrderValue-OrderCost) FROM v_shipped_order_value)<>43.50 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:profit'; END IF;
IF (SELECT COUNT(*) FROM v_low_stock)<>1 OR NOT EXISTS(SELECT 1 FROM v_low_stock WHERE ProductCode='PLOW' AND AvailableQuantity=3) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:low_stock'; END IF;
-- The status timeline of order 1 reads Pending, Ready to Ship, Shipped.
IF (SELECT GROUP_CONCAT(StatusCode ORDER BY HistoryID) FROM v_order_status_timeline WHERE OrderID=1)<>'PENDING,READY_TO_SHIP,SHIPPED' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:status_timeline'; END IF;
-- The audit grid shows who moved order 1 (the staff account) and through which system (the build).
IF (SELECT COUNT(*) FROM v_audit_grid WHERE RootEntity='Order' AND RootID=1 AND TableName='OrderHeader' AND Attribute='StatusCode' AND ChangedByAccountID=2 AND ChangeSource='BUILD')<>2 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:audit_grid_status'; END IF;
IF NOT EXISTS(SELECT 1 FROM v_audit_grid WHERE RootEntity='Order' AND RootID=1 AND TableName='Shipment' AND Attribute='TrackingNumber' AND NewValue='DEMO-001') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:audit_grid_shipment'; END IF;
-- The lecture's LAG form of the grid returns the same events as the stored-pointer form.
IF (SELECT COUNT(*) FROM v_audit_grid)<>(SELECT COUNT(*) FROM v_audit_grid_lag) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:audit_grid_forms_differ'; END IF;
END$$
DELIMITER ;
CALL sp_validate_reports();
DROP PROCEDURE sp_validate_reports;
SELECT OrderID,StatusCode,OrderValue FROM v_order_summary ORDER BY OrderID;
SELECT * FROM v_low_stock;
SELECT DATE_FORMAT(DispatchedAt,'%Y-%m') AS Month,COUNT(*) AS Orders,SUM(OrderValue) AS Sales,SUM(OrderValue-OrderCost) AS Profit FROM v_shipped_order_value GROUP BY DATE_FORMAT(DispatchedAt,'%Y-%m');
SELECT EventTime,TableName,RecordKey,Attribute,OldValue,NewValue,ChangedByAccountID,ChangeSource FROM v_audit_grid WHERE RootEntity='Order' AND RootID=1 AND Attribute IN ('StatusCode','Carrier','TrackingNumber') ORDER BY EventTime,HistoryID;
EXPLAIN SELECT * FROM OrderHeader WHERE CustomerID=4 ORDER BY SubmittedAt DESC,OrderID DESC;
SELECT 'Smoke tests passed' AS Result;
