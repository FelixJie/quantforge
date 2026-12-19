# QuantForge P0 risk controls

This note documents the first safety layer for the virtual trading loop in
`quantforge.live`. These controls are engineering guardrails, not a claim that
the strategy is profitable or suitable for live brokerage execution.

## Defaults

| Setting | Default | Accepted range / behavior |
|---|---:|---|
| `QF_QUANT_MAX_POSITIONS` | 10 | 1–100; 0 is invalid and falls back to 10 |
| `QF_QUANT_MAX_POS_PCT` | 0.10 | 0.01–1.00 |
| `QF_QUANT_RISK_PCT` | 0.01 | 0.0001–0.05 |
| `QF_QUANT_MAX_TOTAL_POS_PCT` | 0.60 | 0.10–1.00 |
| `QF_QUANT_MAX_DAILY_LOSS_PCT` | 0.03 | 0.005–0.20 |
| `QF_QUANT_MAX_DRAWDOWN_PCT` | 0.15 | 0.02–0.50 |
| `QF_QUANT_MAX_QUOTE_AGE_SEC` | 180 | 30–1800 |
| `QF_QUANT_KILL_SWITCH` | 0 | Set to 1/true/on to block new buys |

Invalid, non-finite, or out-of-range numeric settings fall back to their safe
code defaults and emit a warning. The kill switch is read dynamically, so it
can block new entries without restarting the process.

## Quote freshness

The live loop only uses quote rows with:
- a parseable `updated_at` timestamp;
- a finite, positive `price`;
- an age no greater than `QF_QUANT_MAX_QUOTE_AGE_SEC`;
- no timestamp more than 30 seconds in the future.

A missing or stale quote for any existing holding blocks new entries because
portfolio exposure and equity cannot be safely estimated. Invalid quotes are
not used for mark-to-market or stop/target decisions; therefore quote-source
availability remains essential for timely exits.

## Circuit breakers

- Total market value of existing holdings plus the proposed buy must remain
  within `QF_QUANT_MAX_TOTAL_POS_PCT` of current equity.
- Daily loss is measured against the latest prior-day portfolio snapshot. If
  no prior snapshot exists, the initial capital is used only when the portfolio
  itself was started today; otherwise daily loss is not inferred from an
  unreliable baseline.
- Maximum drawdown is measured against the highest recorded daily snapshot or
  initial capital.
- A daily-loss or drawdown breach is latched in the portfolio's `risk_halt`
  field and blocks future entries. Existing exit checks continue to run.
- The operator kill switch blocks new entries dynamically; existing exit checks
  continue to run.

## Operational cautions

1. These protections apply to the virtual trading loop; they do not protect a
   separate broker integration unless that integration independently enforces
   equivalent controls.
2. Stale quotes are rejected, but a rejected quote cannot trigger a stop-loss
   or take-profit. Monitor quote ingestion and alert on stale snapshots.
3. A latched `risk_halt` requires operator review before the virtual portfolio
   is allowed to open new positions again. Do not clear it automatically.
4. Run the targeted GitHub Actions tests and review the PR diff before merging.
5. No production deployment or real-money trading action is part of this PR.


## Exchange calendar

Both the live entry loop and daily pipeline scheduler now use the XSHG trading
calendar from `exchange_calendars`, rather than treating every Monday–Friday
as an exchange session. Weekends and exchange holidays are skipped. If the
calendar dependency is unavailable or the date cannot be evaluated, the helper
fails closed (no trading session is assumed). The `api` optional dependency
set already includes `exchange-calendars`.


## Trading date and timezone

The live loop, quote-age checks, daily snapshots, and pipeline scheduler normalize
their clock to `Asia/Shanghai` (UTC+8), independent of the host/container timezone.
The XSHG calendar is a core runtime dependency. The live loop and snapshot writer
skip exchange holidays, and the pipeline rejects non-session dates unless an
operator explicitly invokes `run_once(..., force=True)` for a deliberate replay
or backfill. If the calendar lookup fails, the live loop remains closed and the
scheduler raises rather than spinning forever while searching for a session.


## Backtest integrity and execution assumptions

The historical proxy backtest ranks entries only from the previous available session's momentum score. The first session in the requested range has no prior in-range signal and therefore cannot open a new position; it is never ranked using its own end-of-day score. This avoids same-session close-to-entry look-ahead.

The backtest applies adverse execution slippage to both sides (default 5 basis points per side). Buys are priced above the signal price and sells below the stop/target trigger. Trade records retain the signal or trigger price and configured slippage.

Portfolio constraints apply during simulation: maximum 10 concurrent positions, maximum 10% of equity per position, and maximum 60% aggregate market-value exposure by default. The response includes a `backtest_config` block to make assumptions visible. These are conservative simulation assumptions, not a guarantee of real execution quality.


## Backtest risk statistics

Backtest reports now include annualized volatility, CAGR, Sortino and Calmar ratios, plus per-sell expectancy and gross profit/loss. Ratios with undefined denominators safely return zero. These statistics complement (not replace) the underlying equity curve and trade-level records; short test windows should not be treated as statistically conclusive.
