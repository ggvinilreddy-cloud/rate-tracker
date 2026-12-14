"""Shared core for the rate tracker: API access, offline cache, per-user config, alerts.

Used by the Streamlit app (rate_tracker.py) and the standalone alert checker
(check_alerts.py), so cron can run everyone's alerts with no browser open.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

BASE_DIR = Path(os.environ.get("RATE_TRACKER_DIR", Path(__file__).resolve().parent))

FRANKFURTER = "https://api.frankfurter.dev/v1"
COINGECKO = "https://api.coingecko.com/api/v3"
COINGECKO_KEY = os.environ.get("COINGECKO_DEMO_KEY")  # optional free demo key

TTL_LIVE = 300                 # 5 min: current prices (protects CoinGecko's free limit)
TTL_HISTORY_FX = 6 * 3600
TTL_HISTORY_CRYPTO = 900
TTL_LISTS = 24 * 3600
HISTORY_DAYS = 180             # fetched once; indicators use it all, the app crops to 7/30/90
BACKOFF_SECONDS = 60           # after a failure, wait before touching the network again
CACHE_MAX_AGE = 14 * 86400     # prune cache entries older than this
CACHE_MAX_ENTRIES = 400

FALLBACK_CURRENCIES = {
    "USD": "US Dollar", "EUR": "Euro", "INR": "Indian Rupee", "GBP": "British Pound",
    "JPY": "Japanese Yen", "AUD": "Australian Dollar", "CAD": "Canadian Dollar",
    "CHF": "Swiss Franc", "CNY": "Chinese Renminbi Yuan", "SGD": "Singapore Dollar",
}

DEFAULT_CONFIG = {
    "fx_pairs": ["USD/INR", "EUR/USD"],
    "coins": ["bitcoin", "ethereum"],
    "coin_names": {},            # id -> "Name (SYM)" for coins outside the top 100
    "pinned": [],                # asset keys like "fx:USD/INR" or "crypto:bitcoin"
    "vs": "usd",
    "show_ma": True,
    "ma_window": 7,
    "show_ema": False,
    "show_boll": False,
    "show_trend": True,          # sparklines + range change on cards
    "indian": False,             # 12,34,567 digit grouping
    "autorefresh_min": 0,
    "telegram_chat_id": "",
    "alerts": [],
}

OPS = {
    "above": "is above",
    "below": "is below",
    "up_pct": "is up at least (24h/1d)",
    "down_pct": "is down at least (24h/1d)",
}


class ApiError(Exception):
    pass


# ----------------------------------------------------------------------- paths
def cache_file() -> Path:
    return BASE_DIR / ".rate_cache.json"


def users_file() -> Path:
    return BASE_DIR / "users.json"


def user_dir(user: str) -> Path:
    d = BASE_DIR / "users" / user       # usernames are validated by auth.py ([a-z0-9_.-])
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_users() -> list[str]:
    return sorted(_read_json(users_file(), {}))


# ----------------------------------------------------------------- run status
_tls = threading.local()


class _Status:
    """Per-thread (= per Streamlit session) record of whether stale cache was used."""

    def _d(self):
        if not hasattr(_tls, "d"):
            _tls.d = {"stale_since": None, "reason": None}
        return _tls.d

    def __getitem__(self, k):
        return self._d()[k]

    def __setitem__(self, k, v):
        self._d()[k] = v


STATUS = _Status()


def reset_status() -> None:
    STATUS["stale_since"] = None
    STATUS["reason"] = None


# ---------------------------------------------------------------- json helpers
def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------- cache
_lock = threading.Lock()
_cache_mem: dict | None = None
_cache_path: Path | None = None
_fail_until = 0.0


def _cache() -> dict:
    global _cache_mem, _cache_path
    if _cache_mem is None or _cache_path != cache_file():
        _cache_path = cache_file()
        _cache_mem = _read_json(_cache_path, {})
    return _cache_mem


def clear_memory_cache() -> None:
    global _cache_mem, _fail_until
    _cache_mem = None
    _fail_until = 0.0


def _prune(cache: dict, now: float) -> None:
    for k in [k for k, v in cache.items() if now - v["ts"] > CACHE_MAX_AGE]:
        del cache[k]
    if len(cache) > CACHE_MAX_ENTRIES:
        for k in sorted(cache, key=lambda k: cache[k]["ts"])[: len(cache) - CACHE_MAX_ENTRIES]:
            del cache[k]


def fetch_meta(url: str, params: dict | None = None, ttl: int = TTL_LIVE, key: str | None = None):
    """GET json with a disk cache. Returns (data, fetched_at_timestamp).

    Falls back to the stale cache on any failure. Pass a stable `key` for requests whose
    URL changes every day (date ranges), otherwise yesterday's entry could never be
    reused when you are offline today."""
    global _fail_until
    key = key or url + "?" + json.dumps(params or {}, sort_keys=True)
    cache = _cache()
    entry = cache.get(key)
    now = time.time()
    if entry and now - entry["ts"] < ttl:
        return entry["data"], entry["ts"]

    def use_stale(reason: str):
        if entry:
            ts = entry["ts"]
            cur = STATUS["stale_since"]
            STATUS["stale_since"] = ts if cur is None else min(cur, ts)
            if STATUS["reason"] is None or not reason.startswith("recent request failed"):
                STATUS["reason"] = reason          # keep the real cause, not the later "waiting" note
            return entry["data"], ts
        raise ApiError(reason)

    if now < _fail_until:
        return use_stale("recent request failed, waiting before retrying")

    headers = {"User-Agent": "rate-tracker/2.0"}
    if COINGECKO_KEY and url.startswith(COINGECKO):
        headers["x-cg-demo-api-key"] = COINGECKO_KEY
    try:
        r = requests.get(url, params=params, timeout=10, headers=headers)
        if r.status_code == 429:
            raise ApiError("rate limited (HTTP 429)")
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError, ApiError) as exc:
        _fail_until = now + BACKOFF_SECONDS
        reason = str(exc) if isinstance(exc, ApiError) else f"{type(exc).__name__}: {exc}"
        return use_stale(reason)

    with _lock:
        cache[key] = {"ts": now, "data": data}
        _prune(cache, now)
        try:
            _write_json(cache_file(), cache)
        except OSError:
            pass
    return data, now


def fetch(url: str, params: dict | None = None, ttl: int = TTL_LIVE, key: str | None = None):
    return fetch_meta(url, params, ttl, key)[0]


# ----------------------------------------------------------- per-user settings
OLD_OPS = {">": "above", ">=": "above", "<": "below", "<=": "below",
           "above": "above", "below": "below", "over": "above", "under": "below"}


def migrate_alert(a: dict, vs: str = "usd") -> dict | None:
    """Convert an old-format alert ({'pair','op','value'}) to the current schema."""
    if a.get("id") and a.get("kind") in ("fx", "crypto") and a.get("op") in OPS:
        a.setdefault("cooldown_min", 60)
        a.setdefault("enabled", True)
        a.setdefault("last_triggered", None)
        a.setdefault("vs", vs)
        return a
    symbol = a.get("pair") or a.get("symbol") or a.get("asset") or ""
    op = OLD_OPS.get(str(a.get("op") or a.get("condition") or a.get("direction") or "").lower())
    thr = a.get("value", a.get("threshold", a.get("level")))
    if not symbol or op is None or thr is None:
        return None
    kind = "fx" if "/" in symbol else "crypto"
    symbol = symbol.upper() if kind == "fx" else symbol.lower()
    try:
        thr = float(thr)
    except (TypeError, ValueError):
        return None
    return {"id": uuid.uuid4().hex[:8], "kind": kind, "symbol": symbol, "vs": vs,
            "op": op, "threshold": thr, "cooldown_min": 60, "enabled": True,
            "last_triggered": a.get("last_triggered")}


def load_config(user: str) -> dict:
    raw = _read_json(user_dir(user) / "config.json", {})
    cfg = {**{k: (v.copy() if isinstance(v, (list, dict)) else v) for k, v in DEFAULT_CONFIG.items()}, **raw}
    cfg["alerts"] = [m for m in (migrate_alert(dict(a), cfg.get("vs", "usd"))
                                 for a in cfg.get("alerts", [])) if m]
    return cfg


def save_config(user: str, cfg: dict) -> None:
    _write_json(user_dir(user) / "config.json", cfg)


def load_log(user: str) -> list:
    return _read_json(user_dir(user) / "alert_log.json", [])


def append_log(user: str, entries: list) -> None:
    if entries:
        _write_json(user_dir(user) / "alert_log.json", (load_log(user) + entries)[-200:])


# --------------------------------------------------------------------- listing
def fx_currencies() -> dict:
    try:
        data = fetch(f"{FRANKFURTER}/currencies", ttl=TTL_LISTS)
        return data if isinstance(data, dict) and data else FALLBACK_CURRENCIES
    except ApiError:
        return FALLBACK_CURRENCIES


def top_coins(vs: str = "usd") -> list:
    """Top 100 coins by market cap (used for the coin picker and converter)."""
    return fetch(f"{COINGECKO}/coins/markets", {
        "vs_currency": vs, "order": "market_cap_desc", "per_page": 100, "page": 1,
        "price_change_percentage": "24h"}, ttl=TTL_LIVE)


def search_coins(query: str) -> list:
    """Search CoinGecko for any coin (not just the top 100)."""
    data = fetch(f"{COINGECKO}/search", {"query": query.strip()}, ttl=3600)
    return [{"id": c["id"], "name": c["name"], "symbol": c["symbol"]}
            for c in data.get("coins", [])[:15]]


def coin_name(coin_id: str, coins: list | None = None, extra: dict | None = None) -> str:
    for c in coins or []:
        if c["id"] == coin_id:
            return f"{c['name']} ({c['symbol'].upper()})"
    if extra and coin_id in extra:
        return extra[coin_id]
    return coin_id.replace("-", " ").title()


# ------------------------------------------------------------------ price data
def _fx_chunk(base: str, quote: str, start: date, end: date, idx: int):
    data, ts = fetch_meta(f"{FRANKFURTER}/{start}..{end}", {"base": base, "symbols": quote},
                          ttl=TTL_HISTORY_FX, key=f"fx:{base}:{quote}:{idx}")
    return data.get("rates", {}), ts


def fx_series(base: str, quote: str, days: int = HISTORY_DAYS) -> pd.Series:
    """Daily ECB rates, fetched in <=90-day chunks to stay in daily resolution."""
    today = date.today()
    rates: dict = {}
    stamps = []
    end, remaining, idx = today, days, 0
    while remaining > 0:
        span = min(remaining, 89)
        start = end - timedelta(days=span)
        r, ts = _fx_chunk(base, quote, start, end, idx)
        rates.update(r)
        stamps.append(ts)
        end = start - timedelta(days=1)
        remaining -= span + 1
        idx += 1
    s = pd.Series({pd.Timestamp(d): v[quote] for d, v in rates.items() if quote in v}, dtype=float)
    s = s.sort_index()
    s.attrs["fetched_at"] = min(stamps) if stamps else None
    return s


def crypto_series(coin_id: str, vs: str = "usd", days: int = HISTORY_DAYS) -> pd.Series:
    data, ts = fetch_meta(f"{COINGECKO}/coins/{coin_id}/market_chart",
                          {"vs_currency": vs, "days": days, "interval": "daily"},
                          ttl=TTL_HISTORY_CRYPTO, key=f"cg:chart:{coin_id}:{vs}:{days}")
    s = pd.Series({pd.Timestamp(ms, unit="ms").normalize(): p for ms, p in data.get("prices", [])},
                  dtype=float).sort_index()
    s.attrs["fetched_at"] = ts
    return s


def get_series(kind: str, symbol: str, vs: str = "usd") -> pd.Series:
    if kind == "fx":
        base, quote = symbol.split("/")
        return fx_series(base, quote)
    return crypto_series(symbol, vs)


def coin_quotes(ids: list, vs: str = "usd") -> dict:
    """One batched CoinGecko call for many coins: {id: {price, change, ts}}."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    data, ts = fetch_meta(f"{COINGECKO}/coins/markets",
                          {"vs_currency": vs, "ids": ",".join(ids), "price_change_percentage": "24h"},
                          ttl=TTL_LIVE, key=f"cg:quotes:{vs}:{','.join(ids)}")
    out = {}
    for c in data:
        chg = c.get("price_change_percentage_24h")
        out[c["id"]] = {"price": float(c["current_price"]),
                        "change": float(chg) if chg is not None else None, "ts": ts}
    return out


def fx_quote_from_series(s: pd.Series) -> dict:
    """Price and change since the previous published business day."""
    if s.empty:
        raise ApiError("no data")
    chg = (s.iloc[-1] / s.iloc[-2] - 1) * 100 if len(s) > 1 else None
    return {"price": float(s.iloc[-1]), "change": float(chg) if chg is not None else None,
            "ts": s.attrs.get("fetched_at")}


def quote(kind: str, symbol: str, vs: str = "usd") -> dict:
    """{price, change % since yesterday, ts}. Crypto: CoinGecko 24h change. FX: last two
    ECB business-day rates (derived from the same cached series the chart uses)."""
    if kind == "fx":
        return fx_quote_from_series(get_series("fx", symbol))
    q = coin_quotes([symbol], vs).get(symbol)
    if not q:
        raise ApiError(f"no data for {symbol}")
    return q


def range_change(s: pd.Series, days: int, last_price: float | None = None) -> float | None:
    """% change from the start of the last `days` days to the latest price."""
    view = s[s.index >= s.index.max() - pd.Timedelta(days=days)] if len(s) else s
    if len(view) < 2:
        return None
    end = last_price if last_price is not None else float(view.iloc[-1])
    return (end / float(view.iloc[0]) - 1) * 100


# ------------------------------------------------------------------ indicators
def add_indicators(s: pd.Series, window: int = 7, ema: bool = False, boll: bool = False) -> pd.DataFrame:
    df = pd.DataFrame({"price": s})
    df["ma"] = s.rolling(window, min_periods=window).mean()
    if ema:
        df["ema"] = s.ewm(span=window, adjust=False).mean()
    if boll:
        sd = s.rolling(window, min_periods=window).std()
        df["upper"] = df["ma"] + 2 * sd
        df["lower"] = df["ma"] - 2 * sd
    return df


def crop(df: pd.DataFrame, days: int) -> pd.DataFrame:
    if df.empty:
        return df
    return df[df.index >= df.index.max() - pd.Timedelta(days=days)]


def rebase(s: pd.Series) -> pd.Series:
    s = s.dropna()
    return s / s.iloc[0] * 100 if len(s) else s


# ------------------------------------------------------------------- converter
def usd_per_unit(kind: str, code: str) -> float:
    if kind == "fiat":
        if code == "USD":
            return 1.0
        rates = fetch(f"{FRANKFURTER}/latest", {"base": "USD"}, ttl=TTL_LIVE).get("rates", {})
        if code not in rates:
            raise ApiError(f"no rate for {code}")
        return 1.0 / rates[code]
    q = coin_quotes([code], "usd").get(code)
    if not q:
        raise ApiError(f"no price for {code}")
    return q["price"]


def convert(amount: float, src: tuple[str, str], dst: tuple[str, str]) -> float:
    """Convert between any fiat/crypto pair by routing through USD."""
    return amount * usd_per_unit(*src) / usd_per_unit(*dst)


# ------------------------------------------------------------------ formatting
def _indian_group(digits: str) -> str:
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def fmt_price(p: float, indian: bool = False) -> str:
    if abs(p) >= 1000:
        whole, dec = f"{abs(p):.2f}".split(".")
        whole = _indian_group(whole) if indian else f"{int(whole):,}"
        return f"{'-' if p < 0 else ''}{whole}.{dec}"
    if abs(p) >= 1:
        return f"{p:,.4f}"
    return f"{p:.6g}"


def fmt_move(pct: float) -> str:
    """'up 6.00%' / 'down 6.00%' (never 'down -6.00%')."""
    return f"{'up' if pct >= 0 else 'down'} {abs(pct):.2f}%"


def fmt_ts(ts: float | None) -> str:
    if not ts:
        return "unknown"
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%H:%M") if dt.date() == date.today() else dt.strftime("%d %b %H:%M")


# ---------------------------------------------------------------------- alerts
def _rule_name(rule: dict) -> str:
    if rule["kind"] == "fx":
        return rule["symbol"]
    return rule.get("name") or rule["symbol"].replace("-", " ").title()


def rule_label(rule: dict) -> str:
    suffix = "" if rule["kind"] == "fx" else f" in {rule.get('vs', 'usd').upper()}"
    unit = "%" if rule["op"] in ("up_pct", "down_pct") else ""
    return f"{_rule_name(rule)}{suffix} {OPS[rule['op']]} {rule['threshold']:g}{unit}"


def evaluate_rule(rule: dict, q: dict, indian: bool = False) -> dict:
    price, chg = q["price"], q.get("change")
    thr = float(rule["threshold"])
    name, op = _rule_name(rule), rule["op"]
    if op == "above":
        met, msg = price > thr, f"{name} is {fmt_price(price, indian)}, above your limit of {thr:g}"
    elif op == "below":
        met, msg = price < thr, f"{name} is {fmt_price(price, indian)}, below your limit of {thr:g}"
    else:
        if chg is None:
            return {"price": price, "change": None, "met": False, "message": f"{name}: no change data"}
        met = chg >= thr if op == "up_pct" else chg <= -thr
        word = "up" if op == "up_pct" else "down"
        msg = f"{name} is {fmt_move(chg)} (alert: {word} {thr:g}% or more), now {fmt_price(price, indian)}"
    return {"price": price, "change": chg, "met": met, "message": msg}


def send_telegram(text: str, chat_id: str) -> bool:
    """Bot token comes from the server's environment; each user supplies their own chat id."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not (token and chat_id):
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat_id, "text": text}, timeout=10)
        return r.ok
    except requests.RequestException:
        return False


def run_alert_check(user: str, send: bool = False) -> list:
    """Evaluate every enabled rule of one user.

    Returns one dict per rule: rule, met, fired (met AND not cooling down), message,
    error. Newly fired rules are stamped, logged, and sent to the user's Telegram chat
    if `send` is set. Crypto rules are batched into one CoinGecko call per quote currency."""
    cfg = load_config(user)
    indian = bool(cfg.get("indian"))
    now = datetime.now(timezone.utc)
    active = [r for r in cfg["alerts"] if r.get("enabled", True)]

    coin_data: dict = {}
    groups: dict = {}
    for r in active:
        if r["kind"] == "crypto":
            groups.setdefault(r.get("vs", "usd"), set()).add(r["symbol"])
    for vs, ids in groups.items():
        try:
            coin_data[vs] = coin_quotes(sorted(ids), vs)
        except ApiError as exc:
            coin_data[vs] = exc

    results, log_entries, changed = [], [], False
    for rule in cfg["alerts"]:
        res = {"rule": rule, "met": False, "fired": False, "message": "", "error": None,
               "price": None, "change": None}
        results.append(res)
        if not rule.get("enabled", True):
            res["message"] = "disabled"
            continue
        try:
            if rule["kind"] == "crypto":
                d = coin_data[rule.get("vs", "usd")]
                if isinstance(d, Exception):
                    raise d
                if rule["symbol"] not in d:
                    raise ApiError(f"no data for {rule['symbol']}")
                q = d[rule["symbol"]]
            else:
                q = quote("fx", rule["symbol"])
            res.update(evaluate_rule(rule, q, indian))
        except (ApiError, KeyError, ValueError) as exc:
            res["error"] = str(exc)
            continue
        if res["met"]:
            cooling = False
            last = rule.get("last_triggered")
            if last:
                try:
                    cooling = now - datetime.fromisoformat(last) < timedelta(
                        minutes=float(rule.get("cooldown_min", 60)))
                except ValueError:
                    pass
            if not cooling:
                res["fired"] = True
                rule["last_triggered"] = now.isoformat(timespec="seconds")
                changed = True
                log_entries.append({"time": rule["last_triggered"], "rule": rule_label(rule),
                                    "message": res["message"]})
                if send:
                    send_telegram(f"Rate alert: {res['message']}", cfg.get("telegram_chat_id", ""))
    if changed:
        save_config(user, cfg)
        append_log(user, log_entries)
    return results


def run_all_users(send: bool = False, only: str | None = None) -> dict:
    """{username: results} for every account (used by check_alerts.py)."""
    return {u: run_alert_check(u, send=send) for u in list_users() if only in (None, u)}
