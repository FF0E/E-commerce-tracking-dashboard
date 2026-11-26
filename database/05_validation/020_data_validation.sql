DELIMITER $$
CREATE PROCEDURE sp_validate_data()
BEGIN
IF (SELECT COUNT(*) FROM Role)<>3 OR (SELECT COUNT(*) FROM OrderStatus)<>4 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:lookups'; END IF;
IF (SELECT COUNT(DISTINCT IndicatorName) FROM IndicatorValue)<7 OR (SELECT COUNT(*) FROM IndicatorValue WHERE IndicatorName='REGION_US')<>51 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:indicators'; END IF;
IF (SELECT COUNT(*) FROM WorkflowTransition WHERE IsActive=1)<5 OR (SELECT COUNT(DISTINCT FormCode) FROM FormField)<8 OR (SELECT COUNT(DISTINCT RoleCode) FROM RoleEntitlement)<>3 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:metadata'; END IF;
IF (SELECT COUNT(*) FROM UserAccount)<>5 OR (SELECT COUNT(*) FROM Customer)<>2 OR (SELECT COUNT(*) FROM Product)<>3 OR (SELECT COUNT(*) FROM OrderHeader)<>2 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:seed_counts'; END IF;
IF EXISTS(SELECT 1 FROM UserAccount u LEFT JOIN Customer c ON c.CustomerID=u.AccountID WHERE (u.RoleCode='CUSTOMER' AND c.CustomerID IS NULL) OR (u.RoleCode<>'CUSTOMER' AND c.CustomerID IS NOT NULL)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:profile'; END IF;
IF EXISTS(SELECT 1 FROM Product p WHERE NOT EXISTS(SELECT 1 FROM Inventory i WHERE i.ProductID=p.ProductID)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:inventory'; END IF;
IF EXISTS(SELECT 1 FROM OrderHeader h WHERE NOT EXISTS(SELECT 1 FROM OrderLine l WHERE l.OrderID=h.OrderID)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:order_lines'; END IF;
IF EXISTS(SELECT 1 FROM OrderHeader h LEFT JOIN Shipment s ON s.OrderID=h.OrderID WHERE (h.StatusCode='SHIPPED' AND s.OrderID IS NULL) OR (h.StatusCode<>'SHIPPED' AND s.OrderID IS NOT NULL)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:shipment_status'; END IF;
-- Every order's history starts with its acceptance.
IF EXISTS(SELECT 1 FROM OrderHeader h WHERE NOT EXISTS(SELECT 1 FROM OrderHeaderHistory a WHERE a.OrderID=h.OrderID AND a.ChangeType='INSERT' AND a.StatusCode='PENDING')) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:order_history'; END IF;
-- Data quality: coded columns hold known codes (the anti-join check from the INDICATOR_VALUE lecture).
IF EXISTS(SELECT 1 FROM Product p LEFT JOIN IndicatorValue v ON v.IndicatorName='PRODUCT_CATEGORY' AND v.IndicatorValue=p.CategoryCode WHERE v.IndicatorValue IS NULL)
 OR EXISTS(SELECT 1 FROM Shipment s LEFT JOIN IndicatorValue v ON v.IndicatorName='CARRIER' AND v.IndicatorValue=s.Carrier WHERE v.IndicatorValue IS NULL)
 OR EXISTS(SELECT 1 FROM OrderHeader h LEFT JOIN IndicatorValue v ON v.IndicatorName='COUNTRY' AND v.IndicatorValue=h.Country WHERE v.IndicatorValue IS NULL)
 OR EXISTS(SELECT 1 FROM OrderHeader h LEFT JOIN IndicatorValue v ON v.IndicatorName=CONCAT('REGION_',h.Country) AND v.IndicatorValue=h.Region
           WHERE v.IndicatorValue IS NULL AND EXISTS(SELECT 1 FROM IndicatorValue d WHERE d.IndicatorName=CONCAT('REGION_',h.Country))) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:unknown_indicator_code';
END IF;
-- Stock reconciliation: available stock equals every adjustment minus every unit on an order
-- that was not cancelled. Acceptance deducts once and cancellation restores once, so this holds.
IF EXISTS(SELECT 1 FROM Inventory i
 WHERE i.AvailableQuantity <> COALESCE((SELECT SUM(a.QuantityChange) FROM StockAdjustment a WHERE a.ProductID=i.ProductID),0)
                            - COALESCE((SELECT SUM(l.Quantity) FROM OrderLine l JOIN OrderHeader h ON h.OrderID=l.OrderID WHERE l.ProductID=i.ProductID AND h.StatusCode<>'CANCELLED'),0)) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:stock_reconciliation';
END IF;
-- A clean seed has no rejected operations and leaves no open sessions behind.
IF EXISTS(SELECT 1 FROM RejectedOperation) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:seed_rejections'; END IF;
IF EXISTS(SELECT 1 FROM AppSession WHERE ClosedAt IS NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:open_seed_session'; END IF;
END$$

-- For every audited table: each live row has exactly one open history version, and that version
-- holds exactly the row's current values. Column lists are read from the catalog, so new columns
-- and newly audited tables are checked without editing this script.
CREATE PROCEDURE sp_validate_history()
BEGIN
DECLARE v_done BOOLEAN DEFAULT FALSE;
DECLARE v_table VARCHAR(64); DECLARE v_join TEXT; DECLARE v_equal TEXT; DECLARE v_keys TEXT; DECLARE v_msg VARCHAR(128);
DECLARE cur_tables CURSOR FOR SELECT TableName FROM AuditedTable WHERE IsActive=1 ORDER BY DisplayOrder;
DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=TRUE;
SET SESSION group_concat_max_len=100000;
OPEN cur_tables;
check_tables: LOOP
 FETCH cur_tables INTO v_table;
 IF v_done THEN LEAVE check_tables; END IF;
 SELECT GROUP_CONCAT(CONCAT('h.`',k.column_name,'` = t.`',k.column_name,'`') ORDER BY k.ordinal_position SEPARATOR ' AND '),
        GROUP_CONCAT(CONCAT('`',k.column_name,'`') ORDER BY k.ordinal_position)
 INTO v_join,v_keys FROM information_schema.key_column_usage k
 WHERE k.table_schema=DATABASE() AND k.table_name=v_table AND k.constraint_name='PRIMARY';
 SELECT GROUP_CONCAT(CONCAT('CAST(h.`',c.column_name,'` AS BINARY) <=> CAST(t.`',c.column_name,'` AS BINARY)') ORDER BY c.ordinal_position SEPARATOR ' AND ')
 INTO v_equal FROM information_schema.columns c
 WHERE c.table_schema=DATABASE() AND c.table_name=v_table
   AND NOT EXISTS(SELECT 1 FROM AuditExcludedColumn x WHERE x.TableName=v_table AND x.ColumnName=c.column_name);
 SET @validate_sql=CONCAT('SELECT COUNT(*) INTO @validate_bad FROM `',v_table,'` t WHERE NOT EXISTS (SELECT 1 FROM `',v_table,'History` h WHERE ',v_join,
                          ' AND h.ValidTo IS NULL AND h.ChangeType<>''DELETE'' AND ',v_equal,')');
 PREPARE validate_stmt FROM @validate_sql; EXECUTE validate_stmt; DEALLOCATE PREPARE validate_stmt;
 IF @validate_bad<>0 THEN SET v_msg=LEFT(CONCAT('validation:history_current_version:',v_table),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_msg; END IF;
 SET @validate_sql=CONCAT('SELECT COUNT(*) INTO @validate_bad FROM (SELECT ',v_keys,' FROM `',v_table,'History` WHERE ValidTo IS NULL GROUP BY ',v_keys,' HAVING COUNT(*)>1) x');
 PREPARE validate_stmt FROM @validate_sql; EXECUTE validate_stmt; DEALLOCATE PREPARE validate_stmt;
 IF @validate_bad<>0 THEN SET v_msg=LEFT(CONCAT('validation:history_open_versions:',v_table),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_msg; END IF;
END LOOP;
CLOSE cur_tables;
SET @validate_sql=NULL,@validate_bad=NULL;
END$$
DELIMITER ;
CALL sp_validate_data();
CALL sp_validate_history();
DROP PROCEDURE sp_validate_data;
DROP PROCEDURE sp_validate_history;
SELECT 'Data validation passed' AS Result;
