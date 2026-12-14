"""Drives the real Streamlit script headlessly (login, dashboard, alerts, offline)."""
import pytest
from streamlit.testing.v1 import AppTest

import auth
import rate_core as core

APP = str(__import__("pathlib").Path(__file__).resolve().parent.parent / "rate_tracker.py")


def run(at=None):
    if at is None:
        at = AppTest.from_file(APP, default_timeout=30)
    return at.run()


def texts(elements):
    return [e.value for e in elements]


def test_login_wall_then_register(api):
    at = run()
    assert not at.exception and at.title[0].value.endswith("Rate tracker")
    assert "Rates that matter" not in " ".join(texts(at.title))      # dashboard hidden before sign-in
    at.text_input[2].set_value("alice")                               # register form
    at.text_input[3].set_value("password123")
    at.text_input[4].set_value("password123")
    next(b for b in at.button if b.label == "Create account").click()
    at.run()
    assert not at.exception and at.session_state["user"] == "alice"
    assert "Rates that matter to you" in texts(at.title)


def test_bad_login_shows_generic_error(api):
    auth.register("alice", "password123")
    at = run()
    at.text_input[0].set_value("alice")
    at.text_input[1].set_value("wrong-password")
    next(b for b in at.button if b.label == "Sign in").click()
    at.run()
    assert texts(at.error) == [auth.GENERIC] and "user" not in at.session_state


def signed_in(api, name="alice"):
    auth.register(name, "password123")
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["user"] = name
    return run(at)


def test_dashboard_cards_and_no_exceptions(api):
    at = signed_in(api)
    assert not at.exception
    labels = [m.label for m in at.metric]
    assert any("USD/INR" in l for l in labels) and any("Bitcoin" in l for l in labels)
    assert all(m.value != "n/a" for m in at.metric if "USD/INR" in m.label or "Bitcoin" in m.label)


def test_add_rule_through_the_form(api):
    at = signed_in(api)
    assert at.number_input[0].value == pytest.approx(91 * 1.02, abs=0.01)   # threshold pre-filled from live price
    next(b for b in at.button if b.label == "Add rule").click()
    at.run()
    assert not at.exception and len(core.load_config("alice")["alerts"]) == 1


def test_alert_fires_in_ui(api):
    auth.register("alice", "password123")
    core.save_config("alice", {**core.load_config("alice"), "alerts": [
        {"id": "r1", "kind": "fx", "symbol": "USD/INR", "vs": "usd", "op": "above", "threshold": 90,
         "cooldown_min": 60, "enabled": True, "last_triggered": None}]})
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["user"] = "alice"
    at.run()
    assert any("above your limit of 90" in e for e in texts(at.error)) and len(at.toast) == 1
    at.run()
    assert len(at.toast) == 0 and len(texts(at.error)) == 1           # banner stays, no repeat toast


def test_each_user_sees_only_their_own_rules(api):
    auth.register("alice", "password123")
    auth.register("bob", "password123")
    core.save_config("alice", {**core.load_config("alice"), "alerts": [
        {"id": "r1", "kind": "fx", "symbol": "USD/INR", "vs": "usd", "op": "above", "threshold": 90,
         "cooldown_min": 60, "enabled": True, "last_triggered": None}]})
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["user"] = "bob"
    at.run()
    assert not at.exception and not at.error and len(at.toast) == 0


def test_offline_banner_uses_cache(api):
    at = signed_in(api)
    for e in core._cache().values():
        e["ts"] -= 10 ** 6
    api.fail, core._fail_until = True, 0
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["user"] = "alice"
    at.run()
    assert not at.exception
    assert any("Offline or rate-limited" in w.value for w in at.warning)
    assert any("USD/INR" in m.label and m.value != "n/a" for m in at.metric)


def test_sign_out(api):
    at = signed_in(api)
    next(b for b in at.button if b.label == "Sign out").click()
    at.run()
    assert "user" not in at.session_state and not at.exception
