# Breakout $5 execution study — demo only

This branch adds a standalone, explicitly armed demo execution adapter and a
persistent $5 allocation shared by Early and Late BTC Breakout. It does not change
strict strategy rules, read or modify paper ledgers, or start a Railway worker.
No production order endpoint or production signing credentials are used. There
is no live switch in this module.

The adapter reserves the limit price and fee cushion before submission, requests
one fill-or-kill contract, and uses exchange order/fill records to reconcile the
actual cost. A timeout, unmatched quantity, bad fee, or unexpected identity stops
the allocator. It never retries a submission. Unknown orders keep their cash
reservation. Official portfolio settlements must match the complete market's
local counts, costs and revenue before payouts can be credited atomically.
Explicit rearming is required after a restart or unknown outcome.

## Test status and boundaries

- Unit tests use mocked demo responses, not real exchange calls.
- Requires a dedicated Kalshi demo account, isolated persistent database,
  exclusive single-process execution and demo-only credentials for further testing.
- A demo credential is not a production credential. Do not reuse the existing
  read-only production account key, or share private keys in chat or source control.
- Demo configuration is disabled by default. No real money is used.
- The adapter expects callers to provide a fresh, independently verified
  demo-market intent. No production paper signal is automatically submitted.
- Outstanding work before any real-money consideration: verify actual demo
  order/fill/fee/settlement schemas, venue permissions, market availability,
  account isolation, execution liquidity, restart and kill-switch behavior;
  integrate an independently reviewed signal bridge only after that validation.
  Historical paper win rate does not demonstrate a live trading edge.
