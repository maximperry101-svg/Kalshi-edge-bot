import os, time, math, sqlite3, json
from datetime import datetime, timezone
try:
    import requests
except ImportError:
    requests = None

MODE = os.getenv("MODE", "paper")
BANKROLL = float(os.getenv("BANKROLL", "200"))
MIN_EDGE = float(os.getenv("MIN_EDGE", "0.03"))
MAX_DAILY_LOSS = float(os.getenv("MAX_DAILY_LOSS", "20"))
PORT = int(os.getenv("PORT", "8080"))
DB = os.getenv("DB_PATH", "bot.db")

# Seeded from pre-training in the app: quant 54 / momentum 9 / mean-rev 37
SEED_WEIGHTS = {"quant": 0.54, "momentum": 0.09, "meanrev": 0.37}
CALIBRATION = 0.83
VOL_MULT = 0.81

def init_db():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY, ts TEXT, market TEXT, side TEXT, price REAL, fair REAL, edge REAL, stake REAL, mode TEXT, settled INTEGER DEFAULT 0, won INTEGER)")
    c.execute("CREATE TABLE IF NOT EXISTS weights (bot TEXT PRIMARY KEY, w REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS ticks (id INTEGER PRIMARY KEY, ts TEXT, btc REAL, vol REAL)")
    for b, w in SEED_WEIGHTS.items():
        c.execute("INSERT OR IGNORE INTO weights VALUES (?,?)", (b, w))
    c.commit()
    return c

def norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))

def fair_up(price, target, secs_left, vol_per_sec):
    if secs_left <= 0:
        return 1.0 if price >= target else 0.0
    sd = price * vol_per_sec * VOL_MULT * math.sqrt(secs_left)
    raw = norm_cdf((price - target) / max(sd, 1e-9))
    return 0.5 + (raw - 0.5) * CALIBRATION

def taker_fee(price, contracts=1):
    return 0.07 * contracts * price * (1 - price)

def btc_price():
    r = requests.get("https://api.coinbase.com/v2/prices/BTC-USD/spot", timeout=5)
    return float(r.json()["data"]["amount"])

def kalshi_btc15m():
    r = requests.get(
        "https://api.elections.kalshi.com/trade-api/v2/markets",
        params={"series_ticker": "KXBTC15M", "status": "open", "limit": 5},
        timeout=10,
    )
    return r.json().get("markets", [])

def main():
    c = init_db()
    print(f"Kalshi Edge Bot starting MODE={MODE} bankroll=${BANKROLL} min_edge={MIN_EDGE}", flush=True)
    print("Paper mode: no real orders are placed. Learning ledger is ON.", flush=True)
    prices = []
    while True:
        try:
            p = btc_price()
            prices.append(p)
            prices = prices[-600:]
            if len(prices) > 10:
                rets = [math.log(prices[i] / prices[i-1]) for i in range(1, len(prices))]
                vol = (sum(r*r for r in rets) / len(rets)) ** 0.5 or 0.0002
            else:
                vol = 0.0002
            markets = kalshi_btc15m()
            m = markets[0] if markets else {}
            print(
                datetime.now(timezone.utc).isoformat(),
                f"BTC=${p:,.2f}", f"vol/s={vol:.6f}",
                "market=", m.get("ticker"), "yes_ask=", m.get("yes_ask"),
                "close=", m.get("close_time"),
                flush=True,
            )
            c.execute("INSERT INTO ticks (ts,btc,vol) VALUES (?,?,?)",
                      (datetime.now(timezone.utc).isoformat(), p, vol))
            c.commit()
        except Exception as e:
            print("loop error:", e, flush=True)
        time.sleep(5)

if __name__ == "__main__":
    main()
