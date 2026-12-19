# Virtual Portfolio Ledger Integrity

## FIFO cost basis

Each holding retains its individual buy lots. A partial sell consumes only T+1-available lots in FIFO order and computes gross realized P&L from the actual prices of those consumed lots. The remaining position average cost is recalculated from the remaining lots. Trading fees remain reflected in cash proceeds and are not allocated into the gross `realized_pnl` field.

## Read-only audit

`paper.audit_portfolio(state)` checks cash validity, positive board-lot position sizes, lot/position volume reconciliation, lot dates and prices, and weighted-average cost consistency. It returns issue codes and never repairs or mutates state. Order execution migrates legacy lot-less positions before auditing, then fails closed if any ledger invariant remains broken.

## Transactional execution and idempotency

`db_cache.atomic_update_json` wraps the complete read-modify-write cycle in SQLite `BEGIN IMMEDIATE` on the single-server local database. The latest portfolio and trade history are read only after the write lock is acquired, then updated together with a durable idempotency record in the same transaction. SQLite serializes writers across threads and processes sharing the same local database file; the unique idempotency key prevents a retried request from applying a second fill after a timeout or process restart.

Every request carries a SHA-256 fingerprint. Reusing the same key with a different payload is rejected as a conflict. Successful duplicate retries return the original fill marked `_idempotent_replay`; callers must not emit a second execution notification for that marker. The live loop creates stable per-portfolio/per-trading-day/per-symbol keys, and a new portfolio reset receives a new portfolio ID.

The live loop also rechecks maximum positions and total portfolio exposure inside the same SQLite transaction using the latest committed portfolio, closing the stale-read race between independent workers on the same server. Runtime status and risk-halt changes use a field-merge transaction instead of writing a stale full portfolio snapshot, so a concurrent stop/start or risk alert cannot overwrite a just-committed fill. Daily equity snapshots use the same transactional lock and a per-portfolio/per-day idempotency key; incomplete holding quotes are rejected and concurrent schedulers cannot append duplicate daily points. It still depends on the quote snapshot supplied by the caller; quote freshness is validated upstream before the execution request.

Idempotency records are intentionally durable and currently have no automatic expiry. This protects against very late retries but means the small idempotency table grows with executed orders; retention/archival can be added as a separately audited maintenance task. This is a virtual ledger guarantee, not a broker execution guarantee: a real broker adapter will additionally need broker-side client order IDs, reconciliation of uncertain acknowledgements, and durable outbox/inbox handling.


Application startup invokes `paper.recover_order_ledger()` before leader election or background task startup. The check runs off the event loop. If the event/idempotency ledger or current portfolio audit is inconsistent, startup raises a fatal error and no strategy workers are started; operators must investigate and reconcile rather than silently resume trading.


The maintenance CLI is `python scripts/quant_db_maintenance.py backup /secure/path/cache.db`, `python scripts/quant_db_maintenance.py verify /secure/path/cache.db --sha256 <checksum>`, and (only while the service is stopped) `python scripts/quant_db_maintenance.py restore /secure/path/cache.db --sha256 <checksum> --offline-confirmed`. The default restore target is the configured live database path; use `--target` for a separate recovery copy first.
