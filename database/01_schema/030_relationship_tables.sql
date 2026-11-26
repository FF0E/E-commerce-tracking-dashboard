-- Region holds a region code from the REGION_<Country> indicator (a US state for Country 'US').
-- Country holds a code from the COUNTRY indicator.
CREATE TABLE OrderHeader (
  OrderID INT UNSIGNED NOT NULL AUTO_INCREMENT,
  CustomerID INT UNSIGNED NOT NULL,
  SubmissionReference VARCHAR(64) NOT NULL,
  SubmittedAt DATETIME(6) NOT NULL,
  StatusCode VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  RecipientName VARCHAR(100) NOT NULL,
  StreetAddress VARCHAR(255) NOT NULL,
  City VARCHAR(100) NOT NULL,
  Region VARCHAR(100) NULL DEFAULT NULL,
  PostalCode VARCHAR(20) NOT NULL,
  Country VARCHAR(100) NOT NULL,
  CancellationReason VARCHAR(255) NULL DEFAULT NULL,
  CancelledAt DATETIME(6) NULL DEFAULT NULL,
  PRIMARY KEY (OrderID),
  UNIQUE KEY uq_orderheader_submissionreference (CustomerID, SubmissionReference),
  CONSTRAINT fk_orderheader_customerid FOREIGN KEY (CustomerID) REFERENCES Customer (CustomerID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT fk_orderheader_statuscode FOREIGN KEY (StatusCode) REFERENCES OrderStatus (StatusCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  KEY ix_order_customer_time (CustomerID, SubmittedAt, OrderID),
  KEY ix_order_status_time (StatusCode, SubmittedAt, OrderID),
  KEY ix_order_time (SubmittedAt, OrderID),
  CONSTRAINT ck_orderheader_01 CHECK ((StatusCode = 'CANCELLED' AND CancellationReason IS NOT NULL AND CHAR_LENGTH(TRIM(CancellationReason)) > 0 AND CancelledAt IS NOT NULL AND CancelledAt >= SubmittedAt) OR (StatusCode <> 'CANCELLED' AND CancellationReason IS NULL AND CancelledAt IS NULL)),
  CONSTRAINT ck_orderheader_02 CHECK (CHAR_LENGTH(TRIM(SubmissionReference)) > 0 AND OCTET_LENGTH(SubmissionReference) = OCTET_LENGTH(TRIM(SubmissionReference))),
  CONSTRAINT ck_orderheader_03 CHECK (CHAR_LENGTH(TRIM(StatusCode)) > 0 AND OCTET_LENGTH(StatusCode) = OCTET_LENGTH(TRIM(StatusCode))),
  CONSTRAINT ck_orderheader_04 CHECK (CHAR_LENGTH(TRIM(RecipientName)) > 0 AND OCTET_LENGTH(RecipientName) = OCTET_LENGTH(TRIM(RecipientName))),
  CONSTRAINT ck_orderheader_05 CHECK (CHAR_LENGTH(TRIM(StreetAddress)) > 0 AND OCTET_LENGTH(StreetAddress) = OCTET_LENGTH(TRIM(StreetAddress))),
  CONSTRAINT ck_orderheader_06 CHECK (CHAR_LENGTH(TRIM(City)) > 0 AND OCTET_LENGTH(City) = OCTET_LENGTH(TRIM(City))),
  CONSTRAINT ck_orderheader_07 CHECK (Region IS NULL OR (CHAR_LENGTH(TRIM(Region)) > 0 AND OCTET_LENGTH(Region) = OCTET_LENGTH(TRIM(Region)))),
  CONSTRAINT ck_orderheader_08 CHECK (CHAR_LENGTH(TRIM(PostalCode)) > 0 AND OCTET_LENGTH(PostalCode) = OCTET_LENGTH(TRIM(PostalCode))),
  CONSTRAINT ck_orderheader_09 CHECK (CHAR_LENGTH(TRIM(Country)) > 0 AND OCTET_LENGTH(Country) = OCTET_LENGTH(TRIM(Country))),
  CONSTRAINT ck_orderheader_10 CHECK (CancellationReason IS NULL OR (CHAR_LENGTH(TRIM(CancellationReason)) > 0 AND OCTET_LENGTH(CancellationReason) = OCTET_LENGTH(TRIM(CancellationReason))))
) ENGINE=InnoDB;

-- AcceptedUnitCost is copied from Product.CurrentUnitCost at acceptance, like the accepted price.
CREATE TABLE OrderLine (
  OrderID INT UNSIGNED NOT NULL,
  LineNumber INT UNSIGNED NOT NULL,
  ProductID INT UNSIGNED NOT NULL,
  Quantity INT NOT NULL,
  AcceptedUnitPrice DECIMAL(10,2) NOT NULL,
  AcceptedUnitCost DECIMAL(10,2) NOT NULL,
  PRIMARY KEY (OrderID, LineNumber),
  UNIQUE KEY uq_orderline_productid (OrderID, ProductID),
  KEY ix_orderline_product (ProductID, OrderID),
  CONSTRAINT fk_orderline_orderid FOREIGN KEY (OrderID) REFERENCES OrderHeader (OrderID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT fk_orderline_productid FOREIGN KEY (ProductID) REFERENCES Product (ProductID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_orderline_01 CHECK (LineNumber > 0),
  CONSTRAINT ck_orderline_02 CHECK (Quantity > 0),
  CONSTRAINT ck_orderline_03 CHECK (AcceptedUnitPrice > 0),
  CONSTRAINT ck_orderline_04 CHECK (AcceptedUnitCost > 0)
) ENGINE=InnoDB;

-- Carrier holds a code from the CARRIER indicator.
CREATE TABLE Shipment (
  OrderID INT UNSIGNED NOT NULL,
  Carrier VARCHAR(80) NOT NULL,
  TrackingNumber VARCHAR(100) NOT NULL,
  DispatchedAt DATETIME(6) NOT NULL,
  PRIMARY KEY (OrderID),
  CONSTRAINT fk_shipment_orderid FOREIGN KEY (OrderID) REFERENCES OrderHeader (OrderID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  KEY ix_shipment_time (DispatchedAt, OrderID),
  CONSTRAINT ck_shipment_01 CHECK (CHAR_LENGTH(TRIM(Carrier)) > 0 AND OCTET_LENGTH(Carrier) = OCTET_LENGTH(TRIM(Carrier))),
  CONSTRAINT ck_shipment_02 CHECK (CHAR_LENGTH(TRIM(TrackingNumber)) > 0 AND OCTET_LENGTH(TrackingNumber) = OCTET_LENGTH(TRIM(TrackingNumber)))
) ENGINE=InnoDB;

-- One manual stock adjustment. Rows are append-only events, so they need no history table.
-- The reference is unique per staff account so a retried request returns the original result.
CREATE TABLE StockAdjustment (
  AdjustmentID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ProductID INT UNSIGNED NOT NULL,
  ActorAccountID INT UNSIGNED NOT NULL,
  AdjustmentReference VARCHAR(64) NOT NULL,
  QuantityChange INT NOT NULL,
  BeforeQuantity INT NOT NULL,
  AfterQuantity INT NOT NULL,
  Reason VARCHAR(255) NOT NULL,
  AdjustedAt DATETIME(6) NOT NULL,
  ContextReference VARCHAR(64) NOT NULL,
  PRIMARY KEY (AdjustmentID),
  UNIQUE KEY uq_stockadjustment_reference (ActorAccountID, AdjustmentReference),
  KEY ix_stockadjustment_product_time (ProductID, AdjustedAt, AdjustmentID),
  CONSTRAINT fk_stockadjustment_productid FOREIGN KEY (ProductID) REFERENCES Product (ProductID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT fk_stockadjustment_actoraccountid FOREIGN KEY (ActorAccountID) REFERENCES UserAccount (AccountID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_stockadjustment_01 CHECK (QuantityChange <> 0),
  CONSTRAINT ck_stockadjustment_02 CHECK (BeforeQuantity >= 0 AND AfterQuantity >= 0 AND AfterQuantity = BeforeQuantity + QuantityChange),
  CONSTRAINT ck_stockadjustment_03 CHECK (CHAR_LENGTH(TRIM(AdjustmentReference)) > 0 AND OCTET_LENGTH(AdjustmentReference) = OCTET_LENGTH(TRIM(AdjustmentReference))),
  CONSTRAINT ck_stockadjustment_04 CHECK (CHAR_LENGTH(TRIM(Reason)) > 0 AND OCTET_LENGTH(Reason) = OCTET_LENGTH(TRIM(Reason))),
  CONSTRAINT ck_stockadjustment_05 CHECK (CHAR_LENGTH(TRIM(ContextReference)) > 0 AND OCTET_LENGTH(ContextReference) = OCTET_LENGTH(TRIM(ContextReference)))
) ENGINE=InnoDB;

-- Evidence of every rejected or failed operation. The procedures write it after their rollback,
-- in a separate transaction, so a failed attempt still leaves a record. Append-only.
-- AccountID is NULL when the caller could not be identified.
CREATE TABLE RejectedOperation (
  RejectionID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  OccurredAt DATETIME(6) NOT NULL,
  OperationName VARCHAR(64) NOT NULL,
  AccountID INT UNSIGNED NULL DEFAULT NULL,
  ActingSystem VARCHAR(288) NOT NULL,
  ErrorCode VARCHAR(128) NOT NULL,
  MySqlErrno INT NOT NULL,
  SqlStateCode CHAR(5) NOT NULL,
  ErrorMessage VARCHAR(512) NULL DEFAULT NULL,
  ContextReference VARCHAR(64) NULL DEFAULT NULL,
  TargetKey VARCHAR(100) NULL DEFAULT NULL,
  PRIMARY KEY (RejectionID),
  KEY ix_rejected_time (OccurredAt, RejectionID),
  KEY ix_rejected_account_time (AccountID, OccurredAt),
  CONSTRAINT fk_rejectedoperation_accountid FOREIGN KEY (AccountID) REFERENCES UserAccount (AccountID) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_rejectedoperation_01 CHECK (CHAR_LENGTH(TRIM(OperationName)) > 0),
  CONSTRAINT ck_rejectedoperation_02 CHECK (CHAR_LENGTH(TRIM(ErrorCode)) > 0)
) ENGINE=InnoDB;
