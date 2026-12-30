# Historical breakout study (six additional coins)

This is a separate offline experiment, not a live trading strategy or data
collector. The six existing BTC/ETH/SOL lanes and their ledgers are untouched.
The compact dashboard has a separate Historical research expansion for BNB,
DOGE, HYPE, NEAR, XRP and ZEC. It shows **Archive needed** until a validated
historical aggregate has been provided. No fake trades are generated.

## Input and output

Provide a JSON array of independently archived, officially resolved 15-minute
markets. Each object needs asset, market (unique ID), opened, closes,
settled_at (Unix seconds), target, hour_move (previous completed hour's price
change in USD), outcome ("UP" or "DOWN"), and observations in ascending time.
Each observation contains at, spot, yes_ask/no_ask (integer ten-thousandths
of a dollar), yes_size/no_size (available contracts), and feeds (number of
independent price observations). The source must correspond to the actual
settlement contract and quotes; do not substitute different exchanges'
settlement results. Invalid/missing quotes are skipped.

The replay accepts only markets whose official settlement was at least 24
hours ago. It reuses the normalized strict opening-range rule with historical
observations and modeled costs. It is a historical approximation, not a
claim of executable results or an identical live fill history; missing
observations and actual settlement delays affect results. Do not extrapolate
its win rate to future markets.

Run offline on the archive:
`python historical_breakout.py ARCHIVED_MARKETS.json > historical_breakout_results.json`

The output is aggregate-only and contains no current positions or per-trade
directions. The existing dashboard reads this optional file alongside the code.
Never include API keys, private account data, or open markets. No source
archive is supplied yet.
