import auth
import check_alerts
import rate_core as core


def test_cli_checks_every_user(api, capsys):
    for name in ("alice", "bob"):
        auth.register(name, "password123")
    cfg = core.load_config("alice")
    cfg["alerts"].append({"id": "r1", "kind": "fx", "symbol": "USD/INR", "vs": "usd", "op": "above",
                          "threshold": 90, "cooldown_min": 60, "enabled": True, "last_triggered": None})
    core.save_config("alice", cfg)
    assert check_alerts.main(["--no-send"]) == 0
    out = capsys.readouterr().out
    assert "== alice" in out and "[FIRED]" in out and "== bob" in out and "no alert rules" in out
    assert check_alerts.main(["--user", "bob"]) == 0
    assert "== alice" not in capsys.readouterr().out


def test_cli_exit_code_2_on_errors(api):
    auth.register("alice", "password123")
    cfg = core.load_config("alice")
    cfg["alerts"].append({"id": "r1", "kind": "crypto", "symbol": "no-such-coin", "vs": "usd", "op": "above",
                          "threshold": 1, "cooldown_min": 60, "enabled": True, "last_triggered": None})
    core.save_config("alice", cfg)
    assert check_alerts.main(["--no-send"]) == 2
