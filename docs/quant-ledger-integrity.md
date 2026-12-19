# Virtual Portfolio Ledger Integrity

## FIFO cost basis

Each holding retains its individual buy lots. A partial sell consumes only T+1-available lots in FIFO order and computes gross realized P&L from the actual prices of those consumed lots. The remaining position average cost is recalculated from the remaining lots. Trading fees remain reflected in cash proceeds and are not allocated into the gross `realized_pnl` field.

## Read-only audit

`paper.audit_portfolio(state)` checks cash validity, positive board-lot position sizes, lot/position volume reconciliation, lot dates and prices, and weighted-average cost consistency. It returns issue codes and never repairs or mutates state. Sell execution runs the audit first and fails closed if any ledger invariant is broken. Callers should block new entries and raise an operational alert when issues are found; automated repair is intentionally avoided because reconstructing a ledger from incomplete cache state can destroy evidence.

## Recovery boundary

The current cache adapter exposes independent key writes for portfolio state and trade history. This change improves accounting correctness and adds an audit surface, but it does not claim crash-safe atomic transactions or multi-worker idempotency. Those require a transactional storage primitive (or a single append-only event stream with replay) and explicit order identifiers at the execution boundary. Until then, virtual execution remains single-process best-effort and must not be treated as broker-grade order management.
