"""Fake Frankfurter / CoinGecko used by the tests (no network needed)."""
import re
import time
from datetime import date, timedelta

import requests

COINS = {"bitcoin": ("btc", "Bitcoin", 60000.0), "ethereum": ("eth", "Ethereum", 3000.0),
         "dogecoin": ("doge", "Dogecoin", 0.1)}


class FakeApi:
    def __init__(self):
        self.fail = False
        self.code = 200
        self.inr = 91.0
        self.btc_change = -6.0
        self.calls = []

    class _R:
        def __init__(self, data, code=200):
            self._d, self.status_code, self.ok = data, code, code < 400

        def json(self):
            return self._d

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(str(self.status_code))

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params))
        if self.fail:
            raise requests.ConnectionError("no network")
        if self.code != 200:
            return self._R({}, self.code)
        p = params or {}
        if url.endswith("/currencies"):
            return self._R({"USD": "US Dollar", "INR": "Indian Rupee", "EUR": "Euro"})
        if url.endswith("/latest"):
            return self._R({"base": "USD", "rates": {"INR": self.inr, "EUR": 0.9}})
        m = re.search(r"/(\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)$", url)
        if m:
            a, b = date.fromisoformat(m[1]), date.fromisoformat(m[2])
            out, d = {}, a
            while d <= b:
                if d.weekday() < 5:
                    out[str(d)] = {p["symbols"]: round(self.inr - 0.01 * (b - d).days, 4)}
                d += timedelta(days=1)
            return self._R({"rates": out})
        if url.endswith("/coins/markets"):
            ids = p["ids"].split(",") if p.get("ids") else list(COINS)
            rows = []
            for i in ids:
                if i in COINS:
                    sym, name, price = COINS[i]
                    rows.append({"id": i, "symbol": sym, "name": name, "current_price": price,
                                 "price_change_percentage_24h": self.btc_change if i == "bitcoin" else 1.2})
            return self._R(rows)
        if "market_chart" in url:
            now = time.time() * 1000
            return self._R({"prices": [[now - 86400000 * (180 - i), 50000 + i * 50] for i in range(181)]})
        if url.endswith("/search"):
            return self._R({"coins": [{"id": "dogecoin", "name": "Dogecoin", "symbol": "DOGE"}]})
        raise AssertionError(url)
