# Performance study

Database `ecommerce_perf` on MySQL 8.4.13, InnoDB buffer pool 128 MB (the default), measured 2026-11-26 21:30 UTC from a client on the same host (Linux, 4 CPUs). Orders run from 2025-05-27 to 2026-11-26. Each read timing is the median of 5 warm runs.

## 1. Data volume

| Table | Rows | Data and indexes (MB) |
| --- | ---: | ---: |
| OrderHeader | 120,357 | 40.1 |
| OrderLine | 200,325 | 20.5 |
| Shipment | 112,349 | 11.0 |
| Product | 243 | 0.1 |
| UserAccount | 2,005 | 1.7 |
| StockAdjustment | 3,254 | 0.7 |
| RejectedOperation | 15 | 0.0 |
| All 11 history tables | 550,936 | 180.9 |
| Audit grid rows (one per changed attribute) | 2,484,226 |  |

## 2. Read paths

Each grid query below is the exact SQL the application builds (taken from `app/grids.py`), including the extra row that tells the page whether another page exists. The plan column names each table, its access type and index.

| Query | Median ms | Rows | Rows read | Plan |
| --- | ---: | ---: | ---: | --- |
| Staff orders grid, first page | 1.2 | 51 | 437 | h index ix_order_time; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Customer order history (busiest customer) | 1.2 | 51 | 396 | c const PRIMARY; h ref ix_order_customer_time; s eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders filtered by status CANCELLED | 1.5 | 51 | 434 | s const PRIMARY; h ref ix_order_status_time; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders for one day and one state | 3.0 | 51 | 810 | h range ix_order_time; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders containing a category | 2.5 | 51 | 1,299 | h index ix_order_time; cl ref PRIMARY; cp eq_ref PRIMARY; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY (and 1 more) |
| Row count for status CANCELLED (separate request) | 1.5 | 1 | 7,214 | h ref ix_order_status_time |
| Monthly shipped sales (RQ-03), one month | 37.4 | 1 | 33,063 | sh range ix_shipment_time; h eq_ref PRIMARY; l ref PRIMARY [filesort] |
| Monthly shipped sales (RQ-03), year to date | 367 | 11 | 412,818 | h ref ix_order_status_time; sh eq_ref PRIMARY; l ref PRIMARY [filesort, temporary table] |
| Order audit timeline (one order, all its tables) | 3.7 | 19 | 62 | a ALL; c ref ix_orderheaderhistory_record; p eq_ref PRIMARY; c ref ix_orderlinehistory_record; c ref ix_shipmenthistory_record; u eq_ref PRIMARY [filesort, temporary table] |
| Audit grid default view (today's UI changes) | 3.6 | 0 | 25 | a ALL; c range ix_orderheaderhistory_source; p eq_ref PRIMARY; c range ix_orderlinehistory_source; c range ix_shipmenthistory_source; c range ix_producthistory_source (and 9 more) [filesort, temporary table] |
| Low stock list | 1.0 | 2 | 478 | p ALL; i eq_ref PRIMARY [filesort, temporary table] |
| Rejected operations, first page | 0.5 | 15 | 38 | x ALL; u eq_ref PRIMARY; e eq_ref PRIMARY; ep eq_ref PRIMARY [filesort] |

## 3. Each index, with and without it

An index is made invisible to the optimizer for the measurement (an instant metadata change; the index is still maintained) and made visible again straight after. Rows read shows the work the index saves.

| Index | Query | Without (ms) | With (ms) | Rows read without | Rows read with | Faster |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| ix_order_time (SubmittedAt, OrderID) | Staff orders grid, first page | 60.6 | 1.2 | 120,745 | 437 | 50x |
| ix_order_time (SubmittedAt, OrderID) | Staff orders grid, page 1,001 (keyset) | 48.0 | 1.5 | 120,721 | 413 | 33x |
| ix_order_time (SubmittedAt, OrderID) | Orders placed today (dashboard tile) | 28.2 | 3.0 | 122,212 | 2,535 | 10x |
| ix_order_customer_time (CustomerID, SubmittedAt, OrderID) | Customer order history | 4.0 | 1.6 | 2,393 | 396 | 2x |
| ix_order_status_time (StatusCode, SubmittedAt, OrderID) | Row count for status CANCELLED | 18.1 | 1.2 | 120,360 | 7,214 | 15x |
| ix_order_status_time (StatusCode, SubmittedAt, OrderID) | Orders filtered by status CANCELLED, first page | 2.4 | 1.4 | 1,344 | 434 | 2x |
| ix_shipment_time (DispatchedAt, OrderID) | Shipped today (dashboard tile) | 20.9 | 1.6 | 113,586 | 1,707 | 13x |
| ix_shipment_time (DispatchedAt, OrderID) | Monthly shipped sales, one month | 67.9 | 33.1 | 138,325 | 33,063 | 2x |
| ix_<history>_record (root key, HistoryID) on the order history tables | Order audit timeline | 665 | 2.6 | 1,091,308 | 62 | 261x |

## 4. Paging deep into the orders grid

OFFSET has to walk past every skipped row, so its cost grows with the page number. Keyset paging starts right after the last row the browser already has, so every page costs the same.

| Page | Rows skipped | OFFSET (ms) | Keyset (ms) | Rows read, OFFSET | Rows read, keyset |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0 | 1.3 | 1.1 | 437 | 437 |
| 10 | 450 | 2.4 | 1.3 | 1,815 | 433 |
| 100 | 4,950 | 68.9 | 1.3 | 131,261 | 451 |
| 1,000 | 49,950 | 155 | 1.8 | 226,068 | 425 |
| 2,000 | 99,950 | 270 | 1.5 | 331,600 | 425 |

## 5. Design choices in the grids and the audit view

Alternatives that take seconds were run once rather than five times.

| Question | Chosen design | ms | Alternative | ms |
| --- | --- | ---: | --- | ---: |
| Order value for one grid page | Correlated subqueries for the 51 rows on the page | 1.3 | Join the summary view, which totals every order first | 630 |
| Orders containing ELECTRONICS, first page | EXISTS checked per order while walking ix_order_time (NO_SEMIJOIN) | 2.0 | Optimizer's semijoin: collect and sort every matching order, then take 51 | 184 |
| Orders containing TOYS, first page | EXISTS checked per order while walking ix_order_time (NO_SEMIJOIN) | 2.8 | Optimizer's semijoin: collect and sort every matching order, then take 51 | 189 |
| Audit timeline for one order | Typed RootID and RootCode columns (pushed into each table) | 2.7 | One RootID column mixing numbers and text (first version) | 8796 |
| Audit timeline for one order | Pointer form (PrevHistoryID join) | 3.0 | LAG() window form | 4.0 |
| Count of the intraday changes since the backfill (7,999 attribute rows) | Pointer form (date range pushed into each table) | 25.7 | LAG() window form (each table windowed in full) | 17702 |
| Audit grid opening view | Default filter: today's UI changes | 3.8 | No filter (every change ever, sorted) | 7964 |

## 6. Quarterly revenue and profit: operational database against the warehouse

The warehouse fact table has 186,961 rows (one per shipped order line).

| Query | Median ms | Rows |
| --- | ---: | ---: |
| MySQL operational database, by quarter and state, joined at query time | 705 | 357 |
| DuckDB fact table, by quarter and state | 15.4 | 357 |
| DuckDB fact table, by quarter and Census region | 18.7 | 28 |
| DuckDB pre-built aggregate (what the report reads) | 0.8 | 28 |

Intraday sweeps recorded in the warehouse log (extract, load, merge, reconcile and publish):

| Sweep | Rows extracted | Seconds | Reconciliation |
| ---: | ---: | ---: | --- |
| 1 | 546,154 | 6.33 | MATCH |
| 2 | 547,581 | 5.73 | MATCH |
| 3 | 1,004 | 0.87 | MATCH |

Each sweep re-reads the two minutes before the previous watermark, to catch transactions that committed late. The sweeps that ran within two minutes of the bulk backfill therefore read it again; the merge only applies versions newer than the ones it holds, so they changed nothing and still reconciled. Once that window had passed the backfill, a sweep read only the new changes.

## 7. End to end through the web application

The same requests the browser sends, through Flask (sign-in check, entitlement check, query, JSON), timed in process, before the write load below adds thousands of orders to today.

| Request | Endpoint | HTTP | Median ms |
| --- | --- | ---: | ---: |
| Dashboard for today | /api/dashboard | 200 | 96.8 |
| Orders grid, first page | /api/grids/orders/rows | 200 | 8.9 |
| Order detail | /api/orders/2 | 200 | 17.5 |
| Audit timeline for one order | /api/audit/record | 200 | 10.0 |

## 8. Writes under load

Every write goes through the public procedures with its own database session, exactly as the application calls them. A deadlock or lock wait timeout is retried once, as the application does.

| Workload | Succeeded | Per second | p50 ms | p95 ms | Retried | Rejected |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sequential batch, 1 connection | 300 | 297 | 3.2 | 4.5 | 0 | 0 |
| 8 customers placing orders at once | 12001 | 601 | 11.5 | 25.4 | 0 | 0 |
| 2 staff members working the same queue meanwhile | 3241 | 162 | 8.3 | 15.5 | 0 | 639 |
| 1 reader paging the orders grid meanwhile | 7849 | 393 | 1.9 | 6.0 | 0 | 0 |
| 8 connections buying the last 200 units of one product | 200 | 295 | 19.2 | 25.2 | 0 | 24 |

Rejections by code: conflict:status 639, conflict:insufficient_stock 24. In the queue test the two staff members often pick the same order; the second one gets `conflict:status`, as a person with a stale screen would. In the hot row test the sale stops at exactly 200 units: 200 orders succeeded and the final stock is 0, so the row lock prevented any oversell.

After the load, 12,201 orders were added. Invariant checks (each counts violations, so 0 is a pass):

| Check | Violations |
| --- | ---: |
| Stock equals deliveries minus units on orders that were not cancelled | 0 |
| No negative stock | 0 |
| Every SHIPPED order has one shipment and every shipment a SHIPPED order | 0 |
| Every order has at least one line | 0 |
| Every live row matches its open history version (orders) | 0 |

## Appendix: EXPLAIN ANALYZE with and without each index

The first lines of each plan (MySQL reads the tree from the innermost line outward).

### ix_order_time (SubmittedAt, OrderID): Staff orders grid, first page

Without the index:

```
-> Limit: 51 row(s)  (cost=137464 rows=51) (actual time=69.6..69.8 rows=51 loops=1)
    -> Nested loop left join  (cost=137464 rows=119332) (actual time=69.6..69.8 rows=51 loops=1)
        -> Nested loop inner join  (cost=95698 rows=119332) (actual time=69.6..69.7 rows=51 loops=1)
            -> Nested loop inner join  (cost=53932 rows=119332) (actual time=69.6..69.6 rows=51 loops=1)
                -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=12165 rows=119332) (actual time=69.6..69.6 rows=51 loops=1)
                    -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=12165 rows=119332) (actual time=0.0307..37.5 rows=120357 loop…
                        -> Table scan on h  (cost=12165 rows=119332) (actual time=0.0293..26.8 rows=120357 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=591e-6..628e-6 rows=1 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=89672 rows=51) (actual time=0.0499..0.308 rows=51 loops=1)
    -> Nested loop left join  (cost=89672 rows=51) (actual time=0.049..0.303 rows=51 loops=1)
        -> Nested loop inner join  (cost=59781 rows=51) (actual time=0.0448..0.244 rows=51 loops=1)
            -> Nested loop inner join  (cost=29891 rows=51) (actual time=0.0404..0.138 rows=51 loops=1)
                -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=0.209 rows=51) (actual time=0.032..0.108 rows=51 loops=1)
                    -> Index scan on h using ix_order_time (reverse)  (cost=0.209 rows=51) (actual time=0.0308..0.1 rows=51 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=331e-6..365e-6 rows=1 loops=51)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00185..0.00189 rows=1 loops=51)
```

### ix_order_time (SubmittedAt, OrderID): Staff orders grid, page 1,001 (keyset)

Without the index:

```
-> Limit: 51 row(s)  (cost=77795 rows=51) (actual time=101..101 rows=51 loops=1)
    -> Nested loop left join  (cost=77795 rows=119332) (actual time=101..101 rows=51 loops=1)
        -> Nested loop inner join  (cost=55919 rows=119332) (actual time=101..101 rows=51 loops=1)
            -> Nested loop inner join  (cost=34042 rows=119332) (actual time=101..101 rows=51 loops=1)
                -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=12165 rows=119332) (actual time=101..101 rows=51 loops=1)
                    -> Filter: (((h.SubmittedAt < TIMESTAMP'2026-05-04 20:27:06.570517') or ((h.SubmittedAt = TIMESTAMP'2026-05-04 20:27:06.570517') and (h.Ord…
                        -> Table scan on h  (cost=12165 rows=119332) (actual time=0.0276..49.6 rows=120357 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=991e-6..0.00104 rows=1 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=74816 rows=51) (actual time=0.144..0.431 rows=51 loops=1)
    -> Nested loop left join  (cost=74816 rows=59667) (actual time=0.143..0.425 rows=51 loops=1)
        -> Nested loop inner join  (cost=53932 rows=59667) (actual time=0.139..0.292 rows=51 loops=1)
            -> Nested loop inner join  (cost=33049 rows=59667) (actual time=0.134..0.193 rows=51 loops=1)
                -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=12165 rows=59667) (actual time=0.126..0.146 rows=51 loops=1)
                    -> Index range scan on h using ix_order_time over (SubmittedAt < '2026-05-04 20:27:06.570517') OR (SubmittedAt = '2026-05-04 20:27:06.57051…
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=581e-6..631e-6 rows=1 loops=51)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00163..0.00168 rows=1 loops=51)
```

### ix_order_time (SubmittedAt, OrderID): Orders placed today (dashboard tile)

Without the index:

```
-> Aggregate: sum(l.Quantity), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct h.OrderID)  (cost=23456 rows=1) (actual time=30.5..30.5 rows=1 loops=1)
    -> Nested loop inner join  (cost=21258 rows=21981) (actual time=0.624..29.9 rows=1172 loops=1)
        -> Filter: ((h.SubmittedAt >= TIMESTAMP'2026-11-26 00:00:00') and (h.SubmittedAt < TIMESTAMP'2026-11-27 00:00:00'))  (cost=12165 rows=13256) (actual ti…
            -> Covering index scan on h using ix_order_customer_time  (cost=12165 rows=119332) (actual time=0.1..20.3 rows=120357 loops=1)
        -> Index lookup on l using PRIMARY (OrderID=h.OrderID)  (cost=0.52 rows=1.66) (actual time=0.00124..0.00167 rows=1.72 loops=681)
```

With the index:

```
-> Aggregate: sum(l.Quantity), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct h.OrderID)  (cost=718 rows=1) (actual time=2.96..2.96 rows=1 loops=1)
    -> Nested loop inner join  (cost=605 rows=1129) (actual time=0.0337..2.35 rows=1172 loops=1)
        -> Filter: ((h.SubmittedAt >= TIMESTAMP'2026-11-26 00:00:00') and (h.SubmittedAt < TIMESTAMP'2026-11-27 00:00:00'))  (cost=138 rows=681) (actual time=0…
            -> Covering index range scan on h using ix_order_time over ('2026-11-26 00:00:00.000000' <= SubmittedAt < '2026-11-27 00:00:00.000000')  (cost=138 …
        -> Index lookup on l using PRIMARY (OrderID=h.OrderID)  (cost=0.52 rows=1.66) (actual time=0.00192..0.00248 rows=1.72 loops=681)
```

### ix_order_customer_time (CustomerID, SubmittedAt, OrderID): Customer order history

Without the index:

```
-> Limit: 51 row(s)  (cost=2149 rows=51) (actual time=3.04..3.16 rows=51 loops=1)
    -> Nested loop left join  (cost=2149 rows=2047) (actual time=3.04..3.15 rows=51 loops=1)
        -> Nested loop inner join  (cost=1433 rows=2047) (actual time=3.04..3.07 rows=51 loops=1)
            -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=716 rows=2047) (actual time=3.03..3.03 rows=51 loops=1)
                -> Filter: (h.StatusCode is not null)  (cost=716 rows=2047) (actual time=0.0794..2.64 rows=2047 loops=1)
                    -> Index lookup on h using uq_orderheader_submissionreference (CustomerID=6)  (cost=716 rows=2047) (actual time=0.0787..2.48 rows=2047 loop…
            -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=581e-6..618e-6 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00133..0.00136 rows=0.765 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=2149 rows=51) (actual time=0.125..0.26 rows=51 loops=1)
    -> Nested loop left join  (cost=2149 rows=2047) (actual time=0.124..0.255 rows=51 loops=1)
        -> Nested loop inner join  (cost=1433 rows=2047) (actual time=0.119..0.179 rows=51 loops=1)
            -> Filter: (h.StatusCode is not null)  (cost=716 rows=2047) (actual time=0.113..0.129 rows=51 loops=1)
                -> Index lookup on h using ix_order_customer_time (CustomerID=6) (reverse)  (cost=716 rows=2047) (actual time=0.112..0.123 rows=51 loops=1)
            -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=535e-6..571e-6 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00127..0.00129 rows=0.765 loops=51)
-> Select #2 (subquery in projection; dependent)
```

### ix_order_status_time (StatusCode, SubmittedAt, OrderID): Row count for status CANCELLED

Without the index:

```
-> Aggregate: count(0)  (cost=18132 rows=1) (actual time=26.9..26.9 rows=1 loops=1)
    -> Filter: (h.StatusCode = 'CANCELLED')  (cost=12165 rows=59666) (actual time=0.0947..26.5 rows=7213 loops=1)
        -> Table scan on h  (cost=12165 rows=119332) (actual time=0.0861..18.9 rows=120357 loops=1)
```

With the index:

```
-> Aggregate: count(0)  (cost=2626 rows=1) (actual time=1.35..1.35 rows=1 loops=1)
    -> Covering index lookup on h using ix_order_status_time (StatusCode='CANCELLED')  (cost=1329 rows=12968) (actual time=0.0928..0.996 rows=7213 loops=1)
```

### ix_order_status_time (StatusCode, SubmittedAt, OrderID): Orders filtered by status CANCELLED, first page

Without the index:

```
-> Limit: 51 row(s)  (cost=29835 rows=5.1) (actual time=0.579..2.27 rows=51 loops=1)
    -> Nested loop left join  (cost=29835 rows=5.1) (actual time=0.578..2.26 rows=51 loops=1)
        -> Nested loop inner join  (cost=14918 rows=5.1) (actual time=0.573..2.15 rows=51 loops=1)
            -> Filter: ((h.StatusCode = 'CANCELLED') and (h.CustomerID is not null))  (cost=0.53 rows=5.1) (actual time=0.566..2.04 rows=51 loops=1)
                -> Index scan on h using ix_order_time (reverse)  (cost=0.53 rows=51) (actual time=0.0249..1.93 rows=960 loops=1)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00181..0.00186 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00182..0.00182 rows=0 loops=51)
-> Select #2 (subquery in projection; dependent)
```

With the index:

```
-> Limit: 51 row(s)  (cost=11071 rows=51) (actual time=0.127..0.277 rows=51 loops=1)
    -> Nested loop left join  (cost=11071 rows=12968) (actual time=0.126..0.273 rows=51 loops=1)
        -> Nested loop inner join  (cost=6532 rows=12968) (actual time=0.123..0.21 rows=51 loops=1)
            -> Filter: (h.CustomerID is not null)  (cost=1994 rows=12968) (actual time=0.117..0.135 rows=51 loops=1)
                -> Index lookup on h using ix_order_status_time (StatusCode='CANCELLED') (reverse)  (cost=1994 rows=12968) (actual time=0.116..0.129 rows=51 lo…
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00119..0.00123 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00106..0.00106 rows=0 loops=51)
-> Select #2 (subquery in projection; dependent)
```

### ix_shipment_time (DispatchedAt, OrderID): Shipped today (dashboard tile)

Without the index:

```
-> Aggregate: sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost))), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct sh.OrderID)  (cost=21944 …
    -> Nested loop inner join  (cost=19878 rows=20656) (actual time=0.0531..29.2 rows=762 loops=1)
        -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-11-26 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-11-27 00:00:00'))  (cost=11334 rows=12457) (actua…
            -> Table scan on sh  (cost=11334 rows=112139) (actual time=0.0423..20 rows=112349 loops=1)
        -> Index lookup on l using PRIMARY (OrderID=sh.OrderID)  (cost=0.52 rows=1.66) (actual time=0.00113..0.00158 rows=1.61 loops=472)
```

With the index:

```
-> Aggregate: sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost))), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct sh.OrderID)  (cost=498 ro…
    -> Nested loop inner join  (cost=420 rows=783) (actual time=0.0226..1.05 rows=762 loops=1)
        -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-11-26 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-11-27 00:00:00'))  (cost=96.2 rows=472) (actual t…
            -> Covering index range scan on sh using ix_shipment_time over ('2026-11-26 00:00:00.000000' <= DispatchedAt < '2026-11-27 00:00:00.000000')  (cost…
        -> Index lookup on l using PRIMARY (OrderID=sh.OrderID)  (cost=0.52 rows=1.66) (actual time=0.00106..0.00143 rows=1.61 loops=472)
```

### ix_shipment_time (DispatchedAt, OrderID): Monthly shipped sales, one month

Without the index:

```
-> Group aggregate: count(distinct sh.OrderID), sum((l.Quantity * l.AcceptedUnitPrice)), sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost)))  (cost=…
    -> Nested loop inner join  (cost=38199 rows=92973) (actual time=30.7..62 rows=11795 loops=1)
        -> Nested loop inner join  (cost=25662 rows=56070) (actual time=30.7..45.8 rows=7089 loops=1)
            -> Sort: month  (cost=11334 rows=112139) (actual time=30.6..31.3 rows=7089 loops=1)
                -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-10-01 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-11-01 00:00:00'))  (cost=11334 rows=11213…
                    -> Table scan on sh  (cost=11334 rows=112139) (actual time=0.0455..19.1 rows=112349 loops=1)
            -> Filter: (h.StatusCode = 'SHIPPED')  (cost=0.25 rows=0.5) (actual time=0.0017..0.00182 rows=1 loops=7089)
                -> Single-row index lookup on h using PRIMARY (OrderID=sh.OrderID)  (cost=0.25 rows=1) (actual time=0.00148..0.00152 rows=1 loops=7089)
```

With the index:

```
-> Group aggregate: count(distinct sh.OrderID), sum((l.Quantity * l.AcceptedUnitPrice)), sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost)))  (cost=…
    -> Nested loop inner join  (cost=10881 rows=10082) (actual time=5.82..44.5 rows=11795 loops=1)
        -> Nested loop inner join  (cost=6710 rows=6080) (actual time=5.81..24.1 rows=7089 loops=1)
            -> Sort: month  (cost=2454 rows=12160) (actual time=5.79..6.48 rows=7089 loops=1)
                -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-10-01 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-11-01 00:00:00'))  (cost=2454 rows=12160)…
                    -> Covering index range scan on sh using ix_shipment_time over ('2026-10-01 00:00:00.000000' <= DispatchedAt < '2026-11-01 00:00:00.000000'…
            -> Filter: (h.StatusCode = 'SHIPPED')  (cost=0.25 rows=0.5) (actual time=0.00206..0.00221 rows=1 loops=7089)
                -> Single-row index lookup on h using PRIMARY (OrderID=sh.OrderID)  (cost=0.25 rows=1) (actual time=0.00181..0.00187 rows=1 loops=7089)
```

### ix_<history>_record (root key, HistoryID) on the order history tables: Order audit timeline

Without the index:

```
-> Nested loop left join  (cost=114731 rows=34.5) (actual time=647..647 rows=19 loops=1)
    -> Sort: a.EventTime, a.TableName, a.HistoryID, a.`Attribute`  (cost=114697..114697 rows=34.5) (actual time=647..647 rows=19 loops=1)
        -> Table scan on a  (cost=114673..114676 rows=34.5) (actual time=647..647 rows=19 loops=1)
            -> Union all materialize  (cost=114673..114673 rows=34.5) (actual time=647..647 rows=19 loops=1)
                -> Filter: (0 <> (case a.`Attribute` when 'CustomerID' then (not((cast(c.CustomerID as char charset binary) <=> cast(p.CustomerID as char chars…
                    -> Inner hash join (no condition)  (cost=25219 rows=22.6) (actual time=226..226 rows=36 loops=1)
                        -> Table scan on a  (cost=1.42..3.85 rows=12) (actual time=0.0325..0.0345 rows=12 loops=1)
                            -> Union all materialize  (cost=1.2..1.2 rows=12) (actual time=0.0304..0.0304 rows=12 loops=1)
```

With the index:

```
-> Nested loop left join  (cost=98.3 rows=39.2) (actual time=0.255..0.265 rows=19 loops=1)
    -> Sort: a.EventTime, a.TableName, a.HistoryID, a.`Attribute`  (cost=59..59 rows=39.2) (actual time=0.249..0.252 rows=19 loops=1)
        -> Table scan on a  (cost=31.4..34.3 rows=39.2) (actual time=0.228..0.233 rows=19 loops=1)
            -> Union all materialize  (cost=31.3..31.3 rows=39.2) (actual time=0.227..0.227 rows=19 loops=1)
                -> Filter: (0 <> (case a.`Attribute` when 'CustomerID' then (not((cast(c.CustomerID as char charset binary) <=> cast(p.CustomerID as char chars…
                    -> Inner hash join (no condition)  (cost=12.4 rows=32.4) (actual time=0.0559..0.0675 rows=36 loops=1)
                        -> Table scan on a  (cost=1.42..3.85 rows=12) (actual time=0.00834..0.0103 rows=12 loops=1)
                            -> Union all materialize  (cost=1.2..1.2 rows=12) (actual time=0.00749..0.00749 rows=12 loops=1)
```
