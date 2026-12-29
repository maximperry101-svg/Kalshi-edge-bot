# Edge · BTC 15-minute guide

## V19 · Active paper rounds

An additive independent experiment in the existing Round 2 database (active_v19 table). V17 and V18 remain intact. Each lane evaluates fresh price and book observations; strict signals may enter independently. If none appears, the first entry can use an explicitly labeled exploratory directional bias after minute 3 (Pullback), minute 4 (Sweep), or 5:30 (Breakout). Valid quotes, two checks, depth, spread and cutoff are still required. Up to three entries for Pullback/Sweep and two for Breakout, with subsequent entries requiring a strict setup. No fixed time exits. Reassess local candle, current price, book and adverse/profit moves on fresh ticks; confirm an exit condition twice and simulate the next executable bid. Otherwise hold to official settlement. Each exit is compared with the same fill held to settlement. This is an exploratory experiment, not evidence of profitability. It does not automatically retrain its decision rules. No real execution.

## V18 · parallel paper experiment

Run `python -u guide.py` with the installed requirements. The original V17
competition remains on the main dashboard. Performance shows the separate
V18_EV_Shadow results. All experiments may disagree. No real orders can be
submitted, even with LIVE_TRADING_ENABLED=true. The signing stub is offline.

* DB_DIR selects the volume directory. When unset, the old DB_PATH override
  still works, then RAILWAY_VOLUME_MOUNT_PATH, /data on Railway or the local
  directory. Keep the existing mount and filenames. All writer databases use
  WAL, synchronous NORMAL and a 5 s busy timeout. Use a SQLite backup for a
  live volume, never copy just the main file during WAL writes.
* ADMIN_TOKEN optionally protects /status and /status.json with Bearer auth.
  Set the same token on the reviewer when enabling. The guide, its paper
  summaries, opening page and health check stay public. No credentials go
  to the phone client.
* Spot requests share a 2.5 s deadline. Three consistent venues and two
  consecutive fresh books are required after interruptions. HTTP Date and
  Age are freshness proxies. Any supplied exchange timestamp must also pass.
  Public REST snapshots cannot guarantee matching-engine freshness.
  Rate-limited hosts cool down with jitter between polls.
* A separate worker consumes copies of V17 votes in bot.db.v18.sqlite3.
  Two matching observations, depth, spread and cooldown checks precede
  evaluation. One-contract ask 32–64¢, plus 1¢ modeled slippage and fee at
  the simulated price, plus a 4¢ settlement edge. This hurdle estimates
  holding value. Early sale returns can differ. Each trader calibrates the
  chosen side of the raw forecast using separate 10-point probability bins,
  one first confirmed signal per market, a 20-sample prior and only earlier
  official results. Cold starts use the raw probability. Rejections include
  repeated signals. They are hypothetical holds, never summed as a portfolio.
* Request an exit at −8¢ net with adverse best-level depth or +12¢ net within
  half an ATR of target. Sell on a later executable bid with costs. A stop
  is a trigger, not a guaranteed price. For fills up to 45¢ with a bid of
  78¢ or higher inside the final 180 s and a favorable distance of at least
  1.5 ATR, lock in the decision to hold through settlement. ATR uses three
  rolling five-minute true ranges. Insufficient continuous history disables
  ATR rules. Otherwise wait for a trigger or settlement. Below −$8 over 30
  closed trades the lane only observes, pending manual review. Keep the $20
  lifetime guard. The original traders retain their own exit and loss rules.
* Run `python replay_ev.py /path/to/bot.db.v18.sqlite3` for an offline
  cold-start comparison on the rolling 14-day quote and vote tape. Use an
  offline copy. Missing ticks and prior positions cannot be reconstructed.
  `python replay_ev.py < logs.jsonl` reads chronological Railway timestamp
  and message pairs. V11 local pattern proxies omit unavailable candle
  context. At startup a separate Main sensitivity check reads settled fills,
  applies equal costs to both arms, and compares holding with and without
  the calibrated entry gates. This is not a complete V17/V18 backtest.
* Run `python -m unittest discover -s tests -v` and
  `node --test tests/guide.test.cjs`. The numbered prototypes in _archive
  have no production role. bot10 and bot11 remain compatibility imports.

## V17 · current paper comparison

Run python -u guide.py. All three public traders use fresh two-sided books,
one simulated contract, spread at most 2¢, an ask of 15–85¢, a second check
1–7 seconds later, 1¢ slippage per fill and the existing modeled fees.
Each lane retains its $20 lifetime loss limit and any pre-upgrade positions
keep their old exits. The strategies below supersede the original scalp
rules described later. The earlier learning experiments remain separate.

* Pullback (trend slot) follows the 20/50 EMA bias of 200 completed 15m bars.
  It also needs a local retracement and recovery near the short EMA,
  matching 14-change relative strength and a confirming contract move.
  Local indicators use irregular spot observations roughly 3 seconds apart.
  Up to three entries. Request exit at +8¢, −12¢ or 60 seconds.
* Sweep (reversal slot) looks for a breach of the preceding local range
  followed by a return inside with book confirmation. Breach depth is 3%
  of the last complete 30m range, bounded to $2–10. This is a price pattern,
  not observed stop orders. Sweep takes precedence over Pullback. Up to
  two entries. Request exit at +18¢, −16¢ or 300 seconds.
* Both request early exits on opposing signals or 65 seconds remaining.
  A later bid is required. Missed exits wait for official settlement.
* Breakout (consensus slot) requires the opening five-minute high or low
  to be exceeded on the corresponding side of the target. Require $2
  clearance, increased to $5 against the last completed hourly bar.
  One entry in [300,600) seconds. Hold to official settlement. A separate
  hypothetical second contract on a confirmed 5¢ dip never alters scores.

Kraken BTC/USD 15m history with Coinbase fallback uses only contiguous
completed bars. Aggregate 30m and hourly candles at UTC boundaries. Reject
the ongoing Kraken row and require history through the contract opening.
Do not substitute a stale chart. Candle inputs never determine settlement.
These are experimental adaptations. No volume profiles or order-flow
inferences are used. The lookbacks and thresholds have no established edge.

Current uses the durable styles_start marker. Lifetime includes earlier
rules in each slot. The old period remains in the API. Performance compares
net on finished windows in which at least one V17 trader entered and all
V17 positions are closed. A skipped window earns zero for that trader.
Entry counts and capital deployed can differ. These are separate results.



Run `python -u guide.py` with the project requirements. This is the pinned Railway entry point. Numbered prototype uploads cannot change what runs. Only paper mode starts. A deployment with PAPER_REVIEW_SOURCE monitors the main status once a minute without creating positions.

- Open `/` or `/guide` for a responsive phone guide. The split-view button toggles a shorter layout. Tap the chart to inspect a reading. BTC and the UP midpoint are separate charts. The full 15 minutes use fixed exchange opening and closing times in Eastern Time.
- `/guide.json` provides the current chart, bids, asks and the last 18 simulated entries. `/status` and `/status.json` include the comparison and original ledger summaries. `/opening` is the separate early-entry study. `/healthz` reports process role and quote freshness. All paths are read-only.
- Poll the [Kalshi public read API](https://docs.kalshi.com/getting_started/quick_start_market_data) and four independent spot endpoints roughly every 3 seconds. Use the current official target and a same-market, two-sided book. Require three fresh HTTP responses for a median spot proxy. Filter outliers and late inputs. Receipt age cannot prove exchange trade time. Do not interpret the median as the [official index](https://help.kalshi.com/en/articles/13823838-crypto-markets). The final-minute average decides the market. Only a finalized Kalshi yes/no settles a position.
- Charts restart at each contract. Require two distinct readings to display live data and pause after 8 seconds without a fresh observation, on an offline event or at expiry. A missing book can leave a spot chart but blocks new fills. One older hourly spot bot and a separate general paper lab are read for context only. Missing and stale readings carry no signal.

## Three separate quick-exit experiments

Momentum checks 12- and 30-second price changes. Reversal looks for a bounce or rejection near the recent range boundaries with order-book confirmation. Team requires an aligned move and book with a forecast margin that clears a modeled hurdle for spread, fees and slippage. Main, an earlier fitted blend and the practice simulator’s default blend on observed prices are correlated estimates and count as one view. Synthetic practice data is excluded. The forecasts are for settlement and cannot establish a profitable resale.

The primary writes the `scalps` and `scalp_outcomes` tables in the persistent Round 2 file. One contract per lane, maximum three entries per lane per window, 20-second cooldown, no averaging down, independent $20 paper loss limits. A second quote must confirm within 1–7 seconds, with one available contract, a spread of at most 3¢ and an ask of 15–85¢. Charge 1¢ of slippage in addition to the ask at entry and deduct 1¢ from the bid on exit. Both fills include the standard direct-member taker fee at multiplier 1.

Trigger an exit at +4¢ or −12¢ net, a reversal, 75 seconds of exposure or 65 seconds left. A subsequent executable bid determines the exit. Thresholds do not guarantee a fill or cap the loss. Compare realized net with holding those same entries to official settlement. Report matched trades and unique markets separately. The experiments overlap and their results must never be summed.

Original V10 and V15 ledgers remain in place, including Dip Hunter. Settle pending entries at official results only. Use their historical forecasts as inputs and run the old Dip Hunter idea as the reversal experiment. Do not open duplicate legacy positions. Scores for Main and Confirmation resume from Round 2. Keep all .sqlite3 files and bot.db on the same volume across upgrades.

Run `python -m unittest discover -s tests` and `node --test tests/guide.test.cjs`. Tests use temporary databases and simulated market responses. No Kalshi account key, order API or AI token is used.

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

The pinned guide imports the restored Round 2 logic in `bot11.py`. The primary process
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
- Skip the first minute. The shared guide stops new entries 90 seconds before close, ahead of the internal 75-second cutoff. Consider the side estimated at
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

## Paper dashboard: activity and performance

The BTC proxy and UP midpoint chart show only sampled market observations. Tap
or drag to pin a reading, use arrow keys to inspect nearby observations, and
select Latest to unpin. Three compact paper result rows list completed trades from the current exchange window, with after-cost simulated net and win/loss labels. Tap a result to inspect the recorded entry and exit. Open or previous-market trades do not contribute to the recap.

Team cards separate closed realized net (after modeled fees and slippage), wins,
losses and exact break-even counts from open marks. Tap a card to filter the
recent tape. Performance shows separate cumulative curves indexed by number of
closed trades; they are read from the full SQLite ledger, sampled to at most 162
points per lane, and never combined or inferred from the 18-item tape. Stale
feeds hide live charts and marks but retain historical results. No trade logic,
limits, order access, or position state was changed. Simulated performance does
not predict live fills or profits.

The **Market info** tab explains past BTC price changes in dollars and
contract midpoint changes in cents. It separates the source/quote context
from collapsed experimental model outputs, hypothetical paper resale math,
other bot context and per-exchange readings. Model estimates are not historical
win rates or certainty. Advanced panels retain their open state across refreshes.
No trading logic or simulated balances change.

## Independent forecast-quality audit

A lightweight research-only worker observes the existing three settlement
model estimates and the sampled UP midpoint at the same predeclared point
in each 15-minute market (five minutes after opening, with a 12-second
capture window). It records at most one fresh, complete observation even if
no paper trade is made; missed checkpoints are not reconstructed. The worker
uses a small nonblocking queue, its own `.forecast-audit.sqlite3` database on
existing storage, and public official-result reads only, bounded to three per
minute. It starts only in the primary paper service, never in the reviewer.

The Performance panel reports historical aggregate sample counts, Brier error
(average squared probability error; lower is better), a constant 50% reference,
a contract-midpoint reference, and optional calibration brackets. Results are
only scored on finalized exchange outcomes, not spot estimates. No live
forecast is added, and no audit output enters the paper strategy, sizing,
training, or order logic. Small samples and missed checkpoints can bias these
descriptive results. No new AI or paid data service is used. Keep the audit
database alongside the existing ledgers on redeployments.

See [Paper research notes](PAPER_RESEARCH.md) for the rationale and further
validation ideas, without increasing trading risk or adding paid data.

## V16.1 forward comparisons

Open Performance on the Railway guide. Original paper teams retain their rules,
limits and history. The Team card also reports the separate settlement trial.
Check counts are observations since restart, including repeated signals.
The trial ledger is forward_v1 in the existing Round 2 database. It uses the
same finalized exchange results as the original paired comparison.

* Momentum requires an aligned book and a break of the older range. Reversal
  requires a prior extreme 24–120 seconds back, a return within $4 in the last
  3–18 seconds and at least a $4 bounce away, mirrored for resistance. Both
  need 60 seconds of continuous history and the original corresponding vote.
* Team tests a settlement hypothesis with an aligned move, book confirmation,
  the original 12¢ disagreement cap, and a forecast above entry cost including
  one fee, 1¢ slippage and 2¢ buffer. This is an experimental threshold.
* Trials require spread ≤2¢, available size, two checks 1–7 seconds apart
  and at most 1¢ deterioration. Each records at most one contract per market.
  A prior unresolved observation or insufficient reserve against a $20 loss
  limit in any of the three trial paths blocks another entry for that lane.
* Score the original quick exit thresholds with the trial's own reversal vote
  against holding to settlement. Record a choice before the outcome. Observe
  for 20 resolved markets per trial. Then use at most 60 prior resolved pairs
  per lane. Rank each exit by mean net minus 1.64 sample standard errors.
  Skip when both scores are nonpositive. This penalty is a heuristic, not a
  confidence guarantee. Serial dependence and repeated selection matter.
  Continue both hypothetical measurements on skips to avoid selective labels.
  Compare selected net (zero on skips) against each fixed exit on the same
  post-warmup opportunities. The policy adapts exit selection only.
* The trials never submit orders, raise stakes or auto-replace original teams.
  Independent totals overlap. Fees use the existing multiplier-one assumption.
  Neither the short sample nor a winning simulation proves future profitability.

## V16.2 scoreboard

Current is the default on the Railway guide. On first startup SQLite records
the UTC timestamp and highest existing scalp ID in score_periods. The same
marker survives restarts. Older trades, including those still open at startup,
stay in Lifetime. Current filters the tape, window recap, net, win rate,
curves and matched comparisons by entry ID. Live states, risk limits and
all learning ledgers remain independent of the display period. The original
API fields retain lifetime semantics. The new period object is additive.

### V21 active paper entry learning

V21 preserves existing V19/V20 records and starts a distinct scored paper
version. Each lane evaluates its own first confirmed strict setup and logs
one strict and one exploratory observation per market (if available).
Observations settle against the official result and never enter the scored
ledger unless qualified. Eligibility uses up to 120 previously settled,
market-distinct samples matched by lane, setup type, and entry price band.
Both chronological train/check segments must show positive net expectancy
(after modeled fees/slippage), with at least 45 distinct markets, a four-cent
margin, and conservative uncertainty checks at the current entry cost.
Qualified V21 samples use the baseline $1 proportional paper stake and hold
to official settlement. No live execution or automatic stake scaling.
Existing positions settle under their original policies.

Performance separates the V21 curve from the all-time historical curve.
An optional historical replay compares holding all recorded strict entries
with holding only entries that clear the chronological evidence filter.
It is retrospective, omits unavailable historical signals and is not a
guarantee of future returns. V21 may have zero scored trades for an extended
period when evidence is insufficient; research observations continue.

### V22 research team (isolated paper experiments)
V22 does not change V21 or execute orders. Its market analyst classifies the
last two contiguous minutes as rising, falling or range-bound by path efficiency;
its forecaster compares the current model, a settlement-average volatility proxy,
market midpoint and a shrunk historical reliability adjustment at the fixed
five-minute checkpoint. Its strategy laboratory records the first confirmed real
setup per lane/market (never fallback guesses), comparing identical hypothetical
settlement fills across unfiltered, forecast, calibrated and regime-filtered arms.
Skips count as zero when comparing per-opportunity net. No signal is backfilled.
Each 96 scheduled rounds forms a fixed block; calibration excludes results
published after the block began, and block one is collection only. The reviewer
reports forward results separately, flags experiments for further review only
after a complete block with adequate sample counts and positive heuristic lower
bounds on both net and paired improvement. This is not evidence of independent
samples, statistical significance or live profitability. No policy is promoted
automatically. The existing settlement worker resolves observations using official
results, including research-only markets; no separate polling service or API key.
The new aggregate dashboard is under Performance → V22 Research Team.

### S1 paper sizing trial
The first observed candidate per lane and market is recorded in a separate forward-only
ledger. A fixed $1 budget control uses the exact same entry and official settlement as
the variable $0/$1/$2/$5 budget. Whole contracts are rounded down using modeled
all-in per-contract cost; actual spend may be less than budget. Prior settled V21
observations are partitioned chronologically by lane, signal type, direction and price
band. Insufficient history uses a $1 paper control; mature negative or unvalidated
signals use $0; stronger validated setups may use $2 or $5. All variable budgets share
a $5 round cap. No resetting, backfill, live orders, or change to existing study rules.

### P1 adaptive position manager (paper research)
Forward-only first candidate per lane/window, paired against its same V21 settlement.
Observes live multi-venue BTC proxy, recent volatility, strike distance, candle momentum,
lane structure, quote movement and top-of-book depth. No extra network polling. A
discretionary simulated exit requires at least 90 seconds, opposing price action,
and a net sell bid exceeding both correlated settlement estimates by 4 cents.
A separate fixed 30-cent adverse-move trigger is never widened; it is not a guaranteed
fill or maximum loss. All exits require confirmation on a subsequent fresh quote.
An additional entry screen accepts only genuine setups whose two heuristic forecasts
both exceed modeled all-in entry cost by 4 cents. Reports matched net results after
modeled fees/slippage, with abstentions zero. Existing V21/V22/S1 are unchanged.

### B1 strict Breakout research
Original strict Breakout remains untouched. B1 records new strict entries at their
actual paper fill and compares matched settlement, 32–64 cent entry price screen,
two-estimate net edge screen, the intersection, P1 adaptive exits and the combined
screen with P1. Historical price-group totals are descriptive, not optimized.
A separate hypothetical $5 capacity arm uses only displayed top-of-book entry
depth, whole contracts and modeled per-contract fees; holds to official settlement.
It does not claim actual fills or scale live capital. All arms are forward-only.
