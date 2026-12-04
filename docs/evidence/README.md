# Evidence

Recorded output from real runs, so every claim in the FRD and TDD can be checked against what actually happened.

The release tag points at the commit that was tested. `test-results.txt`, `crash-recovery.txt`, and `backup-restore.txt` are committed right after it, so inside the tagged commit they are from the previous run; each one names the commit it tested in its first lines.

| File | What it shows | Requirements and tests |
| --- | --- | --- |
| `test-results.txt` | A fresh build of the release tag with every validation script passing, followed by the database (96 checks), application (70), warehouse (22), and build (13) test suites on that build. | TDD Section 13; T-01 to T-94 except T-44, T-45, and T-50 |
| `data-generation.txt` | The generator's report for the demo database: rows loaded per table with timings, final table sizes, orders by status, and the invariant checks (all 0). | FR-28, AC-20 |
| `performance-study.md` | Read paths with plans, each index with and without it, OFFSET against keyset paging, the audit view designs, the operational database against the warehouse, end-to-end timings through the application, writes under concurrent load, and the invariants afterwards; with EXPLAIN ANALYZE output in the appendix. | T-50; TDD Sections 10.2 and 11.1 |
| `powerbi-pull.md` | The simulated Power BI import: every report query run against the reporting database, with the sweep and the time the data is as of, and the column compression of the fact table. | FR-27, RQ-06; T-89 |
| `screenshots/` | Each screen during a real flow: a customer orders, staff prepare and dispatch it (including a refused form), and an administrator audits it; plus the dashboard, the drill-down grid, low stock, rejected operations, reports, metadata, accounts, and the Control page. | FR-18, FR-22 to FR-27, FR-29 |
| `crash-recovery.txt` | The MySQL server killed (SIGKILL) with one committed order and one open transaction: the application reports the outage as unavailable, and after the restart the committed work and its history are intact while the open transaction left no trace. | FR-19, FR-20, AC-12; T-44 |
| `backup-restore.txt` | A consistent mysqldump backup of the generated database with its accounts and grants, restored into an empty MySQL server: table checksums, objects, history, grants, and access match the backup point, and a change made after the backup is absent. | FR-21, AC-13; T-45 |
| `database-verification.txt` | The part one (midterm) database and build verification, kept as the record of version 1. | Version 1 |
