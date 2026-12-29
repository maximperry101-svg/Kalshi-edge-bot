# Edge paper research: what to measure before adding another model

The application is experimental, read-only at its public routes, and paper-only.
The current code already samples a quorum of spot exchanges, uses a Kalshi
order book with rechecks, models fees and slippage, enforces independent paper
loss limits, and settles against official finalized outcomes. It also compares
an early simulated exit with holding the exact same entry. The separate reviewer
monitors status rather than trading. More indicators, news headlines, or agents
are not evidence of a profitable strategy.

## Highest-value gap: grade forecasts independently of entry decisions

The original training set is limited to resolved Main entries. It omits markets
where the strategy chose not to trade. This can bias apparent forecast quality.
The new audit records a fixed checkpoint for every market with fresh, complete
observations, including those with no entry. It grades the original estimates
against the finalized outcome, publishes aggregate Brier errors and calibration
brackets, and compares them with a constant 50% reference and the contemporaneous
contract midpoint. These benchmarks are descriptive; forecast accuracy does not
establish attainable profit. The audit is deliberately disconnected from the
strategies. It is cheap: one record per eligible window, a bounded official-result
poll, no additional spot subscriptions, no paid AI, and a separate durable SQLite
file.

## What established research practices suggest next

1. **Time-ordered, untouched evaluation.** Freeze candidate rules before measuring
   them on later observations; keep separate training and evaluation periods and
   log missed samples. Do not repeatedly adjust a rule using the same evaluation
   results. [Backtest overfitting research](https://escholarship.org/uc/item/4w1110bb)
   explains why selecting impressive historical configurations can mislead.
2. **Realistic execution audit.** Compare simulated fills with recorded quotes and
   measure missing book samples, quote age, latency, spread, and modeled costs.
   [QuantConnect's reality-modeling documentation](https://www.quantconnect.com/docs/v2/writing-algorithms/reality-modeling/key-concepts)
   and [Freqtrade's lookahead checks](https://www.freqtrade.io/en/stable/lookahead-analysis/)
   illustrate why fills, timing, and data leakage are essential validation checks.
   Edge already models some of these; a replay-quality report is preferable to
   adding new entry rules before enough data is available.
3. **Track probability reliability, not just direction accuracy.** Lower Brier
   error is better on matched historical observations, while calibration compares
   groups of forecasts with observed frequencies. [Scikit-learn calibration docs](https://scikit-learn.org/stable/modules/calibration.html)
   explain the distinction. A model can be accurate about the final settlement
   and still have negative simulated net after costs.
4. **News as an optional observation stream, not a signal.** Store source and
   publication timestamps and examine after-event samples separately, without
   promoting headlines into entry logic. A [New York Fed intraday study](https://www.newyorkfed.org/research/staff_reports/sr1052)
   found little systematic response to the macro releases studied; [BIS research](https://www.bis.org/publications/regulating-cryptocurrencies-assessing-market-reactions)
   found reactions to some regulatory news. That mixed evidence does not establish
   an advantage for a 15-minute contract. Do not buy paid data or AI services on
   that basis.

Keep results separate, label small samples, and measure changes in simulation
before considering any other use. No deployment should auto-promote a strategy
or increase risk. There is no guarantee of profitability.

## Chronological observation report

The auditor now reports the last seven completed UTC calendar days, beginning
with the first recorded day. Each day lists capture coverage against 96 scheduled
15-minute windows and the count of official resolutions, including empty dates.
Brier errors are shown only with at least 20 resolved observations in a day (still
small samples). Current partial days are excluded. Dates never shift according
to the results, and all models share the same observations. The first recorded
day may be partial. Late official resolutions can update historical aggregates.
This is a descriptive forward-observation report, not a frozen-model holdout,
retrospective strategy discovery, or an automated promotion mechanism. Existing
model weights may change over time. No new dependencies or trade changes.

### E1 — price versus probability (forward value study)

At the existing forecast auditor's fixed minute-five checkpoint, the first
valid sample can also record both asks if the main engine has confirmed two
fresh quotes, displayed depth covers at least one contract per side, and the
spread is at most two cents. The historical audit is not changed; observations
without verified executable-side quotes are not backfilled.

Four fixed, independent one-contract settlement arms compare the market favorite,
the best estimated value without a filter, its four-cent net-edge filter, and a
calibrated/market-anchored four-cent filter. All use one cent of modeled entry
slippage and the existing modeled entry fee, not actual fills. Both sides are
considered at the captured asks. The calibrated forecast uses only officially
resolved earlier checkpoint observations from its probability bucket (minimum
25, latest 500 maximum), shrinks the residual and blends halfway toward the
market midpoint. The adjusted value is frozen at capture; the four arms are
also compared on the identical calibration-ready forward sample.

The report includes net profit per opportunity with skips valued at zero, net
per accepted trade, descriptive price bands and missed wins/avoided losses.
Existing resolutions are reused; E1 makes no extra market requests and cannot
place orders or promote rules. Neither the fixed threshold nor the calibration
formula is claimed optimal. Positive net on a small sample is not evidence of a
durable edge; the descriptive lower bound assumes independent samples and is not
a promotion threshold. Existing traders and ledgers remain unchanged.

### Multi-asset Breakout pair (ETH/SOL, forward paper-only)
Bitcoin's existing strict and final-five-minute lanes remain unchanged. ETH and SOL
each run a separate early and late lane, with separate spot feeds, completed hourly
candles, 15–85¢ ask bounds, maximum 2¢ spread, one-contract modeled fill with 1¢
slippage, and official settlement. Early checks between minutes 5–10; late checks in
the original 30-second checkpoint beginning at five minutes remaining. Neither uses
Bitcoin prices or the BTC paper ledger for decisions. The original $2/$5 BTC
range buffers are transferred proportionally using a frozen $50,000 reference:
0.4/1.0 basis points of the asset-specific target. This is a new, unvalidated
transfer hypothesis, not a claim that Bitcoin's win rate carries over. The
early lane retains the original $20 cumulative paper loss limit; the late lane
is a separate fixed observation experiment. All new scores start empty.
