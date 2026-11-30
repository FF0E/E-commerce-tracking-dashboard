-- Reference data and metadata. Each row here changes behaviour without a code change:
-- a new indicator value appears in combo boxes and passes validation, a new workflow row adds an
-- action button, a new form field appears on its form, and a new entitlement opens a screen.
-- The history triggers record these rows as changes made by the build.
SET @audit_actor=NULL,@audit_source='BUILD',@audit_context=UUID(),@audit_reason='Reference data seed';
START TRANSACTION;

INSERT INTO Role(RoleCode,RoleName,DisplayOrder) VALUES
('CUSTOMER','Customer',10),('STAFF','Staff',20),('ADMINISTRATOR','Administrator',30);

INSERT INTO OrderStatus(StatusCode,StatusName,DisplayOrder) VALUES
('PENDING','Pending',10),('READY_TO_SHIP','Ready to Ship',20),('SHIPPED','Shipped',30),('CANCELLED','Cancelled',40);

INSERT INTO IndicatorValue(IndicatorName,IndicatorValue,Description,DisplayOrder) VALUES
('PRODUCT_CATEGORY','HOME_OFFICE','Home Office',10),
('PRODUCT_CATEGORY','ELECTRONICS','Electronics',20),
('PRODUCT_CATEGORY','KITCHEN','Kitchen',30),
('PRODUCT_CATEGORY','OUTDOOR','Outdoor',40),
('PRODUCT_CATEGORY','APPAREL','Apparel',50),
('PRODUCT_CATEGORY','TOYS','Toys and Games',60),
('PRODUCT_CATEGORY','BEAUTY','Beauty',70),
('PRODUCT_CATEGORY','BOOKS','Books',80),
('CARRIER','UPS','UPS',10),
('CARRIER','USPS','USPS',20),
('CARRIER','FEDEX','FedEx',30),
('CARRIER','DHL','DHL',40),
('COUNTRY','US','United States',10),
('ACTIVE_FLAG','1','Active',10),
('ACTIVE_FLAG','0','Inactive',20),
('CHANGE_SOURCE','UI','Web application',10),
('CHANGE_SOURCE','BATCH','Batch job',20),
('CHANGE_SOURCE','BUILD','Build and seed',30),
('CHANGE_SOURCE','BACKFILL','Historical backfill',40),
('CHANGE_SOURCE','BASELINE','History baseline',50),
('CHANGE_SOURCE','MANUAL','Direct database change',60),
('CHANGE_TYPE','INSERT','Created',10),
('CHANGE_TYPE','UPDATE','Changed',20),
('CHANGE_TYPE','DELETE','Deleted',30),
('REGION_US','AL','Alabama',10),('REGION_US','AK','Alaska',20),('REGION_US','AZ','Arizona',30),
('REGION_US','AR','Arkansas',40),('REGION_US','CA','California',50),('REGION_US','CO','Colorado',60),
('REGION_US','CT','Connecticut',70),('REGION_US','DE','Delaware',80),('REGION_US','DC','District of Columbia',90),
('REGION_US','FL','Florida',100),('REGION_US','GA','Georgia',110),('REGION_US','HI','Hawaii',120),
('REGION_US','ID','Idaho',130),('REGION_US','IL','Illinois',140),('REGION_US','IN','Indiana',150),
('REGION_US','IA','Iowa',160),('REGION_US','KS','Kansas',170),('REGION_US','KY','Kentucky',180),
('REGION_US','LA','Louisiana',190),('REGION_US','ME','Maine',200),('REGION_US','MD','Maryland',210),
('REGION_US','MA','Massachusetts',220),('REGION_US','MI','Michigan',230),('REGION_US','MN','Minnesota',240),
('REGION_US','MS','Mississippi',250),('REGION_US','MO','Missouri',260),('REGION_US','MT','Montana',270),
('REGION_US','NE','Nebraska',280),('REGION_US','NV','Nevada',290),('REGION_US','NH','New Hampshire',300),
('REGION_US','NJ','New Jersey',310),('REGION_US','NM','New Mexico',320),('REGION_US','NY','New York',330),
('REGION_US','NC','North Carolina',340),('REGION_US','ND','North Dakota',350),('REGION_US','OH','Ohio',360),
('REGION_US','OK','Oklahoma',370),('REGION_US','OR','Oregon',380),('REGION_US','PA','Pennsylvania',390),
('REGION_US','RI','Rhode Island',400),('REGION_US','SC','South Carolina',410),('REGION_US','SD','South Dakota',420),
('REGION_US','TN','Tennessee',430),('REGION_US','TX','Texas',440),('REGION_US','UT','Utah',450),
('REGION_US','VT','Vermont',460),('REGION_US','VA','Virginia',470),('REGION_US','WA','Washington',480),
('REGION_US','WV','West Virginia',490),('REGION_US','WI','Wisconsin',500),('REGION_US','WY','Wyoming',510);

-- The error taxonomy. WARNING: the operation completed but something deserves attention.
-- RETRYABLE: a temporary failure; retry with the same reference. REJECTED: the request broke a rule;
-- fix it rather than retry. CRITICAL: data integrity or the system is at stake; stop and alert.
-- The application looks up the exact code first, then the part before the colon.
INSERT INTO ErrorCatalog(ErrorCode,ErrorClass,HttpStatus,UserMessage,CallerAction) VALUES
('warning:replayed','WARNING',200,'This request was already completed earlier, so the original result is shown and nothing changed.','Show the original result. Do not submit again.'),
('warning:low_stock','WARNING',200,'Saved. At least one product is now at or below its low-stock threshold.','Show the confirmation and alert staff to restock.'),
('warning','WARNING',200,'Saved, with a note that needs attention.','Show the confirmation and the note.'),
('unauthenticated','REJECTED',401,'Your session has ended. Please sign in again.','Send the user to the sign-in page.'),
('forbidden','REJECTED',403,'You do not have permission for this action.','Do not retry. Ask an administrator if access is needed.'),
('forbidden:transition','REJECTED',403,'Your role cannot take this action on an order in its current status.','Do not retry. Refresh the order to see the actions available to you.'),
('forbidden:no_customer_profile','REJECTED',403,'Only customer accounts can place orders.','Do not retry.'),
('forbidden:history_is_append_only','CRITICAL',403,'History records cannot be changed or deleted.','Stop. Someone tried to alter history; review the database account that did it.'),
('not_found','REJECTED',404,'The record was not found.','Check the number and try again.'),
('not_found:page','REJECTED',404,'That page does not exist.','Check the address, or use the menu.'),
('not_found:order','REJECTED',404,'That order was not found.','Check the order number. Customers can only see their own orders.'),
('not_found:product','REJECTED',404,'That product was not found.','Check the product and try again.'),
('not_found:account','REJECTED',404,'That account was not found.','Check the account and try again.'),
('conflict','REJECTED',409,'The request conflicts with the current state of the record.','Refresh to see the current state, then decide whether to try again.'),
('conflict:status','REJECTED',409,'The order is no longer in a status that allows this action.','Refresh the order to see its current status.'),
('conflict:reference','REJECTED',409,'This reference was already used with different details.','Use a new reference, or repeat the original request exactly.'),
('conflict:insufficient_stock','REJECTED',409,'There is not enough stock for one of the products.','Reduce the quantity or choose another product.'),
('conflict:transition','CRITICAL',500,'A status change was attempted that the workflow does not allow.','Stop. A status was changed outside the workflow; review the database account that did it.'),
('conflict:transition_result','CRITICAL',500,'The action finished in a status the workflow did not expect, so it was rolled back.','Stop. The workflow metadata and the action disagree; an administrator must review them.'),
('conflict:shipment_status','CRITICAL',500,'A shipment did not match the order status, so it was rolled back.','Stop and alert an administrator.'),
('invalid','REJECTED',400,'Some of the information entered is not valid.','Correct the highlighted information and submit again.'),
('invalid:context','REJECTED',400,'The request is missing its reference.','This is an application error; report it.'),
('invalid:unknown_field','REJECTED',400,'The form contained a field it does not allow.','Reload the form and submit again.'),
('invalid:price','REJECTED',400,'Enter a price greater than zero with at most two decimal places.','Correct the price.'),
('invalid:cost','REJECTED',400,'Enter a cost greater than zero with at most two decimal places.','Correct the cost.'),
('invalid:category','REJECTED',400,'Choose a category from the list.','Correct the category.'),
('invalid:carrier','REJECTED',400,'Choose a carrier from the list.','Correct the carrier.'),
('invalid:region','REJECTED',400,'Choose a state from the list.','Correct the state.'),
('invalid:country','REJECTED',400,'Choose a country from the list.','Correct the country.'),
('invalid:reason','REJECTED',400,'Enter a reason (up to 255 characters).','Add a reason.'),
('invalid:tracking_number','REJECTED',400,'Enter a tracking number (up to 100 characters).','Add the tracking number.'),
('invalid:unchanged_tracking','REJECTED',400,'The new carrier and tracking number are the same as the current ones.','Change at least one of them.'),
('invalid:stock_range','REJECTED',400,'That adjustment would make the stock negative.','Use a smaller quantity.'),
('invalid:zero_adjustment','REJECTED',400,'An adjustment must change the stock by at least one unit.','Enter a quantity other than zero.'),
('invalid:duplicate_product','REJECTED',400,'Each product can appear only once in an order.','Combine the quantities into one line.'),
('invalid:inactive_or_missing_product','REJECTED',400,'One of the products is no longer available.','Remove it from the order.'),
('invalid:lines','REJECTED',400,'An order needs at least one product.','Add a product.'),
('invalid:role_profile','REJECTED',400,'Customer accounts need a customer name, and other roles must not have one.','Correct the role or the customer name.'),
('invalid:csrf','REJECTED',400,'The form expired. Please reload the page.','Reload the page and submit again.'),
('mysql:1062','REJECTED',409,'That value is already in use (for example a login name or product code).','Choose a different value.'),
('mysql:1213','RETRYABLE',503,'The database was busy and the change was not saved.','Retry once with the same reference; it cannot create a duplicate.'),
('mysql:1205','RETRYABLE',503,'The database was busy and the change was not saved.','Retry once with the same reference; it cannot create a duplicate.'),
('mysql:3819','CRITICAL',500,'The change broke a data integrity rule and was rolled back.','Stop and report it; a procedure let invalid data through.'),
('mysql:1452','CRITICAL',500,'The change referred to a record that does not exist and was rolled back.','Stop and report it.'),
('unavailable','RETRYABLE',503,'The database is not available right now. Nothing was changed.','Wait a moment and retry. Saved data is not shown as empty.'),
('unconfirmed','RETRYABLE',503,'We could not confirm whether the change was saved.','Check the record before retrying, and retry with the same reference.'),
('failed:sweep','RETRYABLE',503,'The warehouse sweep failed. Nothing was changed, and the reports keep the last good data.','Retry the sweep. If it fails again, read the error in the list of recent sweeps.'),
('unexpected','CRITICAL',500,'Something went wrong. The error has been recorded.','Stop and report it.');

-- The order workflow. Statuses with no outgoing row (SHIPPED, CANCELLED) are final.
-- CORRECT_TRACKING keeps the status SHIPPED; it is an action, not a status change.
-- The customer self-cancel row ships inactive: one UPDATE turns it on, with no code change.
INSERT INTO WorkflowTransition(WorkflowName,ActionCode,FromStatus,ToStatus,RoleCode,ActionLabel,FormCode,DisplayOrder,IsActive) VALUES
('ORDER','MARK_READY','PENDING','READY_TO_SHIP','STAFF','Mark ready to ship',NULL,10,1),
('ORDER','DISPATCH','READY_TO_SHIP','SHIPPED','STAFF','Dispatch','ORDER_DISPATCH',20,1),
('ORDER','CANCEL','PENDING','CANCELLED','STAFF','Cancel order','ORDER_CANCEL',30,1),
('ORDER','CANCEL','READY_TO_SHIP','CANCELLED','STAFF','Cancel order','ORDER_CANCEL',30,1),
('ORDER','CORRECT_TRACKING','SHIPPED','SHIPPED','STAFF','Correct tracking','ORDER_CORRECT_TRACKING',40,1),
('ORDER','CANCEL','PENDING','CANCELLED','CUSTOMER','Cancel my order','ORDER_CANCEL',30,0);

-- Form definitions. The browser renders these, the application validates against them, and
-- sp_order_action validates workflow inputs against them.
INSERT INTO FormField(FormCode,FieldName,FieldLabel,InputType,IndicatorName,IsRequired,IsReadOnly,MaxLength,MinimumValue,MaximumValue,ShowWhenField,ShowWhenValue,HelpText,DisplayOrder) VALUES
('ORDER_DISPATCH','carrier','Carrier','SELECT','CARRIER',1,0,NULL,NULL,NULL,NULL,NULL,NULL,10),
('ORDER_DISPATCH','tracking_number','Tracking number','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,20),
('ORDER_CANCEL','reason','Reason for cancelling','TEXTAREA',NULL,1,0,255,NULL,NULL,NULL,NULL,'Stock for every line is restored when the order is cancelled.',10),
('ORDER_CORRECT_TRACKING','carrier','Carrier','SELECT','CARRIER',1,0,NULL,NULL,NULL,NULL,NULL,NULL,10),
('ORDER_CORRECT_TRACKING','tracking_number','Tracking number','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,20),
('ORDER_CORRECT_TRACKING','reason','Reason for the correction','TEXTAREA',NULL,1,0,255,NULL,NULL,NULL,NULL,'The dispatch time and the rest of the order do not change.',30),
('ORDER_SUBMIT','recipient_name','Recipient name','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,10),
('ORDER_SUBMIT','street_address','Street address','TEXT',NULL,1,0,255,NULL,NULL,NULL,NULL,NULL,20),
('ORDER_SUBMIT','city','City','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,30),
('ORDER_SUBMIT','country','Country','SELECT','COUNTRY',1,0,NULL,NULL,NULL,NULL,NULL,NULL,40),
('ORDER_SUBMIT','region','State','SELECT','REGION_{country}',1,0,NULL,NULL,NULL,NULL,NULL,NULL,50),
('ORDER_SUBMIT','postal_code','Postal code','TEXT',NULL,1,0,20,NULL,NULL,NULL,NULL,NULL,60),
('PRODUCT_CREATE','product_code','Product code','TEXT',NULL,1,0,40,NULL,NULL,NULL,NULL,'Unique; compared without regard to letter case.',10),
('PRODUCT_CREATE','product_name','Product name','TEXT',NULL,1,0,150,NULL,NULL,NULL,NULL,NULL,20),
('PRODUCT_CREATE','category','Category','SELECT','PRODUCT_CATEGORY',1,0,NULL,NULL,NULL,NULL,NULL,NULL,30),
('PRODUCT_CREATE','unit_price','Unit price (USD)','MONEY',NULL,1,0,NULL,0.01,99999999.99,NULL,NULL,NULL,40),
('PRODUCT_CREATE','unit_cost','Unit cost (USD)','MONEY',NULL,1,0,NULL,0.01,99999999.99,NULL,NULL,'What the product costs us; used for profit reporting.',50),
('PRODUCT_CREATE','low_stock_threshold','Low-stock threshold','INTEGER',NULL,1,0,NULL,0,2147483647,NULL,NULL,'New products start with zero stock.',60),
('PRODUCT_EDIT','product_name','Product name','TEXT',NULL,1,0,150,NULL,NULL,NULL,NULL,NULL,10),
('PRODUCT_EDIT','category','Category','SELECT','PRODUCT_CATEGORY',1,0,NULL,NULL,NULL,NULL,NULL,NULL,20),
('PRODUCT_EDIT','unit_price','Unit price (USD)','MONEY',NULL,1,0,NULL,0.01,99999999.99,NULL,NULL,'Existing orders keep the price they were accepted at.',30),
('PRODUCT_EDIT','unit_cost','Unit cost (USD)','MONEY',NULL,1,0,NULL,0.01,99999999.99,NULL,NULL,NULL,40),
('PRODUCT_EDIT','low_stock_threshold','Low-stock threshold','INTEGER',NULL,1,0,NULL,0,2147483647,NULL,NULL,NULL,50),
('PRODUCT_EDIT','is_active','Status','SELECT','ACTIVE_FLAG',1,0,NULL,NULL,NULL,NULL,NULL,'Inactive products stay on past orders but cannot be ordered.',60),
('STOCK_ADJUST','quantity_change','Quantity change','INTEGER',NULL,1,0,NULL,-2147483647,2147483647,NULL,NULL,'Use a negative number to remove stock.',10),
('STOCK_ADJUST','reason','Reason','TEXT',NULL,1,0,255,NULL,NULL,NULL,NULL,NULL,20),
('STOCK_ADJUST','adjustment_reference','Adjustment reference','TEXT',NULL,1,0,64,NULL,NULL,NULL,NULL,'Filled in for you. Submitting the same reference again returns the original result.',30),
('ACCOUNT_CREATE','login_name','Login name','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,10),
('ACCOUNT_CREATE','display_name','Display name','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,20),
('ACCOUNT_CREATE','contact_email','Contact e-mail','EMAIL',NULL,1,0,254,NULL,NULL,NULL,NULL,NULL,30),
('ACCOUNT_CREATE','role','Role','SELECT','ROLE',1,0,NULL,NULL,NULL,NULL,NULL,'The role cannot be changed after the account is created.',40),
('ACCOUNT_CREATE','customer_name','Customer name','TEXT',NULL,1,0,100,NULL,NULL,'role','CUSTOMER',NULL,50),
('ACCOUNT_CREATE','initial_password','Initial password','PASSWORD',NULL,1,0,128,NULL,NULL,NULL,NULL,'Stored only as a salted hash.',60),
('ACCOUNT_EDIT','role','Role','SELECT','ROLE',0,1,NULL,NULL,NULL,NULL,NULL,'The role is fixed when the account is created.',10),
('ACCOUNT_EDIT','display_name','Display name','TEXT',NULL,1,0,100,NULL,NULL,NULL,NULL,NULL,20),
('ACCOUNT_EDIT','contact_email','Contact e-mail','EMAIL',NULL,1,0,254,NULL,NULL,NULL,NULL,NULL,30),
('ACCOUNT_EDIT','customer_name','Customer name','TEXT',NULL,1,0,100,NULL,NULL,'role','CUSTOMER',NULL,40),
('ACCOUNT_EDIT','is_active','Status','SELECT','ACTIVE_FLAG',1,0,NULL,NULL,NULL,NULL,NULL,'Deactivating an account signs it out everywhere.',50);

-- Entitlements as data: what each role may run, open, and read.
INSERT INTO RoleEntitlement(RoleCode,AssetType,AssetName,Description) VALUES
('CUSTOMER','PROCEDURE','sp_place_order','Submit an order for the signed-in customer'),
('CUSTOMER','PROCEDURE','sp_order_action','Take the customer actions WorkflowTransition allows on own orders'),
('CUSTOMER','SCREEN','CATALOG','Browse active products and place an order'),
('CUSTOMER','SCREEN','MY_ORDERS','List own orders'),
('CUSTOMER','SCREEN','ORDER_DETAIL','View an order, its lines, shipment and status timeline'),
('STAFF','PROCEDURE','sp_create_product','Create a product and its inventory row'),
('STAFF','PROCEDURE','sp_update_product','Change a product name, category, price, cost, threshold or status'),
('STAFF','PROCEDURE','sp_adjust_stock','Adjust available stock with a reason and reference'),
('STAFF','PROCEDURE','sp_order_action','Take the staff actions WorkflowTransition allows'),
('STAFF','SCREEN','DASHBOARD','Daily operational metrics with drill-down'),
('STAFF','SCREEN','ORDERS','Search and page through all orders'),
('STAFF','SCREEN','ORDER_DETAIL','View any order and take workflow actions'),
('STAFF','SCREEN','PRODUCTS','Maintain products and stock'),
('STAFF','SCREEN','LOW_STOCK','Products at or below their threshold'),
('ADMINISTRATOR','PROCEDURE','sp_create_account','Create an account and, for customers, its profile'),
('ADMINISTRATOR','PROCEDURE','sp_update_account','Change account details or activate and deactivate accounts'),
('ADMINISTRATOR','SCREEN','DASHBOARD','Daily operational metrics with drill-down'),
('ADMINISTRATOR','SCREEN','ORDERS','Search and page through all orders'),
('ADMINISTRATOR','SCREEN','ORDER_DETAIL','View any order (read only)'),
('ADMINISTRATOR','SCREEN','PRODUCTS','View products and stock (read only)'),
('ADMINISTRATOR','SCREEN','LOW_STOCK','Products at or below their threshold'),
('ADMINISTRATOR','SCREEN','ACCOUNTS','Maintain accounts'),
('ADMINISTRATOR','SCREEN','AUDIT_TRAIL','Query the history of any order, product, account or metadata record'),
('ADMINISTRATOR','SCREEN','REJECTED_OPERATIONS','Review rejected and failed operations'),
('ADMINISTRATOR','SCREEN','METADATA','View indicators, workflow, forms and entitlements'),
('ADMINISTRATOR','SCREEN','CONTROL','Run database checks: query plans and refused direct changes'),
('ADMINISTRATOR','REPORT','MONTHLY_SALES','Shipped merchandise value by dispatch month (RQ-03)'),
('ADMINISTRATOR','REPORT','WAREHOUSE','Warehouse sweep status and Power BI style reports');

COMMIT;
SET @audit_actor=NULL,@audit_source=NULL,@audit_context=NULL,@audit_reason=NULL;
