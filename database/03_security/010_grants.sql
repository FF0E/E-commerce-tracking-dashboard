-- Three MySQL identities, each with only what it needs:
--   {{DEFINER}}  locked account whose privileges the procedures and triggers run with
--   {{APP_USER}} the web application (system identity UI), through role {{RUNTIME_ROLE}}
--   {{ETL_USER}} the warehouse sweep (a separate system), through role {{ETL_ROLE}}
-- History table grants are issued by the history generator, which creates those tables.

-- Definer: read everything, write only the columns the procedures change.
GRANT SELECT ON `{{DB}}`.* TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.UserAccount TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.Customer TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.Product TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.Inventory TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.OrderHeader TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.OrderLine TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.Shipment TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.StockAdjustment TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.RejectedOperation TO '{{DEFINER}}'@'localhost';
GRANT INSERT ON `{{DB}}`.AppSession TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (DisplayName,ContactEmail,IsActive) ON `{{DB}}`.UserAccount TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (CustomerName) ON `{{DB}}`.Customer TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (ProductName,CategoryCode,CurrentUnitPrice,CurrentUnitCost,IsActive) ON `{{DB}}`.Product TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (AvailableQuantity,LowStockThreshold) ON `{{DB}}`.Inventory TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (StatusCode,CancellationReason,CancelledAt) ON `{{DB}}`.OrderHeader TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (Carrier,TrackingNumber) ON `{{DB}}`.Shipment TO '{{DEFINER}}'@'localhost';
GRANT UPDATE (ClosedAt,CloseReason) ON `{{DB}}`.AppSession TO '{{DEFINER}}'@'localhost';
GRANT TRIGGER ON `{{DB}}`.Shipment TO '{{DEFINER}}'@'localhost';
GRANT TRIGGER ON `{{DB}}`.OrderHeader TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON FUNCTION `{{DB}}`.fn_indicator_ok TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON FUNCTION `{{DB}}`.fn_indicator_domain_exists TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON FUNCTION `{{DB}}`.fn_lookup_ok TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_log_rejection TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_clear_audit_context TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_begin_operation TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_validate_form TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_open_session TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_close_session TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_session_info TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_record_denial TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_create_account TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_update_account TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_create_product TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_update_product TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_adjust_stock TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_place_order TO '{{DEFINER}}'@'localhost';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_order_action TO '{{DEFINER}}'@'localhost';

-- Application runtime role: read business, history and metadata tables; change data only by
-- executing public procedures. No direct INSERT, UPDATE or DELETE, and no access to session hashes.
GRANT SELECT ON `{{DB}}`.Role TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderStatus TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.IndicatorValue TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.ErrorCatalog TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.UserAccount TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.Customer TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.Product TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.Inventory TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderHeader TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderLine TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.Shipment TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.StockAdjustment TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.RejectedOperation TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.WorkflowTransition TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.FormField TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.RoleEntitlement TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.AuditedTable TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.SchemaVersion TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_lookup TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_order_value TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_order_summary TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_low_stock TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_shipped_order_value TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_order_status_timeline TO '{{RUNTIME_ROLE}}';
GRANT SELECT ON `{{DB}}`.v_role_entitlement TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_open_session TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_close_session TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_session_info TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_record_denial TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_create_account TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_update_account TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_create_product TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_update_product TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_adjust_stock TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_place_order TO '{{RUNTIME_ROLE}}';
GRANT EXECUTE ON PROCEDURE `{{DB}}`.sp_order_action TO '{{RUNTIME_ROLE}}';
GRANT '{{RUNTIME_ROLE}}' TO '{{APP_USER}}'@'{{APP_HOST}}';
SET DEFAULT ROLE '{{RUNTIME_ROLE}}' TO '{{APP_USER}}'@'{{APP_HOST}}';

-- Warehouse sweep role: read-only, and only the change feed (history tables), the reference data
-- it decodes, and the current tables it reconciles against. No account or session data.
GRANT SELECT ON `{{DB}}`.OrderHeaderHistory TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderLineHistory TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.ShipmentHistory TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.ProductHistory TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.CustomerHistory TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderHeader TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderLine TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.Shipment TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.Product TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.IndicatorValue TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.OrderStatus TO '{{ETL_ROLE}}';
GRANT SELECT ON `{{DB}}`.SchemaVersion TO '{{ETL_ROLE}}';
GRANT '{{ETL_ROLE}}' TO '{{ETL_USER}}'@'{{APP_HOST}}';
SET DEFAULT ROLE '{{ETL_ROLE}}' TO '{{ETL_USER}}'@'{{APP_HOST}}';
