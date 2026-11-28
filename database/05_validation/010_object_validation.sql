DELIMITER $$
CREATE PROCEDURE sp_validate_objects()
BEGIN
DECLARE v_problem TEXT;
DECLARE v_runtime VARCHAR(100) DEFAULT CONCAT(CHAR(39),'{{RUNTIME_ROLE}}',CHAR(39),'@',CHAR(39),'%',CHAR(39));
DECLARE v_etl VARCHAR(100) DEFAULT CONCAT(CHAR(39),'{{ETL_ROLE}}',CHAR(39),'@',CHAR(39),'%',CHAR(39));

-- Base tables, all InnoDB.
SELECT GROUP_CONCAT(t.name) INTO v_problem FROM (
 SELECT 'Role' AS name UNION ALL SELECT 'OrderStatus' UNION ALL SELECT 'IndicatorValue' UNION ALL SELECT 'ErrorCatalog'
 UNION ALL SELECT 'UserAccount' UNION ALL SELECT 'Customer' UNION ALL SELECT 'Product' UNION ALL SELECT 'Inventory'
 UNION ALL SELECT 'AppSession' UNION ALL SELECT 'OrderHeader' UNION ALL SELECT 'OrderLine' UNION ALL SELECT 'Shipment'
 UNION ALL SELECT 'StockAdjustment' UNION ALL SELECT 'RejectedOperation' UNION ALL SELECT 'WorkflowTransition'
 UNION ALL SELECT 'FormField' UNION ALL SELECT 'RoleEntitlement' UNION ALL SELECT 'AuditedTable'
 UNION ALL SELECT 'AuditExcludedColumn' UNION ALL SELECT 'SchemaVersion' UNION ALL SELECT 'BuildLog') t
WHERE NOT EXISTS(SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=t.name AND table_type='BASE TABLE' AND engine='InnoDB');
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:missing_table:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
IF EXISTS(SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='AuditLog') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:generic_audit_log_still_present'; END IF;

-- Views.
SELECT GROUP_CONCAT(t.name) INTO v_problem FROM (
 SELECT 'v_lookup' AS name UNION ALL SELECT 'v_order_value' UNION ALL SELECT 'v_order_summary' UNION ALL SELECT 'v_low_stock'
 UNION ALL SELECT 'v_shipped_order_value' UNION ALL SELECT 'v_order_status_timeline' UNION ALL SELECT 'v_role_entitlement'
 UNION ALL SELECT 'v_audit_grid' UNION ALL SELECT 'v_audit_grid_lag') t
WHERE NOT EXISTS(SELECT 1 FROM information_schema.views WHERE table_schema=DATABASE() AND table_name=t.name);
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:missing_view:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;

-- Every audited table has a history table that mirrors every column except the excluded ones.
SELECT GROUP_CONCAT(a.TableName) INTO v_problem FROM AuditedTable a WHERE a.IsActive=1 AND NOT EXISTS(
 SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=CONCAT(a.TableName,'History') AND engine='InnoDB');
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:missing_history_table:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
SELECT GROUP_CONCAT(CONCAT(c.table_name,'.',c.column_name)) INTO v_problem
FROM information_schema.columns c JOIN AuditedTable a ON a.TableName=c.table_name AND a.IsActive=1
WHERE c.table_schema=DATABASE()
  AND NOT EXISTS(SELECT 1 FROM AuditExcludedColumn x WHERE x.TableName=c.table_name AND x.ColumnName=c.column_name)
  AND NOT EXISTS(SELECT 1 FROM information_schema.columns h WHERE h.table_schema=DATABASE() AND h.table_name=CONCAT(c.table_name,'History') AND h.column_name=c.column_name AND h.column_type=c.column_type);
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:history_column_mismatch:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
SELECT GROUP_CONCAT(CONCAT(x.TableName,'.',x.ColumnName)) INTO v_problem FROM AuditExcludedColumn x
WHERE EXISTS(SELECT 1 FROM information_schema.columns h WHERE h.table_schema=DATABASE() AND h.table_name=CONCAT(x.TableName,'History') AND h.column_name=x.ColumnName);
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:excluded_column_in_history:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
SELECT GROUP_CONCAT(a.TableName) INTO v_problem FROM AuditedTable a WHERE a.IsActive=1 AND (
 SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND trigger_name IN (
  CONCAT('trg_',LOWER(a.TableName),'_history_ai'),CONCAT('trg_',LOWER(a.TableName),'_history_au'),CONCAT('trg_',LOWER(a.TableName),'_history_ad'),
  CONCAT('trg_',LOWER(a.TableName),'history_append_only_bu'),CONCAT('trg_',LOWER(a.TableName),'history_append_only_bd')))<>5;
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:history_triggers:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
IF NOT EXISTS(SELECT 1 FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND trigger_name='trg_shipment_after_insert') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:trigger_shipment'; END IF;
IF NOT EXISTS(SELECT 1 FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND trigger_name='trg_orderheader_status_guard') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:trigger_status_guard'; END IF;

-- Routines run with the locked definer's privileges and carry the release they were built from.
SELECT GROUP_CONCAT(t.name) INTO v_problem FROM (
 SELECT 'sp_log_rejection' AS name UNION ALL SELECT 'sp_clear_audit_context' UNION ALL SELECT 'sp_begin_operation'
 UNION ALL SELECT 'sp_validate_form' UNION ALL SELECT 'sp_open_session' UNION ALL SELECT 'sp_close_session'
 UNION ALL SELECT 'sp_session_info' UNION ALL SELECT 'sp_record_denial' UNION ALL SELECT 'sp_create_account'
 UNION ALL SELECT 'sp_update_account' UNION ALL SELECT 'sp_create_product' UNION ALL SELECT 'sp_update_product'
 UNION ALL SELECT 'sp_adjust_stock' UNION ALL SELECT 'sp_place_order' UNION ALL SELECT 'sp_order_action'
 UNION ALL SELECT 'fn_indicator_ok' UNION ALL SELECT 'fn_indicator_domain_exists' UNION ALL SELECT 'fn_lookup_ok') t
WHERE NOT EXISTS(SELECT 1 FROM information_schema.routines WHERE routine_schema=DATABASE() AND routine_name=t.name AND security_type='DEFINER' AND definer='{{DEFINER}}@localhost' AND routine_comment='Release {{VERSION_TAG}}');
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:routine:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;

-- Keys, relationships and constraints.
IF (SELECT COUNT(*) FROM information_schema.referential_constraints WHERE constraint_schema=DATABASE())<>17 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:foreign_keys'; END IF;
IF EXISTS(SELECT 1 FROM information_schema.table_constraints WHERE constraint_schema=DATABASE() AND constraint_type='CHECK' AND enforced<>'YES') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:check_not_enforced'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderLine' AND index_name='PRIMARY') <=> 'OrderID,LineNumber') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:key_OrderLine'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderLine' AND index_name='uq_orderline_productid' AND non_unique=0) <=> 'OrderID,ProductID') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:key_OrderLine'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderHeader' AND index_name='uq_orderheader_submissionreference' AND non_unique=0) <=> 'CustomerID,SubmissionReference') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:key_OrderHeader'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='StockAdjustment' AND index_name='uq_stockadjustment_reference' AND non_unique=0) <=> 'ActorAccountID,AdjustmentReference') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:key_StockAdjustment'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='IndicatorValue' AND index_name='PRIMARY') <=> 'IndicatorName,IndicatorValue') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:key_IndicatorValue'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderHeader' AND index_name='ix_order_customer_time') <=> 'CustomerID,SubmittedAt,OrderID') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:index'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderHeader' AND index_name='ix_order_status_time') <=> 'StatusCode,SubmittedAt,OrderID') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:index'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='OrderHeader' AND index_name='ix_order_time') <=> 'SubmittedAt,OrderID') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:index'; END IF;
IF NOT ((SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index) FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='Shipment' AND index_name='ix_shipment_time') <=> 'DispatchedAt,OrderID') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:index'; END IF;

-- MySQL identities.
IF NOT EXISTS(SELECT 1 FROM mysql.user WHERE User='{{DEFINER}}' AND Host='localhost' AND account_locked='Y') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:definer'; END IF;
IF NOT EXISTS(SELECT 1 FROM mysql.default_roles WHERE USER='{{APP_USER}}' AND HOST='{{APP_HOST}}' AND DEFAULT_ROLE_USER='{{RUNTIME_ROLE}}') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:runtime_role'; END IF;
IF NOT EXISTS(SELECT 1 FROM mysql.default_roles WHERE USER='{{ETL_USER}}' AND HOST='{{APP_HOST}}' AND DEFAULT_ROLE_USER='{{ETL_ROLE}}') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:etl_role'; END IF;

-- The application role reads data and executes public procedures, nothing more.
SELECT GROUP_CONCAT(t.name) INTO v_problem FROM (
 SELECT 'sp_open_session' AS name UNION ALL SELECT 'sp_close_session' UNION ALL SELECT 'sp_session_info' UNION ALL SELECT 'sp_record_denial'
 UNION ALL SELECT 'sp_create_account' UNION ALL SELECT 'sp_update_account' UNION ALL SELECT 'sp_create_product' UNION ALL SELECT 'sp_update_product'
 UNION ALL SELECT 'sp_adjust_stock' UNION ALL SELECT 'sp_place_order' UNION ALL SELECT 'sp_order_action') t
WHERE NOT EXISTS(SELECT 1 FROM mysql.procs_priv WHERE Db=DATABASE() AND User='{{RUNTIME_ROLE}}' AND Routine_name=t.name AND FIND_IN_SET('Execute',Proc_priv)>0);
IF v_problem IS NOT NULL THEN SET v_problem=LEFT(CONCAT('validation:execute_grant:',v_problem),128); SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_problem; END IF;
IF NOT EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND table_name='OrderHeaderHistory' AND grantee=v_runtime AND privilege_type='SELECT') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:history_select_grant'; END IF;
IF EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND grantee=v_runtime AND privilege_type<>'SELECT'
 AND NOT (privilege_type='SHOW VIEW' AND table_name IN ('v_audit_grid','v_audit_grid_lag')))
 OR EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND grantee=v_runtime AND table_name IN ('AppSession','BuildLog'))
 OR EXISTS(SELECT 1 FROM information_schema.schema_privileges WHERE table_schema=DATABASE() AND grantee=v_runtime)
 OR EXISTS(SELECT 1 FROM information_schema.column_privileges WHERE table_schema=DATABASE() AND grantee=v_runtime)
 OR EXISTS(SELECT 1 FROM mysql.procs_priv WHERE Db=DATABASE() AND User='{{RUNTIME_ROLE}}' AND Routine_name IN ('sp_log_rejection','sp_clear_audit_context','sp_begin_operation','sp_validate_form')) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:excess_runtime_privilege';
END IF;
-- The warehouse role only reads, and never sees accounts, sessions or credentials.
IF EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND grantee=v_etl AND privilege_type<>'SELECT')
 OR EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND grantee=v_etl AND table_name IN ('UserAccount','UserAccountHistory','AppSession','RejectedOperation'))
 OR EXISTS(SELECT 1 FROM information_schema.schema_privileges WHERE table_schema=DATABASE() AND grantee=v_etl)
 OR EXISTS(SELECT 1 FROM mysql.procs_priv WHERE Db=DATABASE() AND User='{{ETL_ROLE}}') THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:excess_etl_privilege';
END IF;
IF NOT EXISTS(SELECT 1 FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND table_name='OrderHeaderHistory' AND grantee=v_etl AND privilege_type='SELECT') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='validation:etl_grant'; END IF;
END$$
DELIMITER ;
CALL sp_validate_objects();
DROP PROCEDURE sp_validate_objects;
SELECT 'Object validation passed' AS Result;
