DELIMITER $$
-- Dispatching an order inserts its shipment; this trigger then moves the order to SHIPPED.
CREATE DEFINER='{{DEFINER}}'@'localhost' TRIGGER trg_shipment_after_insert
AFTER INSERT ON Shipment FOR EACH ROW
BEGIN
 UPDATE OrderHeader SET StatusCode='SHIPPED'
 WHERE OrderID=NEW.OrderID AND StatusCode='READY_TO_SHIP';
 IF ROW_COUNT()<>1 THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:shipment_status';
 END IF;
END$$

-- The final-state guard: no status change can happen unless WorkflowTransition allows it,
-- whoever writes it. Statuses with no outgoing transition (SHIPPED, CANCELLED) are therefore final.
CREATE DEFINER='{{DEFINER}}'@'localhost' TRIGGER trg_orderheader_status_guard
BEFORE UPDATE ON OrderHeader FOR EACH ROW
BEGIN
 IF NOT (NEW.StatusCode <=> OLD.StatusCode) AND NOT EXISTS(
   SELECT 1 FROM WorkflowTransition
   WHERE WorkflowName='ORDER' AND FromStatus=OLD.StatusCode AND ToStatus=NEW.StatusCode AND IsActive=1) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:transition';
 END IF;
END$$
DELIMITER ;
