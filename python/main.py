"""Quality Momentum paper trader for predicted-stocks-week-01."""

import json
import math
import os
import re
import time
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


ET = ZoneInfo("America/New_York")
SYMBOLS = ("SPY", "AAPL", "NVDA")
MAX_FRAC = 0.03
ACTIVITY = 25.0
ORDER_LIMIT = 500.0


def utc_now():
    return datetime.now(timezone.utc)


def log(message):
    print(f"[{utc_now().isoformat()}] {message}", flush=True)


def session_open(now_utc):
    """Use the race-week calendar and stop three minutes before the close."""
    local = now_utc.astimezone(ET)
    if local.weekday() >= 5 or (local.month, local.day) == (12, 25):
        return False
    closing_hour = 13 if local.date().isoformat() == "2026-12-24" else 16
    minute = local.hour * 60 + local.minute
    return 570 <= minute < closing_hour * 60 - 3


def http_json(url, api_key=None, payload=None):
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 quality-momentum/1.0",
        "Accept": "application/json",
    })
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
        request.data = json.dumps(payload).encode()
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        detail = error.read(400).decode(errors="replace")
        raise RuntimeError(f"HTTP {error.code} {url}: {detail}") from error


def target_value(equity, momentum):
    if momentum <= 0:
        return 0.0
    weight = min(1.0, 0.5 + momentum / 0.04)
    return equity * MAX_FRAC * weight


class Bot:
    def __init__(self):
        self.api_key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        if not re.fullmatch("[0-9a-f]{8}", self.commit8):
            raise ValueError("RACE_COMMIT8 must contain eight hexadecimal digits")
        self.base = (os.getenv("PREDICTED_API_URL") or "https://api.predicted.gg").rstrip("/")
        self.poll = max(300, int(os.getenv("POLL_INTERVAL_SEC", "300")))
        end = os.getenv("RACE_END_UTC", "2026-12-30T22:13:00Z")
        self.race_end = datetime.fromisoformat(end.replace("Z", "+00:00"))
        self.prefix = f"mf1.{self.commit8}."
        self.seq = self._resume()
        self.activity_side = "buy"

    def api(self, path, payload=None):
        return http_json(self.base + path, self.api_key, payload)

    def _resume(self):
        highest = 0
        try:
            history = self.api("/v1/orders?limit=100")
            for order in history.get("items", []):
                tag = str(order.get("client_order_id", ""))
                suffix = tag[len(self.prefix):]
                if tag.startswith(self.prefix) and suffix.isdecimal():
                    highest = max(highest, int(suffix))
        except Exception as error:
            log(f"Could not resume order sequence: {error}")
        return highest

    def signal(self, symbol):
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        chart = http_json(url + "?range=10d&interval=60m")["chart"]["result"][0]
        price = float(chart["meta"]["regularMarketPrice"])
        hourly = chart["indicators"]["quote"][0]["close"]
        closes = [float(value) for value in hourly if value]
        if not closes or not math.isfinite(price) or price <= 0:
            raise ValueError("Missing closes or invalid market price")
        daily = price / closes[max(0, len(closes) - 7)] - 1
        weekly = price / closes[max(0, len(closes) - 35)] - 1
        return (daily + weekly) / 2, price

    def place(self, symbol, side, amount, price, held):
        now = utc_now()
        if now >= self.race_end or not session_open(now):
            raise RuntimeError("Trading window closed")
        self.seq += 1
        tag = f"{self.prefix}{self.seq}"
        order = {
            "symbol": symbol,
            "side": side,
            "client_order_id": tag,
            "asset_class": "stock",
            "type": "market",
            "time_in_force": "day",
        }
        if side == "buy":
            order["notional"] = f"{amount:.2f}"
        else:
            order["qty"] = f"{min(held, amount / price):.8f}"
        result = self.api("/v1/orders", order)
        status = result.get("order", {}).get("status")
        log(f"{tag} {side} {symbol} ${amount:.2f} status={status}")

    def rebalance(self, symbol, held, price, delta):
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        while remaining > 1:
            amount = min(remaining, ORDER_LIMIT)
            if side == "sell":
                amount = min(amount, held * price)
                if amount <= 0:
                    break
            self.place(symbol, side, amount, price, held)
            change = amount / price
            held = held + change if side == "buy" else max(0, held - change)
            remaining -= amount
            time.sleep(2)
        return held

    def activity(self, held, price, cap):
        value = held * price
        can_buy = value + ACTIVITY <= cap
        if can_buy and (self.activity_side == "buy" or held <= 0):
            self.place("SPY", "buy", ACTIVITY, price, held)
            self.activity_side = "sell"
        elif held > 0:
            self.place("SPY", "sell", min(value, ACTIVITY), price, held)
            self.activity_side = "buy"

    def tick(self):
        now = utc_now()
        if now >= self.race_end or not session_open(now):
            log(f"Outside trading window: {now.astimezone(ET)}")
            return

        account = self.api("/v1/account")
        equity = float(account.get("equity") or 0)
        if not math.isfinite(equity) or equity <= 0:
            raise ValueError("Invalid account equity")
        positions = {
            row["symbol"]: float(row.get("qty") or 0)
            for row in self.api("/v1/positions").get("items", [])
        }
        log(f"Equity=${equity:.2f} cash={account.get('cash')} positions={positions}")
        spy = None
        for symbol in SYMBOLS:
            try:
                momentum, price = self.signal(symbol)
            except Exception as error:
                log(f"Skipping {symbol}: {error}")
                continue
            held = positions.get(symbol, 0.0)
            target = target_value(equity, momentum)
            delta = target - held * price
            log(f"{symbol} momentum={momentum:+.4f} target=${target:.2f} drift=${delta:.2f}")
            if abs(delta) > equity * 0.01:
                held = self.rebalance(symbol, held, price, delta)
            if symbol == "SPY":
                spy = held, price
        if spy is not None:
            self.activity(*spy, equity * MAX_FRAC)

    def run(self):
        log(f"Quality Momentum poll={self.poll}s commit={self.commit8} end={self.race_end}")
        while utc_now() < self.race_end:
            try:
                self.tick()
            except Exception as error:
                log(f"Tick failed: {error}")
            if os.getenv("ONCE") == "1" or utc_now() >= self.race_end:
                break
            time.sleep(self.poll)
        return 0


if __name__ == "__main__":
    raise SystemExit(Bot().run())
