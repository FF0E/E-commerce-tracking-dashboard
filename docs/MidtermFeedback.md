# Midterm Feedback and Responses

The professor's questions from the midterm evaluation, our written answers at the time, and what changed for the final project.

1. Every public procedure receives p_actor as a parameter and checks that account's role — but nothing ties p_actor to the MySQL session, and your one runtime account can call any procedure with any actor ID. Connected as the runtime account, I call sp_create_account with the seeded administrator's ID. What happens, and what in the database could ever detect it? Where exactly does actor authentication live in the system you are actually submitting?

If the inputs are valid, the account is created. The audit records the administrator ID that was provided, but it cannot detect impersonation. Login checks were planned for Flask, which is for our final project.

**Final project:** The database now issues a session when a person signs in (`sp_open_session`, after the backend checks the password hash), and every public procedure resolves the person from that session; `p_actor` is gone. The runtime account can no longer act as the administrator by passing an ID: a forged token, or a real token presented by another MySQL account, is refused and logged (T-52). History records both the person and the MySQL account that acted for them (T-53).

2. Your procedures also take p_time from the caller and check only that it isn't NULL. I submit an order dated last month, or cancel one "before" it shipped. What breaks — in the audit ordering, the dispatch-timestamp check (T-25), or the monthly sales view — and why is the audit clock trusted input?

Backdated times can affect the order in which audits and monthly reports are processed. T-25 blocks dispatch before readiness and does not allow cancellations before order submission. Although we designed the backend to provide UTC time, the database currently relies on user input.

**Final project:** Procedures no longer take `p_time`. Every time comes from the database clock (`UTC_TIMESTAMP(6)`), so a caller cannot backdate an order, a dispatch, or a cancellation (T-10 checks that the submission time comes from the database).

3. Your evidence file says the tested source was local tag review-7 (commit 4fe686e, Oct 24), and "not a published GitHub release." The v1.0.0 tag points at the Oct 25 merge, 7dfe52c. Has the tagged commit ever been built and verified end-to-end? If we build v1.0.0 live now, what should the verification counts be — and if they differ from 46 + 10 + 56, which commit is wrong?

We built and tested version 1.0.0, which passed all checks. Both versions produced the same results. The evidence file documents the earlier version.

**Final project:** For the final we build the release tag itself with `--source .` and run every test suite on that build; `docs/evidence/test-results.txt` records the tag and commit it was built from.

4. Your README lists the acceptance tests that have NOT run: HTTP ownership filters, CSRF, crash recovery, backup restoration, larger performance workloads. The dashboard is the product's name — so what, precisely, has been demonstrated about the dashboard? Which one of those unrun tests is most likely to fail first, and why?

A working dashboard is planned for the final project. We consider performance to be the biggest risk because we have not tested larger workloads.

**Final project:** The dashboard and its drill-down grids are built, and the HTTP layer is tested, including ownership filters (T-30) and CSRF (T-46). Performance is measured on 120,000 generated orders (`docs/evidence/performance-study.md`, T-50). Crash recovery (T-44) and backup restoration (T-45) have now been run too (`docs/evidence/crash-recovery.txt`, `docs/evidence/backup-restore.txt`).

5. Two customers check out the last unit of the same product at the same instant (your T-37). Walk it statement by statement: which row is locked, in what order are the order lines processed, and what does the loser receive — a conflict: error, a rollback, or a partial order? Then the same question for dispatch racing cancellation (T-39).

First, the system locks the customer account, then processes products by ProductID. It locks each product row before inventory. The second checkout receives a "conflict:insufficient_stock" error and rolls back completely. Dispatch and cancellation lock the order row, so only one succeeds, while the other receives a "conflict:status" error.

**Final project:** Unchanged. The performance study also ran eight connections buying the last 200 units of one product: exactly 200 orders succeeded and the stock ended at zero.

Further questions:

6. Why is shipment the system's only trigger? If a Shipment row is inserted for an order that is not READY_TO_SHIP, the trigger SIGNALs — trace the transaction: does the Shipment insert survive? Is that the behavior the TDD specifies?

Most rules are managed through procedures. The shipment trigger ensures that orders are ready for shipping. As specified in the TDD, invalid inserts fail and roll back.

**Final project:** Unchanged for shipments. The final adds the generated history triggers (one set per audited table) and a status guard trigger that rejects any status change not listed in the workflow metadata.

7. Replay safety (T-17/T-33): a retried order submission with the same reference but different lines returns what — the original order, or an error (T-34)? Defend that choice for a real checkout retry after a timeout.

It returns a conflict reference. This prevents a changed order from being treated as the original order. When retrying, use the same reference and identical order details.

**Final project:** Unchanged.

8. Cancellation restores stock (T-26) and a repeat cancellation changes nothing (T-27). What state records that the restore already happened, so a third path — say a shipment correction (T-29) — cannot restore it again?

The CANCELLED status prevents repeated stock restoration. A shipment correction only updates shipped orders and does not change inventory.

**Final project:** Unchanged.

9. sp_append_audit silently LEAVEs when old = new (IF p_old ⇔ p_new THEN LEAVE). Name one real change that produces no audit row because of that rule, and defend the silence.

Changing a tracking number without changing the carrier does not produce a carrier audit entry. Only the changed tracking number is recorded to avoid unnecessary audit records.

**Final project:** `sp_append_audit` was replaced by the history triggers, which follow the same rule: an update that changes no value writes no version, and the audit grid shows only the attributes that changed, so a tracking-only correction still shows no carrier change.

10. Historical orders show the current product name but the accepted price (ERD notes). A product is renamed after a dispute about what was sold. What does the dashboard show the customer, and where is the name-at-sale preserved — if anywhere?

The dashboard shows the current product name and the original accepted price. Although product changes may appear in the audit history, the name at the time of purchase is not stored in OrderLine.

**Final project:** The name at the time of sale is now recoverable: ProductHistory keeps every version of the product with its validity period, so the audit trail can show the product as it was when the order was placed, and the warehouse keeps the product version that was valid at dispatch. OrderLine still stores the accepted price and cost, not the name.

11. The build refuses an existing database and keeps partial failures for inspection. That is safe, but it is not idempotent re-runs: in production, how do you apply a one-procedure fix — rebuild from a new tag into a new database and migrate, or patch in place? What in the repo supports either path?

We would rebuild from a new tag and migrate the data. For smaller production fixes, a versioned migration would be preferable. Currently, our repository supports clean builds, but it does not include production migration scripts.

**Final project:** Still a rebuild from a new tag. Each build now records its tag and commit in `SchemaVersion`, every procedure carries the release tag in its comment, and the history table generator only applies differences, so it can be rerun on an existing database: test T-94 and the demo use it to add a column to a populated database, and the recorded history survives. A general migration script is still not included.

12. Error taxonomy: your messages are prefixed invalid: / forbidden / not_found: / conflict:. Which of these are warnings a caller may retry, which are critical, and where is that mapping written down for the calling application?

The TDD maps these errors to HTTP status codes 400, 403, 404, and 409. Most require correcting the request, and conflicts can be retried once the issue is resolved. The detailed severity mapping has not yet been implemented.

**Final project:** The mapping is now written down as data: `ErrorCatalog` gives every code a class (WARNING, RETRYABLE, REJECTED, CRITICAL), an HTTP status, a user message, and what the caller should do, and the backend answers every error from it (TDD Section 12.4).

13. Commit authorship is "FF0E" and "Your Name <you@example.com>". Which of you wrote the procedures file (40 KB) and which wrote the build?

Henry was primarily responsible for the coding, including the procedures and build script. Bernardo focused more on documentation. We divided the work based on our respective responsibilities and collaborated closely.

**Final project:** Final project commits are made under the name and e-mail of the member responsible for them, and their messages name the question each change answers.
