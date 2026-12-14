"""Accounts: registration, sign-in, password change, deletion.

Passwords are never stored: only a random per-user salt and a PBKDF2-HMAC-SHA256 hash.
Repeated wrong passwords lock the account for a few minutes. Streamlit keeps the signed-in
user in st.session_state, so a browser refresh signs you out (cron alerts still run).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import shutil
import time
from datetime import datetime, timezone

import rate_core as core

USER_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD = 8
ITERATIONS = 240_000
MAX_FAILS = 5
LOCK_SECONDS = 300
GENERIC = "Invalid username or password."


class AuthError(Exception):
    pass


def registration_open() -> bool:
    return os.environ.get("ALLOW_REGISTRATION", "1").lower() not in ("0", "false", "no")


def _load() -> dict:
    return core._read_json(core.users_file(), {})


def _save(users: dict) -> None:
    core._write_json(core.users_file(), users)
    try:
        os.chmod(core.users_file(), 0o600)
    except OSError:
        pass


def _hash(password: str, salt: bytes, iters: int = ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters).hex()


def normalize(username: str) -> str:
    return (username or "").strip().lower()


def exists(username: str) -> bool:
    return normalize(username) in _load()


def register(username: str, password: str) -> str:
    if not registration_open():
        raise AuthError("Registration is closed on this server.")
    user = normalize(username)
    if not USER_RE.match(user):
        raise AuthError("Username must be 3-32 characters: letters, numbers, . _ -")
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")
    if password.lower() == user:
        raise AuthError("Password can't be the same as the username.")
    users = _load()
    if user in users:
        raise AuthError("That username is taken.")
    first = not users
    salt = secrets.token_bytes(16)
    users[user] = {"salt": salt.hex(), "hash": _hash(password, salt), "iters": ITERATIONS,
                   "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "fails": 0, "locked_until": 0}
    _save(users)
    cfg = core.load_config(user)
    legacy = core.BASE_DIR / "rate_config.json"       # import a pre-accounts config once
    if first and legacy.exists():
        old = core._read_json(legacy, {})
        cfg.update({k: v for k, v in old.items() if k in core.DEFAULT_CONFIG})
    core.save_config(user, cfg)
    return user


def authenticate(username: str, password: str) -> str:
    user = normalize(username)
    users = _load()
    rec = users.get(user)
    if rec is None:
        _hash(password, b"\x00" * 16)          # keep timing similar for unknown users
        raise AuthError(GENERIC)
    now = time.time()
    if rec.get("locked_until", 0) > now:
        mins = int((rec["locked_until"] - now) // 60) + 1
        raise AuthError(f"Too many attempts. Try again in about {mins} minute(s).")
    ok = hmac.compare_digest(_hash(password, bytes.fromhex(rec["salt"]), rec.get("iters", ITERATIONS)),
                             rec["hash"])
    if ok:
        if rec.get("fails"):
            rec["fails"] = 0
            _save(users)
        return user
    rec["fails"] = rec.get("fails", 0) + 1
    if rec["fails"] >= MAX_FAILS:
        rec["fails"] = 0
        rec["locked_until"] = now + LOCK_SECONDS
    _save(users)
    raise AuthError(GENERIC)


def change_password(username: str, old: str, new: str) -> None:
    user = authenticate(username, old)
    if len(new) < MIN_PASSWORD:
        raise AuthError(f"New password must be at least {MIN_PASSWORD} characters.")
    users = _load()
    salt = secrets.token_bytes(16)
    users[user].update({"salt": salt.hex(), "hash": _hash(new, salt), "iters": ITERATIONS})
    _save(users)


def delete_user(username: str, password: str) -> None:
    user = authenticate(username, password)
    users = _load()
    users.pop(user, None)
    _save(users)
    shutil.rmtree(core.BASE_DIR / "users" / user, ignore_errors=True)
