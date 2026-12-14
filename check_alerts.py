"""Standalone alert checker for ALL accounts. Run from cron; no browser needed.

    python check_alerts.py                 # check everyone, send Telegram where configured
    python check_alerts.py --no-send       # dry run
    python check_alerts.py --user alice    # one account only

Env: TELEGRAM_BOT_TOKEN (bot token, shared by the server), COINGECKO_DEMO_KEY (optional),
     RATE_TRACKER_DIR (folder holding users.json and users/; defaults to this folder).
Each user sets their own Telegram chat id in the app (Account tab).
Exit code: 0 ok, 2 if any rule could not be evaluated.
"""
import sys

import rate_core as core


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    send = "--no-send" not in argv
    only = argv[argv.index("--user") + 1] if "--user" in argv and argv.index("--user") + 1 < len(argv) else None
    all_results = core.run_all_users(send=send, only=only)
    if not all_results:
        print("No accounts found.")
        return 0
    errors = 0
    for user, results in all_results.items():
        print(f"== {user}")
        if not results:
            print("   no alert rules")
        for r in results:
            label = core.rule_label(r["rule"])
            if r["error"]:
                errors += 1
                print(f"   [ERROR]   {label}: {r['error']}")
            elif r["fired"]:
                print(f"   [FIRED]   {r['message']}")
            elif r["met"]:
                print(f"   [ACTIVE]  {r['message']} (in cooldown)")
            else:
                print(f"   [ok]      {label} - {r['message'] or 'now ' + core.fmt_price(r['price'])}")
    if core.STATUS["stale_since"]:
        print("Note: some data came from the offline cache:", core.STATUS["reason"])
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
