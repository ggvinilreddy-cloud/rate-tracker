import time

import pandas as pd
import pytest

import auth
import rate_core as core


def add_rule(user, **kw):
    cfg = core.load_config(user)
    rule = {"id": kw.pop("id", "r1"), "kind": "fx", "symbol": "USD/INR", "vs": "usd", "op": "above",
            "threshold": 90.0, "cooldown_min": 60, "enabled": True, "last_triggered": None, **kw}
    cfg["alerts"].append(rule)
    core.save_config(user, cfg)
    return rule


# ------------------------------------------------------------------ formatting
def test_fmt_move_never_says_down_negative():
    assert core.fmt_move(-6.0) == "down 6.00%" and core.fmt_move(6.0) == "up 6.00%"


def test_indian_grouping():
    assert core.fmt_price(5460000, indian=True) == "54,60,000.00"
    assert core.fmt_price(1234567.5, indian=True) == "12,34,567.50"
    assert core.fmt_price(5460000) == "5,460,000.00"
    assert core.fmt_price(999.5, indian=True) == "999.5000"


# ---------------------------------------------------------------------- alerts
def test_alert_fires_then_cools_down(api):
    auth.register("alice", "password123")
    add_rule("alice")
    first = core.run_alert_check("alice")[0]
    assert first["met"] and first["fired"]
    second = core.run_alert_check("alice")[0]
    assert second["met"] and not second["fired"]            # still true, but cooling down
    assert len(core.load_log("alice")) == 1


def test_pct_alert_message_wording(api):
    auth.register("alice", "password123")
    add_rule("alice", kind="crypto", symbol="bitcoin", op="down_pct", threshold=5.0)
    r = core.run_alert_check("alice")[0]
    assert r["fired"] and "down 6.00%" in r["message"] and "-6" not in r["message"]


def test_alert_not_met(api):
    auth.register("alice", "password123")
    add_rule("alice", threshold=95.0)
    r = core.run_alert_check("alice")[0]
    assert not r["met"] and not r["fired"] and r["error"] is None


def test_crypto_rules_are_batched_into_one_call(api):
    auth.register("alice", "password123")
    add_rule("alice", id="a", kind="crypto", symbol="bitcoin", op="above", threshold=1)
    add_rule("alice", id="b", kind="crypto", symbol="ethereum", op="above", threshold=1)
    core.run_alert_check("alice")
    assert sum(1 for u, _ in api.calls if u.endswith("/coins/markets")) == 1


def test_users_are_isolated(api):
    auth.register("alice", "password123")
    auth.register("bob", "password123")
    add_rule("alice")
    assert core.load_config("bob")["alerts"] == []
    assert len(core.run_alert_check("alice")) == 1 and core.run_alert_check("bob") == []
    assert core.load_log("bob") == []


def test_run_all_users(api):
    auth.register("alice", "password123")
    auth.register("bob", "password123")
    add_rule("alice")
    out = core.run_all_users()
    assert set(out) == {"alice", "bob"} and out["alice"][0]["fired"]
    assert set(core.run_all_users(only="bob")) == {"bob"}


def test_telegram_goes_to_each_users_own_chat(api, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TOKEN")
    sent = []
    monkeypatch.setattr(core.requests, "post", lambda url, json=None, timeout=None: (sent.append(json) or api._R({})))
    for name, chat in (("alice", "111"), ("bob", "")):
        auth.register(name, "password123")
        cfg = core.load_config(name)
        cfg["telegram_chat_id"] = chat
        core.save_config(name, cfg)
        add_rule(name)
    core.run_all_users(send=True)
    assert [s["chat_id"] for s in sent] == ["111"]           # bob has no chat id, so nothing is sent for him


def test_old_alert_format_migrates():
    a = core.migrate_alert({"pair": "usd/inr", "op": ">", "value": "90"})
    assert a["kind"] == "fx" and a["symbol"] == "USD/INR" and a["op"] == "above" and a["threshold"] == 90.0
    assert core.migrate_alert({"junk": 1}) is None


# ----------------------------------------------------------- cache and offline
def test_second_read_uses_cache(api):
    core.coin_quotes(["bitcoin"])
    n = len(api.calls)
    core.coin_quotes(["bitcoin"])
    assert len(api.calls) == n


def test_offline_falls_back_to_stale_cache(api):
    fresh = core.quote("fx", "USD/INR")
    for e in core._cache().values():
        e["ts"] -= 10 ** 6                                   # everything is now stale
    api.fail = True
    core._fail_until = 0
    core.reset_status()
    assert core.quote("fx", "USD/INR")["price"] == fresh["price"]
    assert core.STATUS["stale_since"] is not None and "no network" in core.STATUS["reason"]


def test_http_429_falls_back_to_stale_cache(api):
    core.coin_quotes(["bitcoin"])
    for e in core._cache().values():
        e["ts"] -= 10 ** 6
    api.code, core._fail_until = 429, 0
    assert core.coin_quotes(["bitcoin"])["bitcoin"]["price"] == 60000.0
    assert "429" in core.STATUS["reason"]


def test_offline_with_empty_cache_raises(api):
    api.fail = True
    with pytest.raises(core.ApiError):
        core.quote("fx", "USD/INR")


def test_failure_triggers_backoff_not_repeated_requests(api):
    core.coin_quotes(["bitcoin"])
    for e in core._cache().values():
        e["ts"] -= 10 ** 6
    api.fail = True
    core._fail_until = 0
    core.coin_quotes(["bitcoin"])
    n = len(api.calls)
    core.coin_quotes(["bitcoin"])                            # within the backoff window
    assert len(api.calls) == n


def test_history_cache_key_does_not_depend_on_todays_date(api):
    """Regression: a date-range URL changes daily, so yesterday's cache could not serve an offline today."""
    core.fx_series("USD", "INR")
    keys = [k for k in core._cache() if k.startswith("fx:USD:INR")]
    assert keys and not any("202" in k for k in keys)


def test_cache_pruning(api):
    cache = core._cache()
    now = time.time()
    cache["old"] = {"ts": now - core.CACHE_MAX_AGE - 5, "data": 1}
    cache["new"] = {"ts": now, "data": 2}
    core._prune(cache, now)
    assert "old" not in cache and "new" in cache
    for i in range(core.CACHE_MAX_ENTRIES + 20):
        cache[f"k{i}"] = {"ts": now - i, "data": i}
    core._prune(cache, now)
    assert len(cache) == core.CACHE_MAX_ENTRIES


# ------------------------------------------------------------------ data/charts
def test_fx_series_daily_and_ma_correct_at_left_edge(api):
    s = core.fx_series("USD", "INR")
    assert len(s) > 100 and s.attrs["fetched_at"]
    view = core.crop(core.add_indicators(s, 7), 7)
    assert view["ma"].notna().all()                          # MA computed on full history, then cropped


def test_card_numbers_from_one_series(api):
    s = core.fx_series("USD", "INR")
    q = core.fx_quote_from_series(s)
    assert q["price"] == 91.0 and q["change"] == pytest.approx(0.011, abs=0.005)
    assert core.range_change(s, 30, q["price"]) > 0


def test_range_change_edge_cases():
    assert core.range_change(pd.Series(dtype=float), 7) is None
    s = pd.Series([100.0, 110.0], index=pd.to_datetime(["2026-01-01", "2026-01-02"]))
    assert core.range_change(s, 7) == pytest.approx(10.0)


def test_rebase_starts_at_100():
    s = pd.Series([50.0, 75.0, 100.0])
    assert list(core.rebase(s)) == [100.0, 150.0, 200.0]


def test_search_coins(api):
    assert core.search_coins("doge")[0]["id"] == "dogecoin"


def test_convert_routes_through_usd(api):
    assert core.convert(1, ("crypto", "bitcoin"), ("fiat", "INR")) == pytest.approx(60000 * 91)
    assert core.convert(91, ("fiat", "INR"), ("fiat", "USD")) == pytest.approx(1.0)
