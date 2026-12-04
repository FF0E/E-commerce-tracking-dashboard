# Performance study

Database `ecommerce_perf` on MySQL 8.4.13, InnoDB buffer pool 128 MB (the default), measured 2026-12-04 21:52 UTC from a client on the same host (Linux, 4 CPUs). Orders run from 2025-06-04 to 2026-12-04. Each read timing is the median of 5 warm runs.

## 1. Data volume

| Table | Rows | Data and indexes (MB) |
| --- | ---: | ---: |
| OrderHeader | 120,357 | 39.1 |
| OrderLine | 200,351 | 20.5 |
| Shipment | 112,355 | 11.0 |
| Product | 243 | 0.1 |
| UserAccount | 2,005 | 1.7 |
| StockAdjustment | 3,243 | 0.7 |
| RejectedOperation | 16 | 0.0 |
| All 11 history tables | 550,956 | 180.9 |
| Audit grid rows (one per changed attribute) | 2,484,334 |  |

## 2. Read paths

Each grid query below is the exact SQL the application builds (taken from `app/grids.py`), including the extra row that tells the page whether another page exists. The plan column names each table, its access type and index.

| Query | Median ms | Rows | Rows read | Plan |
| --- | ---: | ---: | ---: | --- |
| Staff orders grid, first page | 1.7 | 51 | 435 | h index ix_order_time; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Customer order history (busiest customer) | 1.1 | 51 | 398 | c const PRIMARY; h ref ix_order_customer_time; s eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders filtered by status CANCELLED | 1.0 | 51 | 432 | s const PRIMARY; h ref ix_order_status_time; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders for one day and one state | 1.7 | 51 | 851 | h range ix_order_time; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY; l ref PRIMARY |
| Orders containing a category | 2.2 | 51 | 1,804 | h index ix_order_time; cl ref PRIMARY; cp eq_ref PRIMARY; s eq_ref PRIMARY; c eq_ref PRIMARY; sh eq_ref PRIMARY (and 1 more) |
| Row count for status CANCELLED (separate request) | 0.9 | 1 | 7,213 | h ref ix_order_status_time |
| Monthly shipped sales (RQ-03), one month | 31.4 | 1 | 39,393 | sh range ix_shipment_time; h eq_ref PRIMARY; l ref PRIMARY [filesort] |
| Monthly shipped sales (RQ-03), year to date | 331 | 12 | 418,251 | h ref ix_order_status_time; sh eq_ref PRIMARY; l ref PRIMARY [filesort, temporary table] |
| Order audit timeline (one order, all its tables) | 3.8 | 19 | 62 | a ALL; c ref ix_orderheaderhistory_record; p eq_ref PRIMARY; c ref ix_orderlinehistory_record; c ref ix_shipmenthistory_record; u eq_ref PRIMARY [filesort, temporary table] |
| Audit grid default view (today's UI changes) | 4.9 | 0 | 25 | a ALL; c range ix_orderheaderhistory_source; p eq_ref PRIMARY; c range ix_orderlinehistory_source; c range ix_shipmenthistory_source; c range ix_producthistory_source (and 9 more) [filesort, temporary table] |
| Low stock list | 0.9 | 5 | 478 | p ALL; i eq_ref PRIMARY [filesort, temporary table] |
| Rejected operations, first page | 1.0 | 16 | 38 | x ALL; u eq_ref PRIMARY; e eq_ref PRIMARY; ep eq_ref PRIMARY [filesort] |

## 3. Each index, with and without it

An index is made invisible to the optimizer for the measurement (an instant metadata change; the index is still maintained) and made visible again straight after. Rows read shows the work the index saves.

| Index | Query | Without (ms) | With (ms) | Rows read without | Rows read with | Faster |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| ix_order_time (SubmittedAt, OrderID) | Staff orders grid, first page | 49.4 | 1.6 | 120,743 | 435 | 32x |
| ix_order_time (SubmittedAt, OrderID) | Staff orders grid, page 1,001 (keyset) | 40.5 | 1.3 | 120,737 | 429 | 31x |
| ix_order_time (SubmittedAt, OrderID) | Orders placed today (dashboard tile) | 18.2 | 1.8 | 122,210 | 2,535 | 10x |
| ix_order_customer_time (CustomerID, SubmittedAt, OrderID) | Customer order history | 4.9 | 1.2 | 2,397 | 398 | 4x |
| ix_order_status_time (StatusCode, SubmittedAt, OrderID) | Row count for status CANCELLED | 15.7 | 1.3 | 120,360 | 7,213 | 12x |
| ix_order_status_time (StatusCode, SubmittedAt, OrderID) | Orders filtered by status CANCELLED, first page | 2.4 | 1.4 | 1,414 | 432 | 2x |
| ix_shipment_time (DispatchedAt, OrderID) | Shipped today (dashboard tile) | 18.2 | 1.7 | 113,614 | 1,730 | 11x |
| ix_shipment_time (DispatchedAt, OrderID) | Monthly shipped sales, one month | 43.1 | 45.9 | 143,287 | 39,393 | 1x |
| ix_<history>_record (root key, HistoryID) on the order history tables | Order audit timeline | 541 | 3.3 | 1,091,384 | 62 | 165x |

## 4. Paging deep into the orders grid

OFFSET has to walk past every skipped row, so its cost grows with the page number. Keyset paging starts right after the last row the browser already has, so every page costs the same.

| Page | Rows skipped | OFFSET (ms) | Keyset (ms) | Rows read, OFFSET | Rows read, keyset |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0 | 1.1 | 0.9 | 435 | 435 |
| 10 | 450 | 1.8 | 1.5 | 1,808 | 434 |
| 100 | 4,950 | 55.8 | 1.5 | 131,248 | 435 |
| 1,000 | 49,950 | 132 | 2.0 | 226,077 | 436 |
| 2,000 | 99,950 | 211 | 1.5 | 331,592 | 431 |

## 5. Design choices in the grids and the audit view

Alternatives that take seconds were run once rather than five times.

| Question | Chosen design | ms | Alternative | ms |
| --- | --- | ---: | --- | ---: |
| Order value for one grid page | Correlated subqueries for the 51 rows on the page | 1.3 | Join the summary view, which totals every order first | 521 |
| Orders containing ELECTRONICS, first page | EXISTS checked per order while walking ix_order_time (NO_SEMIJOIN) | 2.3 | Optimizer's semijoin: collect and sort every matching order, then take 51 | 177 |
| Orders containing TOYS, first page | EXISTS checked per order while walking ix_order_time (NO_SEMIJOIN) | 2.5 | Optimizer's semijoin: collect and sort every matching order, then take 51 | 180 |
| Audit timeline for one order | Typed RootID and RootCode columns (pushed into each table) | 2.9 | One RootID column mixing numbers and text (first version) | 7524 |
| Audit timeline for one order | Pointer form (PrevHistoryID join) | 2.4 | LAG() window form | 4.0 |
| Count of the intraday changes since the backfill (7,946 attribute rows) | Pointer form (date range pushed into each table) | 27.2 | LAG() window form (each table windowed in full) | 13881 |
| Audit grid opening view | Default filter: today's UI changes | 3.6 | No filter (every change ever, sorted) | 6968 |

## 6. Quarterly revenue and profit: operational database against the warehouse

The warehouse fact table has 186,999 rows (one per shipped order line).

| Query | Median ms | Rows |
| --- | ---: | ---: |
| MySQL operational database, by quarter and state, joined at query time | 615 | 357 |
| DuckDB fact table, by quarter and state | 17.0 | 357 |
| DuckDB fact table, by quarter and Census region | 18.3 | 28 |
| DuckDB pre-built aggregate (what the report reads) | 0.8 | 28 |

Intraday sweeps recorded in the warehouse log (extract, load, merge, reconcile and publish):

| Sweep | Rows extracted | Seconds | Reconciliation |
| ---: | ---: | ---: | --- |
| 1 | 546,198 | 5.97 | MATCH |
| 2 | 547,624 | 5.14 | MATCH |
| 3 | 998 | 0.79 | MATCH |

Each sweep re-reads the two minutes before the previous watermark, to catch transactions that committed late. The sweeps that ran within two minutes of the bulk backfill therefore read it again; the merge only applies versions newer than the ones it holds, so they changed nothing and still reconciled. Once that window had passed the backfill, a sweep read only the new changes.

## 7. End to end through the web application

The same requests the browser sends, through Flask (sign-in check, entitlement check, query, JSON), timed in process, before the write load below adds thousands of orders to today.

| Request | Endpoint | HTTP | Median ms |
| --- | --- | ---: | ---: |
| Dashboard for today | /api/dashboard | 200 | 87.7 |
| Orders grid, first page | /api/grids/orders/rows | 200 | 8.9 |
| Order detail | /api/orders/2 | 200 | 17.6 |
| Audit timeline for one order | /api/audit/record | 200 | 9.9 |

## 8. Writes under load

Every write goes through the public procedures with its own database session, exactly as the application calls them. A deadlock or lock wait timeout is retried once, as the application does.

| Workload | Succeeded | Per second | p50 ms | p95 ms | Retried | Rejected |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sequential batch, 1 connection | 300 | 244 | 3.8 | 6.1 | 0 | 0 |
| 8 customers placing orders at once | 10382 | 519 | 13.4 | 29.0 | 0 | 0 |
| 2 staff members working the same queue meanwhile | 2876 | 144 | 9.6 | 18.0 | 0 | 476 |
| 1 reader paging the orders grid meanwhile | 7387 | 369 | 1.9 | 6.7 | 0 | 0 |
| 8 connections buying the last 200 units of one product | 200 | 264 | 20.0 | 25.9 | 0 | 24 |

Rejections by code: conflict:status 476, conflict:insufficient_stock 24. In the queue test the two staff members often pick the same order; the second one gets `conflict:status`, as a person with a stale screen would. In the hot row test the sale stops at exactly 200 units: 200 orders succeeded and the final stock is 0, so the row lock prevented any oversell.

After the load, 10,582 orders were added. Invariant checks (each counts violations, so 0 is a pass):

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
-> Limit: 51 row(s)  (cost=137200 rows=51) (actual time=67.9..68.1 rows=51 loops=1)
    -> Nested loop left join  (cost=137200 rows=119102) (actual time=67.9..68.1 rows=51 loops=1)
        -> Nested loop inner join  (cost=95514 rows=119102) (actual time=67.9..68 rows=51 loops=1)
            -> Nested loop inner join  (cost=53828 rows=119102) (actual time=67.8..67.9 rows=51 loops=1)
                -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=12142 rows=119102) (actual time=67.8..67.8 rows=51 loops=1)
                    -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=12142 rows=119102) (actual time=0.0386..36.5 rows=120357 loop…
                        -> Table scan on h  (cost=12142 rows=119102) (actual time=0.0371..27 rows=120357 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=812e-6..852e-6 rows=1 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=89499 rows=51) (actual time=0.0802..0.342 rows=51 loops=1)
    -> Nested loop left join  (cost=89499 rows=51) (actual time=0.0792..0.337 rows=51 loops=1)
        -> Nested loop inner join  (cost=59666 rows=51) (actual time=0.074..0.271 rows=51 loops=1)
            -> Nested loop inner join  (cost=29833 rows=51) (actual time=0.069..0.174 rows=51 loops=1)
                -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=0.122 rows=51) (actual time=0.0293..0.111 rows=51 loops=1)
                    -> Index scan on h using ix_order_time (reverse)  (cost=0.122 rows=51) (actual time=0.028..0.103 rows=51 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=388e-6..428e-6 rows=1 loops=51)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00163..0.00167 rows=1 loops=51)
```

### ix_order_time (SubmittedAt, OrderID): Staff orders grid, page 1,001 (keyset)

Without the index:

```
-> Limit: 51 row(s)  (cost=77646 rows=51) (actual time=68.3..68.5 rows=51 loops=1)
    -> Nested loop left join  (cost=77646 rows=119102) (actual time=68.3..68.5 rows=51 loops=1)
        -> Nested loop inner join  (cost=55811 rows=119102) (actual time=68.3..68.4 rows=51 loops=1)
            -> Nested loop inner join  (cost=33977 rows=119102) (actual time=68.3..68.3 rows=51 loops=1)
                -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=12142 rows=119102) (actual time=68.2..68.2 rows=51 loops=1)
                    -> Filter: (((h.SubmittedAt < TIMESTAMP'2026-05-16 14:22:29.279455') or ((h.SubmittedAt = TIMESTAMP'2026-05-16 14:22:29.279455') and (h.Ord…
                        -> Table scan on h  (cost=12142 rows=119102) (actual time=0.0455..31.8 rows=120357 loops=1)
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=0.00132..0.00136 rows=1 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=74672 rows=51) (actual time=0.133..0.271 rows=51 loops=1)
    -> Nested loop left join  (cost=74672 rows=59552) (actual time=0.132..0.267 rows=51 loops=1)
        -> Nested loop inner join  (cost=53829 rows=59552) (actual time=0.128..0.212 rows=51 loops=1)
            -> Nested loop inner join  (cost=32986 rows=59552) (actual time=0.125..0.157 rows=51 loops=1)
                -> Filter: ((h.StatusCode is not null) and (h.CustomerID is not null))  (cost=12142 rows=59552) (actual time=0.118..0.131 rows=51 loops=1)
                    -> Index range scan on h using ix_order_time over (SubmittedAt < '2026-05-16 14:22:29.279455') OR (SubmittedAt = '2026-05-16 14:22:29.27945…
                -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=304e-6..332e-6 rows=1 loops=51)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=884e-6..911e-6 rows=1 loops=51)
```

### ix_order_time (SubmittedAt, OrderID): Orders placed today (dashboard tile)

Without the index:

```
-> Aggregate: sum(l.Quantity), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct h.OrderID)  (cost=23258 rows=1) (actual time=24..24 rows=1 loops=1)
    -> Nested loop inner join  (cost=21056 rows=22019) (actual time=0.333..23.5 rows=1168 loops=1)
        -> Filter: ((h.SubmittedAt >= TIMESTAMP'2026-12-04 00:00:00') and (h.SubmittedAt < TIMESTAMP'2026-12-05 00:00:00'))  (cost=12142 rows=13231) (actual ti…
            -> Covering index scan on h using ix_order_customer_time  (cost=12142 rows=119102) (actual time=0.0928..16.2 rows=120357 loops=1)
        -> Index lookup on l using PRIMARY (OrderID=h.OrderID)  (cost=0.507 rows=1.66) (actual time=919e-6..0.00121 rows=1.71 loops=683)
```

With the index:

```
-> Aggregate: sum(l.Quantity), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct h.OrderID)  (cost=536 rows=1) (actual time=1.59..1.59 rows=1 loops=1)
    -> Nested loop inner join  (cost=422 rows=1137) (actual time=0.0499..1.24 rows=1168 loops=1)
        -> Filter: ((h.SubmittedAt >= TIMESTAMP'2026-12-04 00:00:00') and (h.SubmittedAt < TIMESTAMP'2026-12-05 00:00:00'))  (cost=138 rows=683) (actual time=0…
            -> Covering index range scan on h using ix_order_time over ('2026-12-04 00:00:00.000000' <= SubmittedAt < '2026-12-05 00:00:00.000000')  (cost=138 …
        -> Index lookup on l using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1.66) (actual time=932e-6..0.00124 rows=1.71 loops=683)
```

### ix_order_customer_time (CustomerID, SubmittedAt, OrderID): Customer order history

Without the index:

```
-> Limit: 51 row(s)  (cost=2151 rows=51) (actual time=2.49..2.57 rows=51 loops=1)
    -> Nested loop left join  (cost=2151 rows=2049) (actual time=2.48..2.57 rows=51 loops=1)
        -> Nested loop inner join  (cost=1434 rows=2049) (actual time=2.48..2.51 rows=51 loops=1)
            -> Sort: h.SubmittedAt DESC, h.OrderID DESC  (cost=717 rows=2049) (actual time=2.47..2.47 rows=51 loops=1)
                -> Filter: (h.StatusCode is not null)  (cost=717 rows=2049) (actual time=0.0693..2.16 rows=2049 loops=1)
                    -> Index lookup on h using uq_orderheader_submissionreference (CustomerID=6)  (cost=717 rows=2049) (actual time=0.0687..2.03 rows=2049 loop…
            -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=461e-6..488e-6 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00101..0.00103 rows=0.765 loops=51)
```

With the index:

```
-> Limit: 51 row(s)  (cost=2151 rows=51) (actual time=0.0984..0.209 rows=51 loops=1)
    -> Nested loop left join  (cost=2151 rows=2049) (actual time=0.0974..0.205 rows=51 loops=1)
        -> Nested loop inner join  (cost=1434 rows=2049) (actual time=0.093..0.136 rows=51 loops=1)
            -> Filter: (h.StatusCode is not null)  (cost=717 rows=2049) (actual time=0.0852..0.1 rows=51 loops=1)
                -> Index lookup on h using ix_order_customer_time (CustomerID=6) (reverse)  (cost=717 rows=2049) (actual time=0.0838..0.0944 rows=51 loops=1)
            -> Single-row index lookup on s using PRIMARY (StatusCode=h.StatusCode)  (cost=0.25 rows=1) (actual time=456e-6..490e-6 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00116..0.00118 rows=0.765 loops=51)
-> Select #2 (subquery in projection; dependent)
```

### ix_order_status_time (StatusCode, SubmittedAt, OrderID): Row count for status CANCELLED

Without the index:

```
-> Aggregate: count(0)  (cost=16113 rows=1) (actual time=23.4..23.4 rows=1 loops=1)
    -> Filter: (h.StatusCode = 'CANCELLED')  (cost=12142 rows=39701) (actual time=0.0629..23.1 rows=7212 loops=1)
        -> Table scan on h  (cost=12142 rows=119102) (actual time=0.0548..16.5 rows=120357 loops=1)
```

With the index:

```
-> Aggregate: count(0)  (cost=3215 rows=1) (actual time=1.11..1.11 rows=1 loops=1)
    -> Covering index lookup on h using ix_order_status_time (StatusCode='CANCELLED')  (cost=1628 rows=15876) (actual time=0.0692..0.815 rows=7212 loops=1)
```

### ix_order_status_time (StatusCode, SubmittedAt, OrderID): Orders filtered by status CANCELLED, first page

Without the index:

```
-> Limit: 51 row(s)  (cost=19852 rows=5.1) (actual time=0.407..1.8 rows=51 loops=1)
    -> Nested loop left join  (cost=19852 rows=5.1) (actual time=0.406..1.79 rows=51 loops=1)
        -> Nested loop inner join  (cost=9927 rows=5.1) (actual time=0.4..1.71 rows=51 loops=1)
            -> Filter: ((h.StatusCode = 'CANCELLED') and (h.CustomerID is not null))  (cost=1.05 rows=5.1) (actual time=0.391..1.62 rows=51 loops=1)
                -> Index scan on h using ix_order_time (reverse)  (cost=1.05 rows=51) (actual time=0.0255..1.52 rows=1032 loops=1)
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00158..0.00163 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00132..0.00132 rows=0 loops=51)
-> Select #2 (subquery in projection; dependent)
```

With the index:

```
-> Limit: 51 row(s)  (cost=13398 rows=51) (actual time=0.119..0.288 rows=51 loops=1)
    -> Nested loop left join  (cost=13398 rows=15876) (actual time=0.118..0.283 rows=51 loops=1)
        -> Nested loop inner join  (cost=7841 rows=15876) (actual time=0.113..0.213 rows=51 loops=1)
            -> Filter: (h.CustomerID is not null)  (cost=2284 rows=15876) (actual time=0.104..0.128 rows=51 loops=1)
                -> Index lookup on h using ix_order_status_time (StatusCode='CANCELLED') (reverse)  (cost=2284 rows=15876) (actual time=0.103..0.121 rows=51 lo…
            -> Single-row index lookup on c using PRIMARY (CustomerID=h.CustomerID)  (cost=0.25 rows=1) (actual time=0.00139..0.00143 rows=1 loops=51)
        -> Single-row index lookup on sh using PRIMARY (OrderID=h.OrderID)  (cost=0.25 rows=1) (actual time=0.00119..0.00119 rows=0 loops=51)
-> Select #2 (subquery in projection; dependent)
```

### ix_shipment_time (DispatchedAt, OrderID): Shipped today (dashboard tile)

Without the index:

```
-> Aggregate: sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost))), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct sh.OrderID)  (cost=21846 …
    -> Nested loop inner join  (cost=19769 rows=20777) (actual time=0.068..34.7 rows=783 loops=1)
        -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-12-04 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-12-05 00:00:00'))  (cost=11358 rows=12484) (actua…
            -> Table scan on sh  (cost=11358 rows=112380) (actual time=0.0536..25.2 rows=112355 loops=1)
        -> Index lookup on l using PRIMARY (OrderID=sh.OrderID)  (cost=0.507 rows=1.66) (actual time=0.00131..0.00173 rows=1.66 loops=473)
```

With the index:

```
-> Aggregate: sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost))), sum((l.Quantity * l.AcceptedUnitPrice)), count(distinct sh.OrderID)  (cost=494 ro…
    -> Nested loop inner join  (cost=415 rows=787) (actual time=0.0236..0.849 rows=783 loops=1)
        -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-12-04 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-12-05 00:00:00'))  (cost=96.5 rows=473) (actual t…
            -> Covering index range scan on sh using ix_shipment_time over ('2026-12-04 00:00:00.000000' <= DispatchedAt < '2026-12-05 00:00:00.000000')  (cost…
        -> Index lookup on l using PRIMARY (OrderID=sh.OrderID)  (cost=0.508 rows=1.66) (actual time=880e-6..0.00124 rows=1.66 loops=473)
```

### ix_shipment_time (DispatchedAt, OrderID): Monthly shipped sales, one month

Without the index:

```
-> Group aggregate: count(distinct sh.OrderID), sum((l.Quantity * l.AcceptedUnitPrice)), sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost)))  (cost=…
    -> Nested loop inner join  (cost=38235 rows=93513) (actual time=28.6..62.7 rows=14003 loops=1)
        -> Nested loop inner join  (cost=25717 rows=56190) (actual time=28.6..44 rows=8463 loops=1)
            -> Sort: month  (cost=11358 rows=112380) (actual time=28.6..29.3 rows=8463 loops=1)
                -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-11-01 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-12-01 00:00:00'))  (cost=11358 rows=11238…
                    -> Table scan on sh  (cost=11358 rows=112380) (actual time=0.0746..16.5 rows=112355 loops=1)
            -> Filter: (h.StatusCode = 'SHIPPED')  (cost=0.25 rows=0.5) (actual time=0.00142..0.00153 rows=1 loops=8463)
                -> Single-row index lookup on h using PRIMARY (OrderID=sh.OrderID)  (cost=0.25 rows=1) (actual time=0.00124..0.00127 rows=1 loops=8463)
```

With the index:

```
-> Group aggregate: count(distinct sh.OrderID), sum((l.Quantity * l.AcceptedUnitPrice)), sum((l.Quantity * (l.AcceptedUnitPrice - l.AcceptedUnitCost)))  (cost=…
    -> Nested loop inner join  (cost=14085 rows=13189) (actual time=5.5..43.8 rows=14003 loops=1)
        -> Nested loop inner join  (cost=8746 rows=7925) (actual time=5.48..24.4 rows=8463 loops=1)
            -> Sort: month  (cost=3199 rows=15850) (actual time=5.39..6.18 rows=8463 loops=1)
                -> Filter: ((sh.DispatchedAt >= TIMESTAMP'2026-11-01 00:00:00') and (sh.DispatchedAt < TIMESTAMP'2026-12-01 00:00:00'))  (cost=3199 rows=15850)…
                    -> Covering index range scan on sh using ix_shipment_time over ('2026-11-01 00:00:00.000000' <= DispatchedAt < '2026-12-01 00:00:00.000000'…
            -> Filter: (h.StatusCode = 'SHIPPED')  (cost=0.25 rows=0.5) (actual time=0.00178..0.00191 rows=1 loops=8463)
                -> Single-row index lookup on h using PRIMARY (OrderID=sh.OrderID)  (cost=0.25 rows=1) (actual time=0.00159..0.00163 rows=1 loops=8463)
```

### ix_<history>_record (root key, HistoryID) on the order history tables: Order audit timeline

Without the index:

```
-> Nested loop left join  (cost=113820 rows=34.3) (actual time=728..728 rows=19 loops=1)
    -> Sort: a.EventTime, a.TableName, a.HistoryID, a.`Attribute`  (cost=113785..113785 rows=34.3) (actual time=728..728 rows=19 loops=1)
        -> Table scan on a  (cost=113761..113764 rows=34.3) (actual time=728..728 rows=19 loops=1)
            -> Union all materialize  (cost=113761..113761 rows=34.3) (actual time=728..728 rows=19 loops=1)
                -> Filter: (0 <> (case a.`Attribute` when 'CustomerID' then (not((cast(c.CustomerID as char charset binary) <=> cast(p.CustomerID as char chars…
                    -> Inner hash join (no condition)  (cost=24742 rows=22.5) (actual time=357..357 rows=36 loops=1)
                        -> Table scan on a  (cost=1.42..3.85 rows=12) (actual time=0.0309..0.0335 rows=12 loops=1)
                            -> Union all materialize  (cost=1.2..1.2 rows=12) (actual time=0.0292..0.0292 rows=12 loops=1)
```

With the index:

```
-> Nested loop left join  (cost=99.3 rows=39.2) (actual time=0.244..0.253 rows=19 loops=1)
    -> Sort: a.EventTime, a.TableName, a.HistoryID, a.`Attribute`  (cost=59..59 rows=39.2) (actual time=0.238..0.241 rows=19 loops=1)
        -> Table scan on a  (cost=31.4..34.3 rows=39.2) (actual time=0.217..0.222 rows=19 loops=1)
            -> Union all materialize  (cost=31.3..31.3 rows=39.2) (actual time=0.216..0.216 rows=19 loops=1)
                -> Filter: (0 <> (case a.`Attribute` when 'CustomerID' then (not((cast(c.CustomerID as char charset binary) <=> cast(p.CustomerID as char chars…
                    -> Inner hash join (no condition)  (cost=12.4 rows=32.4) (actual time=0.0556..0.0658 rows=36 loops=1)
                        -> Table scan on a  (cost=1.42..3.85 rows=12) (actual time=0.00907..0.0108 rows=12 loops=1)
                            -> Union all materialize  (cost=1.2..1.2 rows=12) (actual time=0.008..0.008 rows=12 loops=1)
```
