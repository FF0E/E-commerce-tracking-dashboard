-- Public procedures take p_session (the opaque token the application received when the user signed
-- in) and p_context (one correlation ID per request) before their own inputs. They never accept an
-- actor ID or a timestamp: the person comes from AppSession, and every time comes from the database
-- clock. Call each public procedure without an outer transaction and consume all of its result sets.
-- Every failure is rolled back, recorded in RejectedOperation in its own transaction, and re-raised
-- unchanged to the caller. History rows are written by the generated triggers, never by hand.
DELIMITER $$

-- ---------------------------------------------------------------------------------------------
-- Private helpers (the application account cannot execute these)
-- ---------------------------------------------------------------------------------------------

-- Records a failed operation after the caller's rollback. Best effort: a logging failure must
-- never hide the original error, so this procedure swallows its own errors.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_log_rejection(
IN p_operation VARCHAR(64), IN p_actor INT UNSIGNED, IN p_context TEXT, IN p_target VARCHAR(100),
IN p_errno INT, IN p_state CHAR(5), IN p_message TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE CONTINUE HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; END;
START TRANSACTION;
INSERT INTO RejectedOperation(OccurredAt,OperationName,AccountID,ActingSystem,ErrorCode,MySqlErrno,SqlStateCode,ErrorMessage,ContextReference,TargetKey)
VALUES(UTC_TIMESTAMP(6),p_operation,p_actor,SESSION_USER(),
 IF(p_errno=1644,LEFT(COALESCE(p_message,'unknown'),128),CONCAT('mysql:',COALESCE(p_errno,0))),
 COALESCE(p_errno,0),COALESCE(p_state,'HY000'),
 IF(p_errno=1644,NULL,LEFT(p_message,512)),
 LEFT(NULLIF(TRIM(p_context),''),64),LEFT(p_target,100));
COMMIT;
END$$

-- Clears the session variables the history triggers read, so a pooled connection never carries
-- one request's identity into the next.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_clear_audit_context()
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
SET @audit_actor=NULL,@audit_source=NULL,@audit_context=NULL,@audit_reason=NULL;
END$$

-- Resolves the person behind a session, checks the account is active and its role is entitled to
-- the operation, and sets the audit context. Called first inside every public write procedure.
-- The session must be open, unexpired, and opened by the same MySQL account that is calling now.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_begin_operation(
IN p_session TEXT, IN p_context TEXT, IN p_operation VARCHAR(64), IN p_lock_first INT UNSIGNED,
OUT o_actor INT UNSIGNED, OUT o_role VARCHAR(16), OUT o_now DATETIME(6)
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_account INT UNSIGNED DEFAULT NULL;
DECLARE v_source VARCHAR(16);
DECLARE v_active BOOLEAN;
DECLARE v_id INT UNSIGNED;
SET @audit_actor=NULL,@audit_source=NULL,@audit_context=NULL,@audit_reason=NULL;
SET o_actor=NULL,o_role=NULL,o_now=UTC_TIMESTAMP(6);
IF p_context IS NULL OR CHAR_LENGTH(TRIM(p_context))=0 OR CHAR_LENGTH(TRIM(p_context))>64 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:context'; END IF;
IF p_session IS NULL OR CHAR_LENGTH(p_session) NOT BETWEEN 32 AND 128 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unauthenticated'; END IF;
SELECT AccountID,ChangeSource INTO v_account,v_source FROM AppSession
WHERE TokenHash=SHA2(p_session,256) AND ClosedAt IS NULL AND ExpiresAt>o_now
  AND SystemUser=SUBSTRING_INDEX(SESSION_USER(),'@',1);
IF v_account IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unauthenticated'; END IF;
-- Accounts are locked in AccountID order so deactivation and protected writes serialize without deadlocks.
IF p_lock_first IS NOT NULL AND p_lock_first<v_account THEN
 SELECT AccountID INTO v_id FROM UserAccount WHERE AccountID=p_lock_first FOR UPDATE;
END IF;
SELECT RoleCode,IsActive INTO o_role,v_active FROM UserAccount WHERE AccountID=v_account FOR UPDATE;
IF v_active<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unauthenticated'; END IF;
-- From here on a rejection is attributed to this person.
SET @audit_actor=v_account;
IF NOT EXISTS(SELECT 1 FROM RoleEntitlement WHERE RoleCode=o_role AND AssetType='PROCEDURE' AND AssetName=p_operation) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forbidden';
END IF;
SET o_actor=v_account;
SET @audit_source=v_source,@audit_context=TRIM(p_context);
END$$

-- Validates a JSON object of form inputs against the FormField rows of one form: unknown fields,
-- required fields, maximum lengths, numeric formats and ranges, e-mail shape, and lookup values.
-- The browser and the application apply the same rows, so a rule is written once.
-- JSON functions return utf8mb4_bin text, so extracted values are given the database collation
-- before they meet literals or columns.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_validate_form(IN p_form VARCHAR(40), IN p_inputs JSON)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
main: BEGIN
DECLARE v_done BOOLEAN DEFAULT FALSE;
DECLARE v_field VARCHAR(40); DECLARE v_type VARCHAR(16); DECLARE v_indicator VARCHAR(40);
DECLARE v_required BOOLEAN; DECLARE v_max INT; DECLARE v_min_value DECIMAL(14,2); DECLARE v_max_value DECIMAL(14,2);
DECLARE v_show_field VARCHAR(40); DECLARE v_show_value VARCHAR(30);
DECLARE v_raw JSON; DECLARE v_value TEXT; DECLARE v_other TEXT; DECLARE v_domain VARCHAR(100);
DECLARE v_error VARCHAR(128); DECLARE v_keys JSON; DECLARE v_key TEXT; DECLARE v_i INT DEFAULT 0;
DECLARE cur_fields CURSOR FOR
 SELECT FieldName,InputType,IndicatorName,IsRequired,MaxLength,MinimumValue,MaximumValue,ShowWhenField,ShowWhenValue
 FROM FormField WHERE FormCode=p_form AND IsActive=1 AND IsReadOnly=0 ORDER BY DisplayOrder,FieldName;
DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=TRUE;
IF p_inputs IS NULL OR JSON_TYPE(p_inputs) COLLATE utf8mb4_0900_bin<>'OBJECT' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:inputs'; END IF;
-- Fail closed: every submitted key must be an active, editable field of this form.
SET v_keys=JSON_KEYS(p_inputs);
WHILE v_i<JSON_LENGTH(v_keys) DO
 SET v_key=JSON_UNQUOTE(JSON_EXTRACT(v_keys,CONCAT('$[',v_i,']'))) COLLATE utf8mb4_0900_bin;
 IF p_form IS NULL OR NOT EXISTS(SELECT 1 FROM FormField WHERE FormCode=p_form AND FieldName=v_key AND IsActive=1 AND IsReadOnly=0) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:unknown_field';
 END IF;
 SET v_i=v_i+1;
END WHILE;
IF p_form IS NULL THEN LEAVE main; END IF;
OPEN cur_fields;
read_fields: LOOP
 FETCH cur_fields INTO v_field,v_type,v_indicator,v_required,v_max,v_min_value,v_max_value,v_show_field,v_show_value;
 IF v_done THEN LEAVE read_fields; END IF;
 SET v_error=CONCAT('invalid:',v_field);
 IF v_show_field IS NOT NULL THEN
  SET v_raw=JSON_EXTRACT(p_inputs,CONCAT('$.',v_show_field));
  SET v_other=IF(v_raw IS NULL OR JSON_TYPE(v_raw) COLLATE utf8mb4_0900_bin='NULL',NULL,TRIM(JSON_UNQUOTE(v_raw) COLLATE utf8mb4_0900_bin));
  IF NOT (v_other <=> v_show_value) THEN ITERATE read_fields; END IF;
 END IF;
 SET v_raw=JSON_EXTRACT(p_inputs,CONCAT('$.',v_field));
 IF v_raw IS NOT NULL AND JSON_TYPE(v_raw) COLLATE utf8mb4_0900_bin IN ('OBJECT','ARRAY') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 SET v_value=IF(v_raw IS NULL OR JSON_TYPE(v_raw) COLLATE utf8mb4_0900_bin='NULL',NULL,NULLIF(TRIM(JSON_UNQUOTE(v_raw) COLLATE utf8mb4_0900_bin),''));
 IF v_value IS NULL THEN
  IF v_required THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
  ITERATE read_fields;
 END IF;
 IF v_max IS NOT NULL AND CHAR_LENGTH(v_value)>v_max THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 IF v_type='INTEGER' AND NOT REGEXP_LIKE(v_value,'^-?[0-9]{1,10}$','c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 IF v_type='MONEY' AND NOT REGEXP_LIKE(v_value,'^[0-9]{1,8}([.][0-9]{1,2})?$','c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 IF v_type IN ('INTEGER','MONEY') AND ((v_min_value IS NOT NULL AND CAST(v_value AS DECIMAL(20,2))<v_min_value) OR (v_max_value IS NOT NULL AND CAST(v_value AS DECIMAL(20,2))>v_max_value)) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error;
 END IF;
 IF v_type='EMAIL' AND NOT REGEXP_LIKE(v_value,'^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$','c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 IF v_type='SELECT' THEN
  SET v_domain=v_indicator;
  IF LOCATE('{',v_domain)>0 THEN
   SET v_other=SUBSTRING_INDEX(SUBSTRING_INDEX(v_domain,'{',-1),'}',1);
   SET v_raw=JSON_EXTRACT(p_inputs,CONCAT('$.',v_other));
   SET v_domain=REPLACE(v_domain,CONCAT('{',v_other,'}'),IF(v_raw IS NULL OR JSON_TYPE(v_raw) COLLATE utf8mb4_0900_bin='NULL','',TRIM(JSON_UNQUOTE(v_raw) COLLATE utf8mb4_0900_bin)));
  END IF;
  IF NOT fn_lookup_ok(v_domain,v_value) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=v_error; END IF;
 END IF;
END LOOP;
CLOSE cur_fields;
END$$

-- ---------------------------------------------------------------------------------------------
-- Sessions: the two identities
-- ---------------------------------------------------------------------------------------------

-- Opens a session for an account after the calling system has verified the password.
-- The calling MySQL account (the system identity) is stored with the session, and only that
-- system can use the session later. Returns the expiry time.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_open_session(
IN p_account INT UNSIGNED, IN p_session TEXT, IN p_source VARCHAR(16), IN p_context TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_active BOOLEAN DEFAULT NULL;
DECLARE v_now DATETIME(6) DEFAULT UTC_TIMESTAMP(6);
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_open_session',NULL,p_context,CAST(p_account AS CHAR),v_errno,v_state,v_msg);
 RESIGNAL;
END;
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
IF p_session IS NULL OR CHAR_LENGTH(p_session) NOT BETWEEN 32 AND 128 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:session_token'; END IF;
IF NOT fn_indicator_ok('CHANGE_SOURCE',p_source) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:change_source'; END IF;
SELECT IsActive INTO v_active FROM UserAccount WHERE AccountID=p_account FOR UPDATE;
IF v_active IS NULL OR v_active<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unauthenticated'; END IF;
INSERT INTO AppSession(TokenHash,AccountID,SystemUser,ChangeSource,OpenedAt,ExpiresAt)
VALUES(SHA2(p_session,256),p_account,SUBSTRING_INDEX(SESSION_USER(),'@',1),p_source,v_now,v_now+INTERVAL 8 HOUR);
COMMIT;
SELECT LAST_INSERT_ID() AS SessionID,v_now+INTERVAL 8 HOUR AS ExpiresAt;
END$$

-- Closes a session (sign-out). Closing an already closed session is not an error.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_close_session(IN p_session TEXT)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
UPDATE AppSession SET ClosedAt=UTC_TIMESTAMP(6),CloseReason='SIGNED_OUT'
WHERE TokenHash=SHA2(p_session,256) AND ClosedAt IS NULL AND SystemUser=SUBSTRING_INDEX(SESSION_USER(),'@',1);
SELECT ROW_COUNT() AS ClosedSessions;
END$$

-- Returns the signed-in person for a session, or raises 'unauthenticated'. The application calls
-- this at the start of every request, so sign-out and deactivation take effect immediately.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_session_info(IN p_session TEXT)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_account INT UNSIGNED DEFAULT NULL;
IF p_session IS NOT NULL AND CHAR_LENGTH(p_session) BETWEEN 32 AND 128 THEN
 SELECT s.AccountID INTO v_account FROM AppSession s JOIN UserAccount u ON u.AccountID=s.AccountID
 WHERE s.TokenHash=SHA2(p_session,256) AND s.ClosedAt IS NULL AND s.ExpiresAt>UTC_TIMESTAMP(6)
   AND s.SystemUser=SUBSTRING_INDEX(SESSION_USER(),'@',1) AND u.IsActive=1;
END IF;
IF v_account IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unauthenticated'; END IF;
SELECT u.AccountID,u.LoginName,u.DisplayName,u.RoleCode,r.RoleName,c.CustomerName,s.ExpiresAt
FROM AppSession s JOIN UserAccount u ON u.AccountID=s.AccountID JOIN Role r ON r.RoleCode=u.RoleCode
LEFT JOIN Customer c ON c.CustomerID=u.AccountID
WHERE s.TokenHash=SHA2(p_session,256);
END$$

-- Records a denial the application decided on (a forbidden page, another customer's order,
-- a failed sign-in) in the same RejectedOperation log the procedures use.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_record_denial(
IN p_session TEXT, IN p_context TEXT, IN p_operation VARCHAR(64), IN p_target VARCHAR(100), IN p_code VARCHAR(128)
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_account INT UNSIGNED DEFAULT NULL;
IF p_code IS NULL OR NOT REGEXP_LIKE(p_code,'^(unauthenticated|forbidden|not_found|invalid)(:[a-z_]{1,60})?$','c') THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:denial_code';
END IF;
IF p_operation IS NULL OR NOT REGEXP_LIKE(p_operation,'^[A-Za-z0-9_./:-]{1,64}$','c') THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:operation';
END IF;
IF p_session IS NOT NULL AND CHAR_LENGTH(p_session) BETWEEN 32 AND 128 THEN
 SELECT AccountID INTO v_account FROM AppSession
 WHERE TokenHash=SHA2(p_session,256) AND ClosedAt IS NULL AND SystemUser=SUBSTRING_INDEX(SESSION_USER(),'@',1);
END IF;
CALL sp_log_rejection(p_operation,v_account,p_context,p_target,1644,'45000',p_code);
SELECT 1 AS Recorded;
END$$

-- ---------------------------------------------------------------------------------------------
-- Accounts
-- ---------------------------------------------------------------------------------------------

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_create_account(
IN p_session TEXT, IN p_context TEXT, IN p_login TEXT, IN p_name TEXT, IN p_email TEXT, IN p_hash TEXT, IN p_role VARCHAR(16), IN p_customer_name TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_id INT UNSIGNED;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_create_account',@audit_actor,p_context,LEFT(p_login,100),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_create_account',NULL,v_actor,v_role,v_now);
SET p_login = TRIM(p_login);
IF p_login IS NULL OR CHAR_LENGTH(p_login)=0 OR CHAR_LENGTH(p_login) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:login'; END IF;
SET p_name = TRIM(p_name);
IF p_name IS NULL OR CHAR_LENGTH(p_name)=0 OR CHAR_LENGTH(p_name) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:name'; END IF;
SET p_email = TRIM(p_email);
IF p_email IS NULL OR CHAR_LENGTH(p_email)=0 OR CHAR_LENGTH(p_email) > 254 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:email'; END IF;
SET p_hash = TRIM(p_hash);
IF p_hash IS NULL OR CHAR_LENGTH(p_hash)=0 OR CHAR_LENGTH(p_hash) > 255 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:hash'; END IF;
SET p_customer_name = NULLIF(TRIM(p_customer_name),'');
IF CHAR_LENGTH(p_customer_name) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:customer_name'; END IF;
-- Any role in the Role table is accepted; only the CUSTOMER role carries a customer profile.
IF p_role IS NULL OR NOT EXISTS(SELECT 1 FROM Role WHERE RoleCode=p_role) OR (p_role='CUSTOMER' AND p_customer_name IS NULL) OR (p_role<>'CUSTOMER' AND p_customer_name IS NOT NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:role_profile'; END IF;
INSERT INTO UserAccount(LoginName,DisplayName,ContactEmail,PasswordHash,RoleCode) VALUES(p_login,p_name,p_email,p_hash,p_role);
SET v_id=LAST_INSERT_ID();
IF p_role='CUSTOMER' THEN INSERT INTO Customer VALUES(v_id,p_customer_name); END IF;
COMMIT;
CALL sp_clear_audit_context();
SELECT v_id AS AccountID,NULL AS WarningCode;
END$$

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_update_account(
IN p_session TEXT, IN p_context TEXT, IN p_target INT UNSIGNED, IN p_name TEXT, IN p_email TEXT, IN p_active TEXT, IN p_customer_name TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_id INT UNSIGNED; DECLARE v_target_role VARCHAR(16);
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_update_account',@audit_actor,p_context,CAST(p_target AS CHAR),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_update_account',p_target,v_actor,v_role,v_now);
SET p_name = TRIM(p_name);
IF p_name IS NULL OR CHAR_LENGTH(p_name)=0 OR CHAR_LENGTH(p_name) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:name'; END IF;
SET p_email = TRIM(p_email);
IF p_email IS NULL OR CHAR_LENGTH(p_email)=0 OR CHAR_LENGTH(p_email) > 254 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:email'; END IF;
SET p_customer_name = NULLIF(TRIM(p_customer_name),'');
IF CHAR_LENGTH(p_customer_name) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:customer_name'; END IF;
IF p_active IS NULL OR NOT REGEXP_LIKE(p_active, '^-?[0-9]+$', 'c') OR CHAR_LENGTH(p_active)>11 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:active'; END IF;
IF CAST(p_active AS DECIMAL(20,0)) < 0 OR CAST(p_active AS DECIMAL(20,0)) > 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:active'; END IF;
SET v_id=NULL;
SELECT AccountID,RoleCode INTO v_id,v_target_role FROM UserAccount WHERE AccountID=p_target FOR UPDATE;
IF v_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_found:account'; END IF;
IF (v_target_role='CUSTOMER' AND p_customer_name IS NULL) OR (v_target_role<>'CUSTOMER' AND p_customer_name IS NOT NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:profile'; END IF;
IF v_target_role='CUSTOMER' THEN
 UPDATE Customer SET CustomerName=p_customer_name WHERE CustomerID=p_target;
END IF;
UPDATE UserAccount SET DisplayName=p_name,ContactEmail=p_email,IsActive=CAST(p_active AS UNSIGNED) WHERE AccountID=p_target;
-- Deactivation ends the account's open sessions, including pages that are already open.
IF CAST(p_active AS UNSIGNED)=0 THEN
 UPDATE AppSession SET ClosedAt=v_now,CloseReason='ACCOUNT_DEACTIVATED' WHERE AccountID=p_target AND ClosedAt IS NULL;
END IF;
COMMIT;
CALL sp_clear_audit_context();
SELECT p_target AS AccountID,NULL AS WarningCode;
END$$

-- ---------------------------------------------------------------------------------------------
-- Products and stock
-- ---------------------------------------------------------------------------------------------

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_create_product(
IN p_session TEXT, IN p_context TEXT, IN p_code TEXT, IN p_name TEXT, IN p_category TEXT, IN p_price TEXT, IN p_cost TEXT, IN p_threshold TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_id INT UNSIGNED;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_create_product',@audit_actor,p_context,LEFT(p_code,100),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_create_product',NULL,v_actor,v_role,v_now);
SET p_code = TRIM(p_code);
IF p_code IS NULL OR CHAR_LENGTH(p_code)=0 OR CHAR_LENGTH(p_code) > 40 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:code'; END IF;
SET p_name = TRIM(p_name);
IF p_name IS NULL OR CHAR_LENGTH(p_name)=0 OR CHAR_LENGTH(p_name) > 150 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:name'; END IF;
SET p_category = TRIM(p_category);
IF NOT fn_indicator_ok('PRODUCT_CATEGORY',p_category) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:category'; END IF;
IF p_price IS NULL OR CHAR_LENGTH(p_price)>11 OR NOT REGEXP_LIKE(p_price, '^[0-9]+([.][0-9]{1,2})?$', 'c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:price'; END IF;
IF CAST(p_price AS DECIMAL(12,2)) <= 0 OR CAST(p_price AS DECIMAL(12,2))>99999999.99 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:price'; END IF;
IF p_cost IS NULL OR CHAR_LENGTH(p_cost)>11 OR NOT REGEXP_LIKE(p_cost, '^[0-9]+([.][0-9]{1,2})?$', 'c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:cost'; END IF;
IF CAST(p_cost AS DECIMAL(12,2)) <= 0 OR CAST(p_cost AS DECIMAL(12,2))>99999999.99 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:cost'; END IF;
IF p_threshold IS NULL OR NOT REGEXP_LIKE(p_threshold, '^-?[0-9]+$', 'c') OR CHAR_LENGTH(p_threshold)>11 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:threshold'; END IF;
IF CAST(p_threshold AS DECIMAL(20,0)) < 0 OR CAST(p_threshold AS DECIMAL(20,0)) > 2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:threshold'; END IF;
INSERT INTO Product(ProductCode,ProductName,CategoryCode,CurrentUnitPrice,CurrentUnitCost) VALUES(p_code,p_name,p_category,CAST(p_price AS DECIMAL(10,2)),CAST(p_cost AS DECIMAL(10,2)));
SET v_id=LAST_INSERT_ID();
INSERT INTO Inventory(ProductID,AvailableQuantity,LowStockThreshold) VALUES(v_id,0,CAST(p_threshold AS UNSIGNED));
COMMIT;
CALL sp_clear_audit_context();
SELECT v_id AS ProductID,NULL AS WarningCode;
END$$

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_update_product(
IN p_session TEXT, IN p_context TEXT, IN p_product INT UNSIGNED, IN p_name TEXT, IN p_category TEXT, IN p_price TEXT, IN p_cost TEXT, IN p_threshold TEXT, IN p_active TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_name VARCHAR(150); DECLARE v_category VARCHAR(30); DECLARE v_threshold INT;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_update_product',@audit_actor,p_context,CAST(p_product AS CHAR),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_update_product',NULL,v_actor,v_role,v_now);
SET p_name = TRIM(p_name);
IF p_name IS NULL OR CHAR_LENGTH(p_name)=0 OR CHAR_LENGTH(p_name) > 150 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:name'; END IF;
IF p_price IS NULL OR CHAR_LENGTH(p_price)>11 OR NOT REGEXP_LIKE(p_price, '^[0-9]+([.][0-9]{1,2})?$', 'c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:price'; END IF;
IF CAST(p_price AS DECIMAL(12,2)) <= 0 OR CAST(p_price AS DECIMAL(12,2))>99999999.99 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:price'; END IF;
IF p_cost IS NULL OR CHAR_LENGTH(p_cost)>11 OR NOT REGEXP_LIKE(p_cost, '^[0-9]+([.][0-9]{1,2})?$', 'c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:cost'; END IF;
IF CAST(p_cost AS DECIMAL(12,2)) <= 0 OR CAST(p_cost AS DECIMAL(12,2))>99999999.99 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:cost'; END IF;
IF p_threshold IS NULL OR NOT REGEXP_LIKE(p_threshold, '^-?[0-9]+$', 'c') OR CHAR_LENGTH(p_threshold)>11 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:threshold'; END IF;
IF CAST(p_threshold AS DECIMAL(20,0)) < 0 OR CAST(p_threshold AS DECIMAL(20,0)) > 2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:threshold'; END IF;
IF p_active IS NULL OR NOT REGEXP_LIKE(p_active, '^-?[0-9]+$', 'c') OR CHAR_LENGTH(p_active)>11 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:active'; END IF;
IF CAST(p_active AS DECIMAL(20,0)) < 0 OR CAST(p_active AS DECIMAL(20,0)) > 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:active'; END IF;
SET v_name=NULL;
SELECT ProductName,CategoryCode INTO v_name,v_category FROM Product WHERE ProductID=p_product FOR UPDATE;
IF v_name IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_found:product'; END IF;
SET p_category = TRIM(p_category);
-- A retired category may stay on a product that already has it, but cannot be newly assigned.
IF NOT (BINARY p_category <=> BINARY v_category) AND NOT fn_indicator_ok('PRODUCT_CATEGORY',p_category) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:category'; END IF;
SELECT LowStockThreshold INTO v_threshold FROM Inventory WHERE ProductID=p_product FOR UPDATE;
UPDATE Product SET ProductName=p_name,CategoryCode=p_category,CurrentUnitPrice=CAST(p_price AS DECIMAL(10,2)),CurrentUnitCost=CAST(p_cost AS DECIMAL(10,2)),IsActive=CAST(p_active AS UNSIGNED) WHERE ProductID=p_product;
UPDATE Inventory SET LowStockThreshold=CAST(p_threshold AS UNSIGNED) WHERE ProductID=p_product;
COMMIT;
CALL sp_clear_audit_context();
SELECT p_product AS ProductID,NULL AS WarningCode;
END$$

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_adjust_stock(
IN p_session TEXT, IN p_context TEXT, IN p_product INT UNSIGNED, IN p_delta TEXT, IN p_reason TEXT, IN p_reference TEXT
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
main: BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_adjustment BIGINT UNSIGNED; DECLARE v_id INT UNSIGNED; DECLARE v_old_product INT UNSIGNED;
DECLARE v_old_delta INT; DECLARE v_old_reason VARCHAR(255);
DECLARE v_before BIGINT; DECLARE v_after BIGINT; DECLARE v_threshold INT;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_adjust_stock',@audit_actor,p_context,LEFT(p_reference,100),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_adjust_stock',NULL,v_actor,v_role,v_now);
SET p_reference = TRIM(p_reference);
IF p_reference IS NULL OR CHAR_LENGTH(p_reference)=0 OR CHAR_LENGTH(p_reference) > 64 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:reference'; END IF;
SET p_reason = TRIM(p_reason);
IF p_reason IS NULL OR CHAR_LENGTH(p_reason)=0 OR CHAR_LENGTH(p_reason) > 255 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:reason'; END IF;
IF p_delta IS NULL OR NOT REGEXP_LIKE(p_delta, '^-?[0-9]+$', 'c') OR CHAR_LENGTH(p_delta)>11 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:delta'; END IF;
IF CAST(p_delta AS DECIMAL(20,0)) < -2147483647 OR CAST(p_delta AS DECIMAL(20,0)) > 2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:delta'; END IF;
IF CAST(p_delta AS SIGNED)=0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:zero_adjustment'; END IF;
-- A committed reference from the same staff account returns the original result unchanged.
SET v_adjustment=NULL;
SELECT AdjustmentID,ProductID,QuantityChange,BeforeQuantity,AfterQuantity,Reason
INTO v_adjustment,v_old_product,v_old_delta,v_before,v_after,v_old_reason
FROM StockAdjustment WHERE ActorAccountID=v_actor AND AdjustmentReference=p_reference FOR SHARE;
IF v_adjustment IS NOT NULL THEN
 IF NOT (v_old_product <=> p_product) OR BINARY v_old_reason<>BINARY p_reason OR v_old_delta<>CAST(p_delta AS SIGNED) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:reference'; END IF;
 COMMIT;
 CALL sp_clear_audit_context();
 SELECT v_before AS BeforeQuantity,v_after AS AfterQuantity,1 AS Replayed,v_adjustment AS AdjustmentID,'warning:replayed' AS WarningCode;
 LEAVE main;
END IF;
SET v_id=NULL;
SELECT ProductID INTO v_id FROM Product WHERE ProductID=p_product FOR UPDATE;
IF v_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_found:product'; END IF;
SELECT AvailableQuantity,LowStockThreshold INTO v_before,v_threshold FROM Inventory WHERE ProductID=p_product FOR UPDATE;
SET v_after=v_before+CAST(p_delta AS SIGNED);
IF v_after<0 OR v_after>2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:stock_range'; END IF;
SET @audit_reason=LEFT(CONCAT('Stock adjustment ',p_reference,': ',p_reason),255);
UPDATE Inventory SET AvailableQuantity=v_after WHERE ProductID=p_product;
INSERT INTO StockAdjustment(ProductID,ActorAccountID,AdjustmentReference,QuantityChange,BeforeQuantity,AfterQuantity,Reason,AdjustedAt,ContextReference)
VALUES(p_product,v_actor,p_reference,CAST(p_delta AS SIGNED),v_before,v_after,p_reason,v_now,TRIM(p_context));
SET v_adjustment=LAST_INSERT_ID();
COMMIT;
CALL sp_clear_audit_context();
SELECT v_before AS BeforeQuantity,v_after AS AfterQuantity,0 AS Replayed,v_adjustment AS AdjustmentID,IF(v_after<=v_threshold,'warning:low_stock',NULL) AS WarningCode;
END$$

-- ---------------------------------------------------------------------------------------------
-- Orders
-- ---------------------------------------------------------------------------------------------

CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_place_order(
IN p_session TEXT, IN p_context TEXT, IN p_reference TEXT, IN p_recipient TEXT, IN p_street TEXT, IN p_city TEXT, IN p_region TEXT, IN p_postal TEXT, IN p_country TEXT, IN p_lines JSON
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
main: BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_order INT UNSIGNED; DECLARE v_i INT; DECLARE v_distinct INT;
DECLARE v_matches INT; DECLARE v_line_matches INT; DECLARE v_count INT;
DECLARE v_item JSON; DECLARE v_product_text TEXT; DECLARE v_qty_text TEXT;
DECLARE v_line INT UNSIGNED; DECLARE v_product INT UNSIGNED; DECLARE v_qty INT;
DECLARE v_price DECIMAL(10,2); DECLARE v_cost DECIMAL(10,2); DECLARE v_stock INT; DECLARE v_threshold INT;
DECLARE v_product_active BOOLEAN; DECLARE v_value DECIMAL(32,2); DECLARE v_low_stock INT DEFAULT 0;
DECLARE v_done BOOLEAN DEFAULT FALSE;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE cur_lines CURSOR FOR SELECT LineNumber,ProductID,Quantity FROM JSON_TABLE(p_lines,'$[*]' COLUMNS (LineNumber FOR ORDINALITY, ProductID INT UNSIGNED PATH '$.product_id' ERROR ON ERROR, Quantity INT PATH '$.quantity' ERROR ON ERROR)) j ORDER BY ProductID;
DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=TRUE;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_place_order',@audit_actor,p_context,LEFT(p_reference,100),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_place_order',NULL,v_actor,v_role,v_now);
IF NOT EXISTS(SELECT 1 FROM Customer WHERE CustomerID=v_actor) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forbidden:no_customer_profile'; END IF;
SET p_reference = TRIM(p_reference);
IF p_reference IS NULL OR CHAR_LENGTH(p_reference)=0 OR CHAR_LENGTH(p_reference) > 64 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:reference'; END IF;
SET p_recipient = TRIM(p_recipient);
IF p_recipient IS NULL OR CHAR_LENGTH(p_recipient)=0 OR CHAR_LENGTH(p_recipient) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:recipient'; END IF;
SET p_street = TRIM(p_street);
IF p_street IS NULL OR CHAR_LENGTH(p_street)=0 OR CHAR_LENGTH(p_street) > 255 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:street'; END IF;
SET p_city = TRIM(p_city);
IF p_city IS NULL OR CHAR_LENGTH(p_city)=0 OR CHAR_LENGTH(p_city) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:city'; END IF;
SET p_postal = TRIM(p_postal);
IF p_postal IS NULL OR CHAR_LENGTH(p_postal)=0 OR CHAR_LENGTH(p_postal) > 20 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:postal'; END IF;
-- Country is a COUNTRY indicator code. When that country has a REGION_<country> domain, the region
-- is required and must be one of its codes; otherwise the region is optional free text.
SET p_country = TRIM(p_country);
IF NOT fn_indicator_ok('COUNTRY',p_country) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:country'; END IF;
SET p_region = NULLIF(TRIM(p_region),'');
IF fn_indicator_domain_exists(CONCAT('REGION_',p_country)) THEN
 IF NOT fn_indicator_ok(CONCAT('REGION_',p_country),p_region) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:region'; END IF;
ELSEIF CHAR_LENGTH(p_region) > 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:region';
END IF;
IF p_lines IS NULL OR JSON_TYPE(p_lines) COLLATE utf8mb4_0900_bin<>'ARRAY' OR JSON_LENGTH(p_lines)=0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:lines'; END IF;
SET v_i=0;
WHILE v_i<JSON_LENGTH(p_lines) DO
 SET v_item=JSON_EXTRACT(p_lines,CONCAT('$[',v_i,']'));
 IF JSON_TYPE(v_item) COLLATE utf8mb4_0900_bin<>'OBJECT' OR JSON_LENGTH(v_item)<>2 OR COALESCE(JSON_TYPE(JSON_EXTRACT(v_item,'$.product_id')) COLLATE utf8mb4_0900_bin,'NULL')<>'INTEGER' OR COALESCE(JSON_TYPE(JSON_EXTRACT(v_item,'$.quantity')) COLLATE utf8mb4_0900_bin,'NULL')<>'INTEGER' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:line'; END IF;
 SET v_product_text=JSON_UNQUOTE(JSON_EXTRACT(v_item,'$.product_id'));
 SET v_qty_text=JSON_UNQUOTE(JSON_EXTRACT(v_item,'$.quantity'));
 IF CAST(v_product_text AS DECIMAL(65,0))<1 OR CAST(v_product_text AS DECIMAL(65,0))>4294967295 OR CAST(v_qty_text AS DECIMAL(65,0))<1 OR CAST(v_qty_text AS DECIMAL(65,0))>2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:line_range'; END IF;
 SET v_i=v_i+1;
END WHILE;
SELECT COUNT(DISTINCT ProductID) INTO v_distinct FROM JSON_TABLE(p_lines,'$[*]' COLUMNS (LineNumber FOR ORDINALITY, ProductID INT UNSIGNED PATH '$.product_id' ERROR ON ERROR, Quantity INT PATH '$.quantity' ERROR ON ERROR)) j;
IF v_distinct<>JSON_LENGTH(p_lines) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:duplicate_product'; END IF;
-- A committed submission reference with the same content returns the original acceptance.
SET v_order=NULL;
SELECT OrderID INTO v_order FROM OrderHeader WHERE CustomerID=v_actor AND SubmissionReference=p_reference FOR UPDATE;
IF v_order IS NOT NULL THEN
 SELECT COUNT(*) INTO v_matches FROM OrderHeader WHERE OrderID=v_order AND (RecipientName <=> p_recipient) AND (StreetAddress <=> p_street) AND (City <=> p_city) AND (Region <=> p_region) AND (PostalCode <=> p_postal) AND (Country <=> p_country);
 SELECT COUNT(*) INTO v_line_matches FROM OrderLine l JOIN JSON_TABLE(p_lines,'$[*]' COLUMNS (LineNumber FOR ORDINALITY, ProductID INT UNSIGNED PATH '$.product_id' ERROR ON ERROR, Quantity INT PATH '$.quantity' ERROR ON ERROR)) j
 ON l.ProductID=j.ProductID AND l.Quantity=j.Quantity WHERE l.OrderID=v_order;
 SELECT COUNT(*),SUM(Quantity*AcceptedUnitPrice) INTO v_count,v_value FROM OrderLine WHERE OrderID=v_order;
 IF v_matches<>1 OR v_line_matches<>JSON_LENGTH(p_lines) OR v_count<>JSON_LENGTH(p_lines) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:reference'; END IF;
 COMMIT;
 CALL sp_clear_audit_context();
 SELECT v_order AS OrderID,v_value AS OrderValue,'PENDING' AS InitialStatus,1 AS Replayed,'warning:replayed' AS WarningCode;
 LEAVE main;
END IF;
SET @audit_reason='Order submitted';
INSERT INTO OrderHeader(CustomerID,SubmissionReference,SubmittedAt,RecipientName,StreetAddress,City,Region,PostalCode,Country)
VALUES(v_actor,p_reference,v_now,p_recipient,p_street,p_city,p_region,p_postal,p_country);
SET v_order=LAST_INSERT_ID();
SET v_done=FALSE;
OPEN cur_lines;
read_lines: LOOP
 FETCH cur_lines INTO v_line,v_product,v_qty;
 IF v_done THEN LEAVE read_lines; END IF;
 SET v_price=NULL;
 BEGIN
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_price=NULL;
  SELECT CurrentUnitPrice,CurrentUnitCost,IsActive INTO v_price,v_cost,v_product_active FROM Product WHERE ProductID=v_product FOR UPDATE;
 END;
 IF v_price IS NULL OR v_product_active<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:inactive_or_missing_product'; END IF;
 SELECT AvailableQuantity,LowStockThreshold INTO v_stock,v_threshold FROM Inventory WHERE ProductID=v_product FOR UPDATE;
 IF v_stock<v_qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:insufficient_stock'; END IF;
 SET @audit_reason='Order submitted';
 INSERT INTO OrderLine VALUES(v_order,v_line,v_product,v_qty,v_price,v_cost);
 SET @audit_reason=CONCAT('Stock deducted for order ',v_order);
 UPDATE Inventory SET AvailableQuantity=AvailableQuantity-v_qty WHERE ProductID=v_product;
 IF v_stock-v_qty<=v_threshold THEN SET v_low_stock=v_low_stock+1; END IF;
END LOOP;
CLOSE cur_lines;
SELECT SUM(Quantity*AcceptedUnitPrice) INTO v_value FROM OrderLine WHERE OrderID=v_order;
COMMIT;
CALL sp_clear_audit_context();
SELECT v_order AS OrderID,v_value AS OrderValue,'PENDING' AS InitialStatus,0 AS Replayed,IF(v_low_stock>0,'warning:low_stock',NULL) AS WarningCode;
END$$

-- The single choke point for every order status change. It locks the order, looks up the
-- requested action for the order's current status and the caller's role in WorkflowTransition,
-- validates the inputs against the action's form, performs the action's side effects, and checks
-- the order ended in the transition's target status. An action that exists in the table but has
-- no side effects below is a pure status step, so a new step can be added with data alone.
CREATE DEFINER='{{DEFINER}}'@'localhost' PROCEDURE sp_order_action(
IN p_session TEXT, IN p_context TEXT, IN p_order INT UNSIGNED, IN p_action TEXT, IN p_inputs JSON
)
SQL SECURITY DEFINER
COMMENT 'Release {{VERSION_TAG}}'
BEGIN
DECLARE v_actor INT UNSIGNED; DECLARE v_role VARCHAR(16); DECLARE v_now DATETIME(6);
DECLARE v_status VARCHAR(16); DECLARE v_customer INT UNSIGNED; DECLARE v_submitted DATETIME(6);
DECLARE v_to VARCHAR(16); DECLARE v_form VARCHAR(40); DECLARE v_final VARCHAR(16);
DECLARE v_carrier TEXT; DECLARE v_tracking TEXT; DECLARE v_reason TEXT;
DECLARE v_old_carrier VARCHAR(80); DECLARE v_old_tracking VARCHAR(100); DECLARE v_dispatched DATETIME(6);
DECLARE v_status_since DATETIME(6); DECLARE v_product INT UNSIGNED; DECLARE v_qty INT; DECLARE v_stock INT; DECLARE v_id INT UNSIGNED;
DECLARE v_done BOOLEAN DEFAULT FALSE;
DECLARE v_state CHAR(5); DECLARE v_errno INT; DECLARE v_msg TEXT;
DECLARE cur_lines CURSOR FOR SELECT ProductID,Quantity FROM OrderLine WHERE OrderID=p_order ORDER BY ProductID;
DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=TRUE;
DECLARE EXIT HANDLER FOR SQLEXCEPTION
BEGIN
 GET DIAGNOSTICS CONDITION 1 v_state=RETURNED_SQLSTATE, v_errno=MYSQL_ERRNO, v_msg=MESSAGE_TEXT;
 ROLLBACK;
 CALL sp_log_rejection('sp_order_action',@audit_actor,p_context,LEFT(CONCAT(COALESCE(p_order,''),':',COALESCE(p_action,'')),100),v_errno,v_state,v_msg);
 CALL sp_clear_audit_context();
 RESIGNAL;
END;
CALL sp_clear_audit_context();
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
CALL sp_begin_operation(p_session,p_context,'sp_order_action',NULL,v_actor,v_role,v_now);
SET p_action=TRIM(p_action);
IF p_action IS NULL OR NOT REGEXP_LIKE(p_action,'^[A-Z][A-Z_]{0,29}$','c') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:action'; END IF;
IF p_inputs IS NULL THEN SET p_inputs=JSON_OBJECT(); END IF;
SET v_status=NULL;
SELECT StatusCode,CustomerID,SubmittedAt INTO v_status,v_customer,v_submitted FROM OrderHeader WHERE OrderID=p_order FOR UPDATE;
IF v_status IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_found:order'; END IF;
-- Row-level rule: an account with a customer profile may act only on its own orders. Another
-- customer's order is reported as not found, so order numbers cannot be probed.
IF EXISTS(SELECT 1 FROM Customer WHERE CustomerID=v_actor) AND v_customer<>v_actor THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_found:order'; END IF;
SET v_to=NULL;
SELECT ToStatus,FormCode INTO v_to,v_form FROM WorkflowTransition
WHERE WorkflowName='ORDER' AND FromStatus=v_status AND ActionCode=p_action AND RoleCode=v_role AND IsActive=1;
IF v_to IS NULL THEN
 IF EXISTS(SELECT 1 FROM WorkflowTransition WHERE WorkflowName='ORDER' AND FromStatus=v_status AND ActionCode=p_action AND IsActive=1) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forbidden:transition';
 END IF;
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:status';
END IF;
CALL sp_validate_form(v_form,p_inputs);
SET v_carrier=NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(p_inputs,'$.carrier')) COLLATE utf8mb4_0900_bin),'');
SET v_tracking=NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(p_inputs,'$.tracking_number')) COLLATE utf8mb4_0900_bin),'');
SET v_reason=NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(p_inputs,'$.reason')) COLLATE utf8mb4_0900_bin),'');
-- A reason entered on any action is stored with every history row the action writes.
SET @audit_reason=LEFT(v_reason,255);
IF p_action='DISPATCH' THEN
 IF NOT fn_indicator_ok('CARRIER',v_carrier) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:carrier'; END IF;
 IF v_tracking IS NULL OR CHAR_LENGTH(v_tracking)>100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:tracking_number'; END IF;
 IF EXISTS(SELECT 1 FROM Shipment WHERE OrderID=p_order) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:status'; END IF;
 -- Dispatch cannot precede acceptance or the moment the order reached its current status.
 SELECT MAX(ValidFrom) INTO v_status_since FROM OrderHeaderHistory WHERE OrderID=p_order AND ValidTo IS NULL;
 IF v_now<v_submitted OR v_now<COALESCE(v_status_since,v_submitted) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:dispatch_time'; END IF;
 -- trg_shipment_after_insert moves the order to SHIPPED in the same transaction.
 INSERT INTO Shipment VALUES(p_order,v_carrier,v_tracking,v_now);
ELSEIF p_action='CANCEL' THEN
 IF v_reason IS NULL OR CHAR_LENGTH(v_reason)>255 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:reason'; END IF;
 IF EXISTS(SELECT 1 FROM Shipment WHERE OrderID=p_order) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:status'; END IF;
 -- Restore every ordered quantity once, locking Product before Inventory in ProductID order.
 SET v_done=FALSE;
 OPEN cur_lines;
 read_lines: LOOP
  FETCH cur_lines INTO v_product,v_qty;
  IF v_done THEN LEAVE read_lines; END IF;
  SELECT ProductID INTO v_id FROM Product WHERE ProductID=v_product FOR UPDATE;
  SELECT AvailableQuantity INTO v_stock FROM Inventory WHERE ProductID=v_product FOR UPDATE;
  IF CAST(v_stock AS SIGNED)+v_qty>2147483647 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:stock_range'; END IF;
  UPDATE Inventory SET AvailableQuantity=AvailableQuantity+v_qty WHERE ProductID=v_product;
 END LOOP;
 CLOSE cur_lines;
 UPDATE OrderHeader SET StatusCode=v_to,CancellationReason=v_reason,CancelledAt=v_now WHERE OrderID=p_order;
ELSEIF p_action='CORRECT_TRACKING' THEN
 IF NOT fn_indicator_ok('CARRIER',v_carrier) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:carrier'; END IF;
 IF v_tracking IS NULL OR CHAR_LENGTH(v_tracking)>100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:tracking_number'; END IF;
 IF v_reason IS NULL OR CHAR_LENGTH(v_reason)>255 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:reason'; END IF;
 SET v_dispatched=NULL;
 SELECT Carrier,TrackingNumber,DispatchedAt INTO v_old_carrier,v_old_tracking,v_dispatched FROM Shipment WHERE OrderID=p_order FOR UPDATE;
 IF v_dispatched IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:status'; END IF;
 IF BINARY v_old_carrier=BINARY v_carrier AND BINARY v_old_tracking=BINARY v_tracking THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid:unchanged_tracking'; END IF;
 UPDATE Shipment SET Carrier=v_carrier,TrackingNumber=v_tracking WHERE OrderID=p_order;
ELSEIF v_to<>v_status THEN
 UPDATE OrderHeader SET StatusCode=v_to WHERE OrderID=p_order;
END IF;
SELECT StatusCode INTO v_final FROM OrderHeader WHERE OrderID=p_order;
IF v_final<>v_to THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflict:transition_result'; END IF;
COMMIT;
CALL sp_clear_audit_context();
SELECT p_order AS OrderID,v_status AS PreviousStatus,v_final AS StatusCode,p_action AS ActionCode,NULL AS WarningCode;
END$$

DELIMITER ;
