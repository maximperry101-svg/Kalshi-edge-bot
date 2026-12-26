# Kalshi-edge-bot

## Opening leader paper study

The primary Edge process hosts a read-only phone view at `/opening`. Its JSON is
under `opening` in `/status`. The review service reads the primary and never
starts a second study. No exchange credentials, paid bot service or live orders
are involved.

This implements the [opening example](https://www.botforkalshi.com/blog/kalshi-bitcoin-bot)
linked by [Bot for Kalshi’s KXBTC15M study](https://www.botforkalshi.com/blog/kalshi-15-minute-bitcoin-markets).
Their research found no reliable profit after costs. The unrelated 95¢ teaching
example and resting-order experiments are excluded.

- Only an active 15-minute Bitcoin market qualifies. Use the exchange's opening
  and closing timestamps. Check the first 120 seconds, excluding the endpoint.
- Compare the two asks derived from the opposite bids. Skip tied, missing or
  crossed quotes. Require the higher ask in the inclusive 50–58¢ band and
  at least one available contract.
- Claim at most one simulated immediate-or-cancel attempt per ticker. Re-read the
  book and require the same side, price band and depth. Use that second ask
  for one contract or leave the attempt unfilled. No resting orders or retries.
  Fills are at least 900 seconds apart, including across process restarts.
- Poll during entry periods and reject stale HTTP responses. Receipt time and
  HTTP response age cannot guarantee the matching engine's quote time. Two
  snapshots cannot prove a live fill.
- Hold until Kalshi reports a finalized YES or NO. Never settle from a spot
  exchange price. Use the [standard fee](https://kalshi.com/fee-schedule)
  for a single taker fill at multiplier 1 with [direct-member rounding](https://docs.kalshi.com/getting_started/fee_rounding).
  The win rate, average fill price, break-even win rate, fees and net profit
  use settled contracts only. Pending cost including fees is separate.
- Refuse a new attempt if the full 58¢ plus its fee, all open costs and
  cumulative realized results could put this study below −$20. No automatic
  loss reset. The original ledgers, limits and training inputs stay independent.

The study writes a separate SQLite file beside the primary DB with suffix
`.opening.sqlite3` on the same persistent volume. Keep that file on redeploys.
Rolling back the code leaves it and both older paper ledgers intact. The public
status and study page contain simulation data only.

Run `python -m unittest discover -s tests -v` with the project dependencies
installed. The tests use temporary databases, local HTTP and synthetic quotes.

## Round 2 for Main and Confirmation

Railway selects `bot11.py` as the highest numbered bot. The primary process
opens the V10 SQLite file read-only to carry forward both previous balances
and show the archived results. The new ledgers use `DB_PATH + ".round2.sqlite3"`
on the same persistent volume. All subsequent starts resume this same round,
including any open positions and stops. The independent Opening leader study
continues with its existing file and rule. The observer only reads status.

- One simulated contract per strategy per market. No exchange orders. Each
  strategy has its own cumulative $20 stop for this round, including fees.
  An unresolved position blocks the next entry. A loss stop never resets
  automatically. New entries must fit the remaining loss allowance in full.
- Require three available spot feeds, a warm model, the official market target,
  a valid two-sided Kalshi book and a recheck at the same or a better ask.
  The V10 blend uses elapsed sampling time for volatility and weights each
  recalibration by n/(100+n), using only resolved Main trades from this round.
- Skip the first minute and final 75 seconds. Consider the side estimated at
  56% or higher with an ask from 45–70¢ and spread at most 2¢. Require at
  least 3¢ estimated advantage after the modeled fee. Reject discrepancies
  over 12¢. Forecasts and simulated prices may differ from actual outcomes.
- Confirmation needs a Main entry and two later qualifying readings 3–12
  seconds apart on the same side. Entry must be 10–120 seconds after Main.
  No double counting, averaging down or reversal. Both use finalized results.
- The top level of `/status` is Main for Round 2. The two current scorecards
  are in `comparison`, earlier totals in `archive` and Opening leader
  in `opening`. The phone view at `/opening` compares actual win rates with
  the 51% goal and the fee-inclusive break-even rate. The goal is descriptive.
  No strategy is promoted automatically. `replay.py` is the legacy V10 replay.
