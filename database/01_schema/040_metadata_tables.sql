-- Behaviour lives in data; code interprets it.

-- Allowed order actions: from which status, to which status, and which role may take each one.
-- The choke-point procedure sp_order_action and the status guard trigger both read this table,
-- and the order screen shows only the actions this table allows for the current status and role.
-- FormCode names the FormField set the action needs (NULL means the action takes no input).
CREATE TABLE WorkflowTransition (
  WorkflowName VARCHAR(30) NOT NULL,
  ActionCode VARCHAR(30) NOT NULL,
  FromStatus VARCHAR(16) NOT NULL,
  ToStatus VARCHAR(16) NOT NULL,
  RoleCode VARCHAR(16) NOT NULL,
  ActionLabel VARCHAR(40) NOT NULL,
  FormCode VARCHAR(40) NULL DEFAULT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (WorkflowName, FromStatus, ActionCode, RoleCode),
  KEY ix_workflowtransition_tostatus (WorkflowName, FromStatus, ToStatus),
  CONSTRAINT fk_workflowtransition_fromstatus FOREIGN KEY (FromStatus) REFERENCES OrderStatus (StatusCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT fk_workflowtransition_tostatus FOREIGN KEY (ToStatus) REFERENCES OrderStatus (StatusCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT fk_workflowtransition_rolecode FOREIGN KEY (RoleCode) REFERENCES Role (RoleCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_workflowtransition_01 CHECK (IsActive IN (0,1)),
  CONSTRAINT ck_workflowtransition_02 CHECK (REGEXP_LIKE(ActionCode, '^[A-Z][A-Z_]*$', 'c')),
  CONSTRAINT ck_workflowtransition_03 CHECK (CHAR_LENGTH(TRIM(ActionLabel)) > 0)
) ENGINE=InnoDB;

-- The fields of every data-entry form and their validation rules. The browser renders forms from
-- these rows, the application validates submissions against them, and sp_order_action validates
-- workflow inputs against them, so a rule is defined once.
-- IndicatorName may contain {OtherField}, which is replaced by that field's value
-- (for example REGION_{country} becomes REGION_US).
-- A field with ShowWhenField is shown, and its rules applied, only when that field equals ShowWhenValue.
-- A read-only field is displayed but never submitted (for example an account's fixed role).
CREATE TABLE FormField (
  FormCode VARCHAR(40) NOT NULL,
  FieldName VARCHAR(40) NOT NULL,
  FieldLabel VARCHAR(60) NOT NULL,
  InputType VARCHAR(16) NOT NULL,
  IndicatorName VARCHAR(40) NULL DEFAULT NULL,
  IsRequired BOOLEAN NOT NULL DEFAULT FALSE,
  IsReadOnly BOOLEAN NOT NULL DEFAULT FALSE,
  MaxLength INT NULL DEFAULT NULL,
  MinimumValue DECIMAL(14,2) NULL DEFAULT NULL,
  MaximumValue DECIMAL(14,2) NULL DEFAULT NULL,
  ShowWhenField VARCHAR(40) NULL DEFAULT NULL,
  ShowWhenValue VARCHAR(30) NULL DEFAULT NULL,
  HelpText VARCHAR(200) NULL DEFAULT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (FormCode, FieldName),
  CONSTRAINT ck_formfield_01 CHECK (IsRequired IN (0,1) AND IsReadOnly IN (0,1) AND IsActive IN (0,1)),
  CONSTRAINT ck_formfield_02 CHECK (REGEXP_LIKE(FieldName, '^[a-z][a-z0-9_]*$', 'c')),
  CONSTRAINT ck_formfield_03 CHECK (InputType IN ('TEXT','TEXTAREA','SELECT','INTEGER','MONEY','EMAIL','PASSWORD')),
  CONSTRAINT ck_formfield_04 CHECK ((InputType = 'SELECT') = (IndicatorName IS NOT NULL)),
  CONSTRAINT ck_formfield_05 CHECK (MaxLength IS NULL OR MaxLength > 0),
  CONSTRAINT ck_formfield_06 CHECK (MinimumValue IS NULL OR MaximumValue IS NULL OR MinimumValue <= MaximumValue),
  CONSTRAINT ck_formfield_07 CHECK ((ShowWhenField IS NULL) = (ShowWhenValue IS NULL)),
  CONSTRAINT ck_formfield_08 CHECK (CHAR_LENGTH(TRIM(FieldLabel)) > 0)
) ENGINE=InnoDB;

-- Which role may use which procedure, screen, or report. "Show me everything a role can touch"
-- is one SELECT on this table. Procedures check it before doing any work; the application uses
-- it to build the menu and to guard every page and API route.
CREATE TABLE RoleEntitlement (
  RoleCode VARCHAR(16) NOT NULL,
  AssetType VARCHAR(16) NOT NULL,
  AssetName VARCHAR(64) NOT NULL,
  Description VARCHAR(150) NOT NULL,
  PRIMARY KEY (RoleCode, AssetType, AssetName),
  KEY ix_roleentitlement_asset (AssetType, AssetName),
  CONSTRAINT fk_roleentitlement_rolecode FOREIGN KEY (RoleCode) REFERENCES Role (RoleCode) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CONSTRAINT ck_roleentitlement_01 CHECK (AssetType IN ('PROCEDURE','SCREEN','REPORT')),
  CONSTRAINT ck_roleentitlement_02 CHECK (CHAR_LENGTH(TRIM(AssetName)) > 0)
) ENGINE=InnoDB;

-- Which tables get a generated history table. The build's history generator reads these rows.
-- RootEntity and RootKeyColumn let the audit grid gather an order's header, line, and shipment
-- history under one order number.
CREATE TABLE AuditedTable (
  TableName VARCHAR(64) NOT NULL,
  RootEntity VARCHAR(30) NOT NULL,
  RootKeyColumn VARCHAR(64) NOT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (TableName),
  CONSTRAINT ck_auditedtable_01 CHECK (IsActive IN (0,1)),
  CONSTRAINT ck_auditedtable_02 CHECK (REGEXP_LIKE(TableName, '^[A-Za-z][A-Za-z0-9]*$', 'c')),
  CONSTRAINT ck_auditedtable_03 CHECK (REGEXP_LIKE(RootKeyColumn, '^[A-Za-z][A-Za-z0-9]*$', 'c'))
) ENGINE=InnoDB;

-- Columns that must never be copied into history, such as credential hashes.
CREATE TABLE AuditExcludedColumn (
  TableName VARCHAR(64) NOT NULL,
  ColumnName VARCHAR(64) NOT NULL,
  Reason VARCHAR(150) NOT NULL,
  PRIMARY KEY (TableName, ColumnName),
  CONSTRAINT fk_auditexcludedcolumn_tablename FOREIGN KEY (TableName) REFERENCES AuditedTable (TableName) ON UPDATE RESTRICT ON DELETE RESTRICT
) ENGINE=InnoDB;
