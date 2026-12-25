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
