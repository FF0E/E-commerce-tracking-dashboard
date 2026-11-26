CREATE TABLE UserAccount (
  AccountID INT UNSIGNED NOT NULL AUTO_INCREMENT,
  LoginName VARCHAR(100) COLLATE utf8mb4_0900_as_ci NOT NULL,
  DisplayName VARCHAR(100) NOT NULL,
  ContactEmail VARCHAR(254) NOT NULL,
  PasswordHash VARCHAR(255) NOT NULL,
  RoleCode VARCHAR(16) NOT NULL,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (AccountID),
  UNIQUE KEY uq_useraccount_loginname (LoginName),
  CONSTRAINT fk_useraccount_rolecode FOREIGN KEY (RoleCode) REFERENCES Role (RoleCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_useraccount_01 CHECK (IsActive IN (0,1)),
  CONSTRAINT ck_useraccount_02 CHECK (CHAR_LENGTH(TRIM(LoginName)) > 0 AND OCTET_LENGTH(LoginName) = OCTET_LENGTH(TRIM(LoginName))),
  CONSTRAINT ck_useraccount_03 CHECK (CHAR_LENGTH(TRIM(DisplayName)) > 0 AND OCTET_LENGTH(DisplayName) = OCTET_LENGTH(TRIM(DisplayName))),
  CONSTRAINT ck_useraccount_04 CHECK (CHAR_LENGTH(TRIM(ContactEmail)) > 0 AND OCTET_LENGTH(ContactEmail) = OCTET_LENGTH(TRIM(ContactEmail))),
  CONSTRAINT ck_useraccount_05 CHECK (CHAR_LENGTH(TRIM(PasswordHash)) > 0 AND OCTET_LENGTH(PasswordHash) = OCTET_LENGTH(TRIM(PasswordHash))),
  CONSTRAINT ck_useraccount_06 CHECK (CHAR_LENGTH(TRIM(RoleCode)) > 0 AND OCTET_LENGTH(RoleCode) = OCTET_LENGTH(TRIM(RoleCode)))
) ENGINE=InnoDB;

CREATE TABLE Customer (
  CustomerID INT UNSIGNED NOT NULL,
  CustomerName VARCHAR(100) NOT NULL,
  PRIMARY KEY (CustomerID),
  CONSTRAINT fk_customer_customerid FOREIGN KEY (CustomerID) REFERENCES UserAccount (AccountID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_customer_01 CHECK (CHAR_LENGTH(TRIM(CustomerName)) > 0 AND OCTET_LENGTH(CustomerName) = OCTET_LENGTH(TRIM(CustomerName)))
) ENGINE=InnoDB;

-- CategoryCode belongs to the PRODUCT_CATEGORY indicator. CurrentUnitCost is what the product
-- costs us today; it is copied onto each order line at acceptance so profit can be reported.
CREATE TABLE Product (
  ProductID INT UNSIGNED NOT NULL AUTO_INCREMENT,
  ProductCode VARCHAR(40) COLLATE utf8mb4_0900_as_ci NOT NULL,
  ProductName VARCHAR(150) NOT NULL,
  CategoryCode VARCHAR(30) NOT NULL,
  CurrentUnitPrice DECIMAL(10,2) NOT NULL,
  CurrentUnitCost DECIMAL(10,2) NOT NULL,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (ProductID),
  UNIQUE KEY uq_product_productcode (ProductCode),
  KEY ix_product_category (CategoryCode, ProductCode),
  CONSTRAINT ck_product_01 CHECK (IsActive IN (0,1)),
  CONSTRAINT ck_product_02 CHECK (CurrentUnitPrice > 0),
  CONSTRAINT ck_product_03 CHECK (CHAR_LENGTH(TRIM(ProductCode)) > 0 AND OCTET_LENGTH(ProductCode) = OCTET_LENGTH(TRIM(ProductCode))),
  CONSTRAINT ck_product_04 CHECK (CHAR_LENGTH(TRIM(ProductName)) > 0 AND OCTET_LENGTH(ProductName) = OCTET_LENGTH(TRIM(ProductName))),
  CONSTRAINT ck_product_05 CHECK (CurrentUnitCost > 0),
  CONSTRAINT ck_product_06 CHECK (CHAR_LENGTH(TRIM(CategoryCode)) > 0 AND OCTET_LENGTH(CategoryCode) = OCTET_LENGTH(TRIM(CategoryCode)))
) ENGINE=InnoDB;

CREATE TABLE Inventory (
  ProductID INT UNSIGNED NOT NULL,
  AvailableQuantity INT NOT NULL DEFAULT 0,
  LowStockThreshold INT NOT NULL,
  PRIMARY KEY (ProductID),
  CONSTRAINT fk_inventory_productid FOREIGN KEY (ProductID) REFERENCES Product (ProductID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_inventory_01 CHECK (AvailableQuantity >= 0),
  CONSTRAINT ck_inventory_02 CHECK (LowStockThreshold >= 0)
) ENGINE=InnoDB;

-- A session the database issues after the application has verified a password.
-- Procedures resolve the acting person from this table instead of trusting an actor ID.
-- Only a SHA-256 hash of the token is stored; the raw token stays with the application.
-- SystemUser is the MySQL account that opened the session; only that system can use it.
CREATE TABLE AppSession (
  SessionID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  TokenHash CHAR(64) NOT NULL,
  AccountID INT UNSIGNED NOT NULL,
  SystemUser VARCHAR(32) NOT NULL,
  ChangeSource VARCHAR(16) NOT NULL,
  OpenedAt DATETIME(6) NOT NULL,
  ExpiresAt DATETIME(6) NOT NULL,
  ClosedAt DATETIME(6) NULL DEFAULT NULL,
  CloseReason VARCHAR(32) NULL DEFAULT NULL,
  PRIMARY KEY (SessionID),
  UNIQUE KEY uq_appsession_tokenhash (TokenHash),
  KEY ix_appsession_account (AccountID, ClosedAt),
  CONSTRAINT fk_appsession_accountid FOREIGN KEY (AccountID) REFERENCES UserAccount (AccountID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_appsession_01 CHECK (REGEXP_LIKE(TokenHash, '^[0-9a-f]{64}$', 'c')),
  CONSTRAINT ck_appsession_02 CHECK (ExpiresAt > OpenedAt),
  CONSTRAINT ck_appsession_03 CHECK ((ClosedAt IS NULL AND CloseReason IS NULL) OR (ClosedAt IS NOT NULL AND ClosedAt >= OpenedAt AND CloseReason IS NOT NULL))
) ENGINE=InnoDB;
