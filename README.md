# E-commerce Order Tracking Dashboard

Database and web dashboard for managing e-commerce orders, inventory, shipments, and audit history, with a warehouse and reporting database for Power BI.

## Repository layout

| Path | Contents |
| --- | --- |
| `app/` | Flask web application: dashboard, grids, metadata-driven forms, audit trail, and reports. |
| `build/` | Bash entry point, Python build helper, and configuration example. |
| `database/` | Ordered SQL scripts, the history table generator, and the authoritative `manifest.txt`. |
| `docs/` | [FRD](docs/FRD.md), [TDD](docs/TDD.md), [ERD explanation](docs/ERD.md), [warehouse ERD](docs/WarehouseERD.md), [midterm feedback responses](docs/MidtermFeedback.md), and diagram sources/exports. |
| `docs/evidence/` | Recorded build and test results, data generation, performance study, Power BI pull, and screenshots. |
| `tools/` | Sample data generator, intraday activity simulator, and performance study. |
| `warehouse/` | Intraday warehouse sweep, reporting database, and the simulated Power BI pull. |
| `tests/` | Database, web application, warehouse, and build safety checks. |
| `requirements.txt` | Python dependencies. |

## Requirements

Use Linux or Windows with WSL, Bash, Git, Python 3.12, and MySQL 8.4 server and clients (`mysql`, `mysqldump`). The build account needs permission to create databases, objects, accounts, roles and grants, and to assign routine definers. Use a local development server with `innodb_flush_log_at_trx_commit=1` and `sync_binlog=1` when binary logging is enabled.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
cp build/config.example.env build/config.env
```

Edit `build/config.env` for your MySQL connection, then load it:

```bash
set -a
source build/config.env
set +a
```

Passwords are requested through hidden prompts unless supplied through `DB_ADMIN_PASSWORD`, `DB_APP_PASSWORD`, `DB_ETL_PASSWORD` (the warehouse sweep's read-only account), `APP_ADMIN_PASSWORD`, and `DEMO_PASSWORD`. Keep these values and `build/config.env` out of Git. For a non-local database, set `DB_SSL_CA` to its trusted CA certificate and `DB_APP_HOST` to the application's specific host.

## Build

Commit the repository contents, then create a release tag. For example, after committing:

```bash
git tag v2.0.0
git push origin v2.0.0
bash build/build_database.sh annberjin E-commerce-tracking-dashboard v2.0.0 ecommerce_demo
```

Use a release tag that contains the complete database build. Authenticate Git normally for a private repository. The build clones the exact tag, records its commit, checks `database/manifest.txt`, then runs its SQL files in order. It refuses existing databases or conflicting generated MySQL identities. Choose a new database name for another build. Partial failed builds are retained for inspection.

To verify a committed local tag before publishing it:

```bash
bash build/build_database.sh annberjin E-commerce-tracking-dashboard v2.0.0 ecommerce_demo --source .
```

The build substitutes validated database/account names and generated password hashes into the SQL templates. Run the build script instead of feeding templates directly to `mysql`.

## Initial accounts and verification

The dashboard login `admin` uses `APP_ADMIN_PASSWORD`. Fictional logins `staff`, `staff2`, `customer`, and `customer2` use `DEMO_PASSWORD`. All stored passwords are salted hashes. Sample data includes three products, two shipped orders worth $55 and $40, and one product at its low-stock threshold.

For database `ecommerce_demo`, the backend MySQL account is `ecommerce_demo_app`, with password `DB_APP_PASSWORD`. Its role is `ecommerce_demo_app_runtime`. It can read business data and execute public procedures, but cannot directly modify tables or call the private helpers. The warehouse sweep uses `ecommerce_demo_etl` with password `DB_ETL_PASSWORD`, which can only read the history tables it extracts. The locked `ecommerce_demo_definer` account supplies the procedures' limited privileges.

Build verification checks objects, relationships, seed counts, reports, and an EXPLAIN plan. Each script's outcome is recorded in BuildLog and `.build-work/<run>/build.log`. Failures stop the sequence and retain the error number, line, and diagnostic message with secrets redacted. Inspect results with:

```sql
SELECT ScriptPath, Outcome, StartedAt, FinishedAt FROM BuildLog ORDER BY BuildID;
SELECT OrderID, StatusCode, OrderValue FROM v_order_summary ORDER BY OrderID;
SELECT COUNT(*) AS ShippedOrders, SUM(OrderValue) AS Sales FROM v_shipped_order_value;
```

## Sample data

To fill a database with 18 months of fictional activity (2,000 customers, 240 products, and 120,000 orders), run the generator once after the build. It takes about a minute and ends with invariant checks that must all be 0:

```bash
python3 tools/generate_data.py --database ecommerce_demo
```

The generated rows are recorded in history with the change source BACKFILL at the time the generator runs. `tools/simulate_activity.py --database ecommerce_demo --minutes 10` adds intraday activity through the same procedures the web application uses.

## Web application

The application reads its settings from the environment: at least `DB_NAME`, `DB_APP_PASSWORD`, and a long random `APP_SECRET_KEY`, plus `DB_ETL_PASSWORD` for the sweep button on the reports page. To open it from another computer, such as a laptop on the same network, also set `APP_HOST=0.0.0.0`.

```bash
python3 -m app
```

It listens on port 5000 (`APP_PORT`). Sign in with the logins above; each role sees only its own screens. Administrators also have a Control page that shows the plans of the main queries, and checks that the database refuses direct table changes and actions a role may not take.

## Warehouse and reports

Each sweep copies the changes since the last sweep from the history tables into the DuckDB warehouse and rebuilds the reporting database. Run one from the reports page, or from the command line (`--every 900` repeats it every 15 minutes):

```bash
python3 -m warehouse.sweep --database ecommerce_demo
```

The simulated Power BI import runs every report query against the reporting database and can save the result:

```bash
python3 -m warehouse.powerbi_pull --database ecommerce_demo --evidence docs/evidence/powerbi-pull.md
```

The warehouse files go to `WAREHOUSE_DIR` (by default `warehouse/data/`, which Git ignores) and can be rebuilt at any time by deleting them and sweeping again. Delete them also before you reuse a database name for a new build, because they still hold the old database's rows.

## Tests

Run the checks on a fresh disposable build, not on the database filled with generated data, one suite after another. They add fixtures and retain their history. Use the same connection settings and passwords as above.

```bash
bash build/build_database.sh annberjin E-commerce-tracking-dashboard v2.0.0 ecommerce_test
python3 tests/test_database.py --disposable-db ecommerce_test
python3 tests/test_app.py --disposable-db ecommerce_test
python3 tests/test_warehouse.py --disposable-db ecommerce_test
python3 tests/test_build.py --source . --tag v2.0.0 --disposable-db ecommerce_test
```

`bash tests/verify_release.sh v2.0.0 <new database name>` does all of this on a fresh build of the tag and saves the output as `docs/evidence/test-results.txt`.

These checks exercise database rules, permissions, retries, atomic rollback, concurrency, safe build failures, the web application's sign-in, ownership filters, CSRF protection, metadata-driven forms and workflow, the audit trail, and the warehouse sweep and reports. Build tests use temporary Git fixtures and retain deliberately incomplete databases for inspection. Server crash recovery and backup restoration need control of the MySQL server, so they run on their own, against a disposable build: `tests/test_crash_recovery.py --disposable-db <db> --kill "<command that kills mysqld>" --start "<command that starts it>"` and `tests/test_backup_restore.py --disposable-db <db> --target-host <empty MySQL server>`.

Verified on MySQL 8.4.13 and Python 3.13: 96 database checks, 70 application checks, 22 warehouse checks, and 13 build safety checks passed. Actual output is in `docs/evidence/test-results.txt`; part one's output is in `docs/evidence/database-verification.txt`.

## Performance study

On a separate generated database (it briefly hides indexes and adds orders under load), measure the grid and report queries, each index with and without it, paging depth, the warehouse, and concurrent writes:

```bash
python3 tools/performance_study.py --database ecommerce_perf --evidence docs/evidence/performance-study.md
```

## Calling the database from Flask

Use parameterized calls without an outer transaction and consume all result sets. Each public procedure takes the session token issued by `sp_open_session` and one context UUID before its operation-specific inputs; the database resolves the account from the session and takes the time from its own clock. It commits the business change and its audit records together. Order lines are a JSON array of `product_id` and integer `quantity` values; prices come from Product. Prices and signed adjustments use validated text inputs so MySQL cannot silently round invalid input before checking it.

The backend must keep the session token private, enforce read ownership, and keep MySQL credentials private. Map procedure validation/conflict errors to the TDD's safe API responses using `ErrorCatalog`. Record failed or unconfirmed attempts in the protected application log; return success only after the database confirms commit.
