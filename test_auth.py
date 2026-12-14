import pytest

import auth
import rate_core as core


def test_register_and_login(api):
    assert auth.register("Alice", "correct horse") == "alice"
    assert auth.authenticate("ALICE", "correct horse") == "alice"
    stored = open(core.users_file()).read()
    assert "correct horse" not in stored          # only salt + hash are stored


@pytest.mark.parametrize("name,pw,msg", [
    ("ab", "longenough1", "Username"), ("bad name", "longenough1", "Username"),
    ("../evil", "longenough1", "Username"), ("bob", "short", "at least"), ("bobbobbob", "bobbobbob", "same")])
def test_register_validation(api, name, pw, msg):
    with pytest.raises(auth.AuthError, match=msg):
        auth.register(name, pw)


def test_duplicate_username(api):
    auth.register("alice", "password123")
    with pytest.raises(auth.AuthError, match="taken"):
        auth.register("Alice", "otherpassword")


def test_wrong_password_is_generic(api):
    auth.register("alice", "password123")
    for who in ("alice", "nobody"):
        with pytest.raises(auth.AuthError) as e:
            auth.authenticate(who, "wrongpass")
        assert str(e.value) == auth.GENERIC        # doesn't reveal which usernames exist


def test_lockout_after_repeated_failures(api):
    auth.register("alice", "password123")
    for _ in range(auth.MAX_FAILS):
        with pytest.raises(auth.AuthError):
            auth.authenticate("alice", "nope-nope")
    with pytest.raises(auth.AuthError, match="Too many"):
        auth.authenticate("alice", "password123")   # even the right password is refused while locked


def test_change_password(api):
    auth.register("alice", "password123")
    auth.change_password("alice", "password123", "brandnewpass")
    with pytest.raises(auth.AuthError):
        auth.authenticate("alice", "password123")
    assert auth.authenticate("alice", "brandnewpass") == "alice"
    with pytest.raises(auth.AuthError):
        auth.change_password("alice", "wrong", "whatever123")


def test_delete_user_removes_data(api):
    auth.register("alice", "password123")
    core.save_config("alice", {**core.load_config("alice"), "coins": ["dogecoin"]})
    with pytest.raises(auth.AuthError):
        auth.delete_user("alice", "wrong")
    auth.delete_user("alice", "password123")
    assert not auth.exists("alice") and not (core.BASE_DIR / "users" / "alice").exists()


def test_registration_can_be_closed(api, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "0")
    with pytest.raises(auth.AuthError, match="closed"):
        auth.register("alice", "password123")


def test_legacy_config_imported_for_first_user(api):
    core._write_json(core.BASE_DIR / "rate_config.json",
                     {"fx_pairs": ["GBP/INR"], "alerts": [{"pair": "GBP/INR", "op": ">", "value": 100}]})
    auth.register("alice", "password123")
    cfg = core.load_config("alice")
    assert cfg["fx_pairs"] == ["GBP/INR"] and core.rule_label(cfg["alerts"][0]) == "GBP/INR is above 100"
    auth.register("bob", "password123")
    assert core.load_config("bob")["fx_pairs"] != ["GBP/INR"]
