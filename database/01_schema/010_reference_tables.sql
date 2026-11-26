-- Reference data is data: no table below hard-codes its list of values in a CHECK constraint.
-- Adding a role, a status, or an indicator value is a single INSERT.

-- Roles carry entitlements (RoleEntitlement), so they keep their own table.
CREATE TABLE Role (
  RoleCode VARCHAR(16) NOT NULL,
  RoleName VARCHAR(40) NOT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  PRIMARY KEY (RoleCode),
  CONSTRAINT ck_role_01 CHECK (REGEXP_LIKE(RoleCode, '^[A-Z][A-Z_]*$', 'c')),
  CONSTRAINT ck_role_02 CHECK (CHAR_LENGTH(TRIM(RoleCode)) > 0 AND OCTET_LENGTH(RoleCode) = OCTET_LENGTH(TRIM(RoleCode))),
  CONSTRAINT ck_role_03 CHECK (CHAR_LENGTH(TRIM(RoleName)) > 0 AND OCTET_LENGTH(RoleName) = OCTET_LENGTH(TRIM(RoleName)))
) ENGINE=InnoDB;

-- Statuses carry workflow transitions (WorkflowTransition), so they keep their own table.
CREATE TABLE OrderStatus (
  StatusCode VARCHAR(16) NOT NULL,
  StatusName VARCHAR(30) NOT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  PRIMARY KEY (StatusCode),
  CONSTRAINT ck_orderstatus_01 CHECK (REGEXP_LIKE(StatusCode, '^[A-Z][A-Z_]*$', 'c')),
  CONSTRAINT ck_orderstatus_02 CHECK (CHAR_LENGTH(TRIM(StatusCode)) > 0 AND OCTET_LENGTH(StatusCode) = OCTET_LENGTH(TRIM(StatusCode))),
  CONSTRAINT ck_orderstatus_03 CHECK (CHAR_LENGTH(TRIM(StatusName)) > 0 AND OCTET_LENGTH(StatusName) = OCTET_LENGTH(TRIM(StatusName)))
) ENGINE=InnoDB;

-- Every label-only coded domain (carriers, categories, countries, regions, ...) lives here.
-- Screens load their combo boxes from this table, procedures validate against it, and reports decode through it.
CREATE TABLE IndicatorValue (
  IndicatorName VARCHAR(30) NOT NULL,
  IndicatorValue VARCHAR(30) NOT NULL,
  Description VARCHAR(100) NOT NULL,
  DisplayOrder INT NOT NULL DEFAULT 0,
  IsActive BOOLEAN NOT NULL DEFAULT TRUE,
  CreatedAt DATETIME(6) NOT NULL DEFAULT (UTC_TIMESTAMP(6)),
  ModifiedAt DATETIME(6) NULL DEFAULT NULL,
  PRIMARY KEY (IndicatorName, IndicatorValue),
  CONSTRAINT ck_indicatorvalue_01 CHECK (IsActive IN (0,1)),
  CONSTRAINT ck_indicatorvalue_02 CHECK (REGEXP_LIKE(IndicatorName, '^[A-Z][A-Z0-9_]*$', 'c')),
  CONSTRAINT ck_indicatorvalue_03 CHECK (CHAR_LENGTH(TRIM(IndicatorValue)) > 0 AND OCTET_LENGTH(IndicatorValue) = OCTET_LENGTH(TRIM(IndicatorValue))),
  CONSTRAINT ck_indicatorvalue_04 CHECK (CHAR_LENGTH(TRIM(Description)) > 0 AND OCTET_LENGTH(Description) = OCTET_LENGTH(TRIM(Description)))
) ENGINE=InnoDB;

-- The error taxonomy callers rely on. Procedures raise a code; the application looks up
-- its class, HTTP status, user message, and what the caller should do next.
-- The four classes are fixed by the application's handling logic, so a CHECK list is appropriate here.
CREATE TABLE ErrorCatalog (
  ErrorCode VARCHAR(64) NOT NULL,
  ErrorClass VARCHAR(16) NOT NULL,
  HttpStatus SMALLINT UNSIGNED NOT NULL,
  UserMessage VARCHAR(255) NOT NULL,
  CallerAction VARCHAR(255) NOT NULL,
  PRIMARY KEY (ErrorCode),
  CONSTRAINT ck_errorcatalog_01 CHECK (ErrorClass IN ('WARNING','RETRYABLE','REJECTED','CRITICAL')),
  CONSTRAINT ck_errorcatalog_02 CHECK (HttpStatus BETWEEN 200 AND 599),
  CONSTRAINT ck_errorcatalog_03 CHECK (CHAR_LENGTH(TRIM(ErrorCode)) > 0 AND OCTET_LENGTH(ErrorCode) = OCTET_LENGTH(TRIM(ErrorCode)))
) ENGINE=InnoDB;
