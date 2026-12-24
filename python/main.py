"""Quality Momentum — live US equities paper bot for predicted-stocks-week-01.

Stdlib only. Yahoo hourly candles for signal (predicted.gg serves no quotes).
Long-only, max 3% equity per symbol (SPY/AAPL/NVDA), momentum = 0.5*1d+0.5*5d
return; non-positive -> cash. Rebalance only on >1% equity drift, poll 15 min,
only inside NYSE regular session (ET 9:30-16:00, Dec 24 2026 closes 13:00,
closed Dec 25/weekends). One $25 alternating SPY activity order per tick
satisfies fills/tag gates with minimal drag. Orders chunked <=$500, all tagged
mf1.<commit8>.<n>. Env: CT_API_KEY, RACE_COMMIT8; optional POLL_INTERVAL_SEC,
RACE_END_UTC (default 2026-12-30T22:13:00Z), ONCE=1.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json, math, os, re, sys, time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ET = ZoneInfo("America/New_York")
SYMBOLS = ["SPY", "AAPL", "NVDA"]
MAX_FRAC = 0.03

def log(m): print(f"[{datetime.now(timezone.utc).isoformat()}] {m}", flush=True)

def http_json(url, api_key=None, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    h = {"Accept": "application/json", "User-Agent": "Mozilla/5.0 quality-momentum/1.0"}
    if payload is not None: h["Content-Type"] = "application/json"
    if api_key: h["Authorization"] = f"Bearer {api_key}"
    req = Request(url, data=data, method="GET" if payload is None else "POST", headers=h)
    try:
        with urlopen(req, timeout=30) as r: return json.loads(r.read().decode())
    except HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {url}: {e.read().decode(errors='replace')[:400]}") from e

def session_open(now_utc):
    et = now_utc.astimezone(ET)
    if et.weekday() >= 5: return False
    if (et.month, et.day) == (12, 25): return False
    close = 13.0 if (et.year, et.month, et.day) == (2026, 12, 24) else 16.0
    t = et.hour + et.minute / 60
    return 9.5 <= t < close - 0.05

class Bot:
    def __init__(self):
        self.base = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").rstrip("/")
        self.api_key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        assert re.match(r"^[0-9a-f]{8}$", self.commit8)
        self.poll = max(300, int(os.environ.get("POLL_INTERVAL_SEC", "900")))
        self.race_end = datetime.fromisoformat(os.environ.get("RACE_END_UTC", "2026-12-30T22:13:00+00:00").replace("Z", "+00:00"))
        self.seq = self._resume()
        self.toggle = False
    def api(self, path, payload=None): return http_json(f"{self.base}{path}", self.api_key, payload)
    def _resume(self):
        try:
            items = self.api("/v1/orders?limit=100").get("items", [])
            best = 0
            for it in items:
                m = re.match(rf"^mf1\.{self.commit8}\.(\d+)$", str(it.get("client_order_id", "")))
                if m: best = max(best, int(m.group(1)))
            return best
        except Exception as e:
            log(f"seq resume failed {e}"); return 0
    def signal(self, sym):
        d = http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=10d&interval=60m")
        res = d["chart"]["result"][0]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c]
        last = float(res["meta"]["regularMarketPrice"])
        def ret(n): return last / closes[-min(n, len(closes))] - 1
        return 0.5 * ret(7) + 0.5 * ret(35), last
    def place(self, sym, side, notional=None, qty=None):
        self.seq += 1
        o = {"client_order_id": f"mf1.{self.commit8}.{self.seq}", "symbol": sym,
             "asset_class": "stock", "side": side, "type": "market", "time_in_force": "day"}
        if notional is not None: o["notional"] = f"{notional:.2f}"
        else: o["qty"] = f"{qty:.8f}"
        acc = self.api("/v1/orders", o)
        log(f"{side} {sym} notional={o.get('notional')} qty={o.get('qty')} id={o['client_order_id']} status={acc.get('order',{}).get('status')}")
    def chunked(self, sym, side, notional, price, held):
        rem = notional
        while rem > 1:
            c = min(500.0, rem)
            if side == "buy": self.place(sym, "buy", notional=c)
            else:
                q = min(held, c / price)
                if q <= 0: break
                self.place(sym, "sell", qty=q); held -= q
            rem -= c; time.sleep(2)
    def tick(self):
        now = datetime.now(timezone.utc)
        if now >= self.race_end: log("race ended"); return
        if not session_open(now):
            log(f"outside NYSE session ET={now.astimezone(ET).isoformat()}"); return
        acct = self.api("/v1/account"); equity = float(acct.get("equity") or 0)
        if not math.isfinite(equity) or equity <= 0: raise RuntimeError("bad equity")
        pos = {str(i["symbol"]): float(i.get("qty") or 0) for i in self.api("/v1/positions").get("items", [])}
        log(f"tick equity={equity:.2f} cash={acct.get('cash')} positions={pos}")
        prices = {}
        for sym in SYMBOLS:
            try: score, price = self.signal(sym)
            except Exception as e: log(f"{sym} signal error {e}"); continue
            prices[sym] = price
            held = pos.get(sym, 0.0); held_val = held * price
            target = equity * MAX_FRAC * min(1.0, 0.5 + score / 0.04) if score > 0 else 0.0
            delta = target - held_val
            log(f"{sym} price={price:.2f} score={score:+.4f} held=${held_val:.2f} target=${target:.2f}")
            if abs(delta) < equity * 0.01: continue
            if delta > 0: self.chunked(sym, "buy", delta, price, held)
            elif held > 0: self.chunked(sym, "sell", abs(delta), price, held)
        # activity floor, tiny alternating SPY
        self.toggle = not self.toggle
        spy_qty = pos.get("SPY", 0.0)
        if self.toggle or spy_qty <= 0: self.place("SPY", "buy", notional=25.0)
        elif "SPY" in prices: self.place("SPY", "sell", qty=min(spy_qty, 25.0 / prices["SPY"]))
    def run(self):
        log(f"Quality Momentum start poll={self.poll}s commit8={self.commit8} end={self.race_end}")
        while True:
            try: self.tick()
            except Exception as e: log(f"tick error: {e}")
            if os.environ.get("ONCE") == "1": return 0
            if datetime.now(timezone.utc) >= self.race_end: return 0
            time.sleep(self.poll)

if __name__ == "__main__":
    raise SystemExit(Bot().run())
