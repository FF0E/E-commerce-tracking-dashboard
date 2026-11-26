-- Only the build identity provisions the first administrator.
-- Hashes are generated from locally supplied passwords; no default password is committed.
SET @audit_actor=NULL,@audit_source='BUILD',@audit_context=UUID(),@audit_reason='Bootstrap administrator';
INSERT INTO UserAccount(AccountID,LoginName,DisplayName,ContactEmail,PasswordHash,RoleCode)
VALUES(1,'admin','Demo Administrator','admin@example.invalid','{{ADMIN_HASH}}','ADMINISTRATOR');
SET @audit_actor=NULL,@audit_source=NULL,@audit_context=NULL,@audit_reason=NULL;

-- Everything else goes through the public procedures. The build opens a session for each
-- fictional person it acts for, exactly as the web application does after a sign-in, so the
-- history shows the build as the acting system and the person it acted for.
SET @admin_session=HEX(RANDOM_BYTES(32));
CALL sp_open_session(1,@admin_session,'BUILD',UUID());
CALL sp_create_account(@admin_session,UUID(),'staff','Demo Staff','staff@example.invalid','{{DEMO_HASH}}','STAFF',NULL);
CALL sp_create_account(@admin_session,UUID(),'staff2','Second Staff','staff2@example.invalid','{{DEMO_HASH}}','STAFF',NULL);
CALL sp_create_account(@admin_session,UUID(),'customer','Demo Customer','customer@example.invalid','{{DEMO_HASH}}','CUSTOMER','Demo Customer');
CALL sp_create_account(@admin_session,UUID(),'customer2','Second Customer','customer2@example.invalid','{{DEMO_HASH}}','CUSTOMER','Second Customer');

SET @staff_session=HEX(RANDOM_BYTES(32));
CALL sp_open_session(2,@staff_session,'BUILD',UUID());
CALL sp_create_product(@staff_session,UUID(),'P020','Desk Lamp','HOME_OFFICE','20.00','11.00','3');
CALL sp_create_product(@staff_session,UUID(),'P015','Notebook Set','HOME_OFFICE','15.00','7.50','3');
CALL sp_create_product(@staff_session,UUID(),'PLOW','Cable','ELECTRONICS','5.00','2.10','3');
CALL sp_adjust_stock(@staff_session,UUID(),1,'20','Opening stock','seed-stock-1');
CALL sp_adjust_stock(@staff_session,UUID(),2,'20','Opening stock','seed-stock-2');
CALL sp_adjust_stock(@staff_session,UUID(),3,'3','Opening stock','seed-stock-3');

SET @customer_session=HEX(RANDOM_BYTES(32)),@customer2_session=HEX(RANDOM_BYTES(32));
CALL sp_open_session(4,@customer_session,'BUILD',UUID());
CALL sp_open_session(5,@customer2_session,'BUILD',UUID());
CALL sp_place_order(@customer_session,UUID(),'seed-55','Demo Customer','1 Sample Street','Sample City','NJ','07001','US',JSON_ARRAY(JSON_OBJECT('product_id',1,'quantity',2),JSON_OBJECT('product_id',2,'quantity',1)));
CALL sp_order_action(@staff_session,UUID(),1,'MARK_READY',NULL);
CALL sp_order_action(@staff_session,UUID(),1,'DISPATCH',JSON_OBJECT('carrier','UPS','tracking_number','DEMO-001'));
CALL sp_place_order(@customer2_session,UUID(),'seed-40','Second Customer','2 Sample Street','Sample City','NY','10001','US',JSON_ARRAY(JSON_OBJECT('product_id',1,'quantity',2)));
CALL sp_order_action(@staff_session,UUID(),2,'MARK_READY',NULL);
CALL sp_order_action(@staff_session,UUID(),2,'DISPATCH',JSON_OBJECT('carrier','USPS','tracking_number','DEMO-002'));

CALL sp_close_session(@admin_session);
CALL sp_close_session(@staff_session);
CALL sp_close_session(@customer_session);
CALL sp_close_session(@customer2_session);
SET @admin_session=NULL,@staff_session=NULL,@customer_session=NULL,@customer2_session=NULL;
