# Virtual Portfolio Ledger Integrity

## FIFO cost basis

Each holding retains its individual buy lots. A partial sell consumes only T+1-available lots in FIFO order and computes gross realized P&L from the actual prices of those consumed lots. The remaining position average cost is recalculated from the remaining lots. Trading fees remain reflected in cash proceeds and are not allocated into the gross `realized_pnl` field.

## Read-only audit

`paper.audit_portfolio(state)` checks cash validity, positive board-lot position sizes, lot/position volume reconciliation, lot dates and prices, and weighted-average cost consistency. It returns issue codes and never repairs or mutates state. Sell execution runs the audit first and fails closed if any ledger invariant is broken. Callers should block new entries and raise an operational alert when issues are found; automated repair is intentionally avoided because reconstructing a ledger from incomplete cache state can destroy evidence.

## Recovery boundary

The cache adapter now exposes `set_many`, which writes multiple cache keys in one SQLite transaction. Virtual buy/sell execution uses it to persist portfolio state and trade history atomically; failed writes roll the in-memory state back. Portfolio reset also clears trade history in the same transaction. This closes the previous two-key partial-write window. It does not yet provide multi-worker order idempotency: concurrent execution requests still need stable order IDs, unique constraints, and transactional conflict handling before any broker integration.
