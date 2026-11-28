# Evidence

Recorded output from real runs, so every claim in the FRD and TDD can be checked against what actually happened.

| File | What it shows | Requirements and tests |
| --- | --- | --- |
| `test-results.txt` | A fresh build of the release tag with every validation script passing, followed by the database (84 checks), application (60), warehouse (22), and build (11) test suites on that build. | TDD Section 13; T-01 to T-90 except the manual T-43 to T-45 |
| `data-generation.txt` | The generator's report for the demo database: rows loaded per table with timings, final table sizes, orders by status, and the invariant checks (all 0). | FR-28, AC-20 |
| `performance-study.md` | Read paths with plans, each index with and without it, OFFSET against keyset paging, the audit view designs, the operational database against the warehouse, end-to-end timings through the application, writes under concurrent load, and the invariants afterwards; with EXPLAIN ANALYZE output in the appendix. | T-50; TDD Sections 10.2 and 11.1 |
| `powerbi-pull.md` | The simulated Power BI import: every report query run against the reporting database, with the sweep and the time the data is as of, and the column compression of the fact table. | FR-27, RQ-06; T-89 |
| `screenshots/` | Each screen during a real flow: a customer orders, staff prepare and dispatch it (including a refused form), and an administrator audits it; plus the dashboard, the drill-down grid, low stock, rejected operations, reports, metadata, and accounts. | FR-18, FR-22 to FR-27 |
| `database-verification.txt` | The part one (midterm) database and build verification, kept as the record of version 1. | Version 1 |
