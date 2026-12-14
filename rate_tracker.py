"""Rate tracker: FX (Frankfurter) + crypto (CoinGecko), with accounts.

Run: streamlit run rate_tracker.py
"""
import uuid

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import auth
import rate_core as core

st.set_page_config(page_title="Rate tracker", page_icon="💱", layout="wide")
core.reset_status()

try:  # optional: pip install streamlit-autorefresh
    from streamlit_autorefresh import st_autorefresh
except ImportError:
    st_autorefresh = None


# ===================================================================== sign-in
def render_login() -> None:
    st.title("💱 Rate tracker")
    st.caption("Sign in to see your own watchlist, alerts and history.")
    tabs = st.tabs(["Sign in", "Create account"] if auth.registration_open() else ["Sign in"])
    with tabs[0]:
        with st.form("login_form"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            go_in = st.form_submit_button("Sign in", type="primary")
        if go_in:
            try:
                st.session_state["user"] = auth.authenticate(u, p)
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))
    if len(tabs) > 1:
        with tabs[1]:
            with st.form("register_form"):
                u2 = st.text_input("Choose a username", help="3-32 characters: letters, numbers, . _ -")
                p2 = st.text_input("Choose a password", type="password",
                                   help=f"At least {auth.MIN_PASSWORD} characters")
                p3 = st.text_input("Repeat password", type="password")
                make = st.form_submit_button("Create account")
            if make:
                if p2 != p3:
                    st.error("The passwords don't match.")
                else:
                    try:
                        st.session_state["user"] = auth.register(u2, p2)
                        st.rerun()
                    except auth.AuthError as exc:
                        st.error(str(exc))


user = st.session_state.get("user")
if not user or not auth.exists(user):
    st.session_state.pop("user", None)
    render_login()
    st.stop()

cfg = core.load_config(user)
fmt = lambda p: core.fmt_price(p, cfg["indian"])  # noqa: E731


def save(**changes):
    cfg.update(changes)
    core.save_config(user, cfg)


# ================================================================ alert check
# Runs on every rerun, so a browser refresh (or the auto-refresh timer) triggers it.
alert_results = core.run_alert_check(user, send=True)
for r in alert_results:
    if r["fired"]:
        st.toast(f"🔔 {r['message']}", icon="🚨")

# ==================================================================== sidebar
sb = st.sidebar
sb.title("💱 Rate tracker")
sb.caption(f"Signed in as **{user}**")
if sb.button("Sign out", width="stretch"):
    st.session_state.pop("user", None)
    st.rerun()
sb.divider()

currencies = core.fx_currencies()
codes = sorted(currencies)
with sb.expander("Add an FX pair"):
    c1, c2 = st.columns(2)
    base = c1.selectbox("From", codes, index=codes.index("USD") if "USD" in codes else 0)
    quote = c2.selectbox("To", codes, index=codes.index("INR") if "INR" in codes else 0)
    if st.button("Add pair", width="stretch"):
        pair = f"{base}/{quote}"
        if base != quote and pair not in cfg["fx_pairs"]:
            save(fx_pairs=cfg["fx_pairs"] + [pair])
            st.rerun()

pairs = sb.multiselect("FX pairs (clear one to remove it)", cfg["fx_pairs"], default=cfg["fx_pairs"])
if pairs != cfg["fx_pairs"]:
    save(fx_pairs=pairs)

vs_options = ["usd", "inr", "eur", "gbp"]
vs = sb.radio("Crypto quoted in", vs_options, index=vs_options.index(cfg["vs"]) if cfg["vs"] in vs_options else 0,
              horizontal=True, format_func=str.upper)
if vs != cfg["vs"]:
    save(vs=vs)

coins: list = []
try:
    coins = core.top_coins(vs)
except core.ApiError as exc:
    sb.warning(f"Couldn't load the coin list: {exc}")
extra_names = cfg["coin_names"]
coin_ids = [c["id"] for c in coins] + [c for c in cfg["coins"] if c not in {c["id"] for c in coins}]
picked = sb.multiselect("Coins (top 100 + ones you added)", coin_ids,
                        default=[c for c in cfg["coins"] if c in coin_ids],
                        format_func=lambda i: core.coin_name(i, coins, extra_names))
if picked != cfg["coins"] and (coins or picked):
    save(coins=picked)

with sb.expander("Search any coin"):
    q = st.text_input("Name or symbol", key="coin_q")
    if q and len(q.strip()) >= 2:
        try:
            found = core.search_coins(q)
        except core.ApiError as exc:
            found = []
            st.caption(f"Search unavailable: {exc}")
        if found:
            by_id = {f["id"]: f for f in found}
            choice = st.selectbox("Results", list(by_id),
                                  format_func=lambda i: f"{by_id[i]['name']} ({by_id[i]['symbol'].upper()})")
            if st.button("Add coin", width="stretch") and choice not in cfg["coins"]:
                f = by_id[choice]
                save(coins=cfg["coins"] + [choice],
                     coin_names={**cfg["coin_names"], choice: f"{f['name']} ({f['symbol'].upper()})"})
                st.rerun()

# ------------------------------------------------------------------- assets
assets = [("fx", p, p) for p in cfg["fx_pairs"]] + \
         [("crypto", c, f"{core.coin_name(c, coins, extra_names)} · {vs.upper()}") for c in cfg["coins"]]
key_of = {f"{k}:{s}": (k, s, lab) for k, s, lab in assets}
pinned = sb.multiselect("Pin to top", list(key_of), default=[k for k in cfg["pinned"] if k in key_of],
                        format_func=lambda k: key_of[k][2])
if pinned != cfg["pinned"]:
    save(pinned=pinned)
assets_sorted = [key_of[k] for k in pinned] + [v for k, v in key_of.items() if k not in pinned]

sb.divider()
sb.subheader("Chart")
days = sb.radio("Range", [7, 30, 90], index=1, horizontal=True, format_func=lambda d: f"{d}d")
window = sb.slider("Average window (days)", 2, 30, cfg["ma_window"])
show_ma = sb.toggle("Moving average", cfg["show_ma"])
show_ema = sb.toggle("Exponential MA", cfg["show_ema"])
show_boll = sb.toggle("Bollinger bands", cfg["show_boll"])
normalise = sb.toggle("Normalise to 100 (compare assets)", False)
sb.divider()
sb.subheader("Display")
show_trend = sb.toggle("Sparklines + range change on cards", cfg["show_trend"],
                       help="Needs one price-history request per coin; turn off to save CoinGecko calls.")
indian = sb.toggle("Indian digit grouping (12,34,567)", cfg["indian"])
auto = sb.number_input("Auto-refresh every N min (0 = off)", 0, 120, cfg["autorefresh_min"])
prefs = dict(ma_window=window, show_ma=show_ma, show_ema=show_ema, show_boll=show_boll,
             show_trend=show_trend, indian=indian, autorefresh_min=int(auto))
if any(cfg[k] != v for k, v in prefs.items()):
    save(**prefs)
    fmt = lambda p: core.fmt_price(p, cfg["indian"])  # noqa: E731
if auto:
    if st_autorefresh:
        st_autorefresh(interval=int(auto) * 60_000, key="auto")
    else:
        sb.caption("Install `streamlit-autorefresh` to enable this.")
if sb.button("Refresh now", width="stretch"):
    core.clear_memory_cache()
    st.rerun()


# ================================================================== the page
def safe_series(kind, symbol):
    try:
        return core.get_series(kind, symbol, vs)
    except (core.ApiError, KeyError, ValueError) as exc:
        st.warning(f"No data for {symbol}: {exc}")
        return pd.Series(dtype=float)


st.title("Rates that matter to you")
banner = st.container()
for r in alert_results:
    if r["met"]:
        st.error(f"🚨 **Alert:** {r['message']}")

tab_dash, tab_alerts, tab_conv, tab_acct = st.tabs(["Dashboard", "Alerts", "Converter", "Account"])

# ------------------------------------------------------------------ dashboard
with tab_dash:
    if not assets_sorted:
        st.info("Pick FX pairs or coins in the sidebar.")

    try:  # one batched call for every selected coin
        coin_q = core.coin_quotes(cfg["coins"], vs)
    except core.ApiError as exc:
        coin_q = {}
        st.warning(f"Crypto prices unavailable: {exc}")

    for row_start in range(0, len(assets_sorted), 4):
        cols = st.columns(4)
        for col, (kind, symbol, label) in zip(cols, assets_sorted[row_start:row_start + 4]):
            pin = "📌 " if f"{kind}:{symbol}" in pinned else ""
            try:
                series = pd.Series(dtype=float)
                if kind == "fx":
                    series = safe_series(kind, symbol)
                    q = core.fx_quote_from_series(series)
                else:
                    q = coin_q.get(symbol)
                    if q is None:
                        raise core.ApiError("no data")
                    if show_trend:
                        series = safe_series(kind, symbol)
                spark = None
                rng = None
                if len(series):
                    view = core.crop(series.to_frame("p"), days)["p"]
                    spark = [float(x) for x in view.values]
                    rng = core.range_change(series, days, q["price"])
                col.metric(pin + label, fmt(q["price"]),
                           f"{q['change']:+.2f}%" if q["change"] is not None else None,
                           chart_data=spark if spark and len(spark) > 1 else None,
                           chart_type="line", border=True)
                bits = [f"{days}d: {rng:+.2f}%"] if rng is not None else []
                bits.append(f"updated {core.fmt_ts(q.get('ts'))}")
                col.caption(" · ".join(bits))
            except (core.ApiError, KeyError, ValueError) as exc:
                col.metric(pin + label, "n/a", border=True)
                col.caption(str(exc))
    st.caption("Big change = since yesterday (crypto: CoinGecko 24h; FX: last two ECB business-day "
               "rates, so FX stays flat over weekends).")

    if assets_sorted:
        labels = {a[2]: a for a in assets_sorted}
        chosen = st.multiselect("Chart", list(labels), default=list(labels)[:1])
        fig = go.Figure()
        series_by_label = {}
        for lab in chosen:
            kind, symbol, _ = labels[lab]
            s = safe_series(kind, symbol)
            if not s.empty:
                series_by_label[lab] = s
        multi = len(series_by_label) > 1
        use_norm = normalise or len(series_by_label) > 2
        if len(series_by_label) > 2 and not normalise:
            st.caption("More than two assets, so values are normalised to 100.")

        export = {}
        for i, (lab, s) in enumerate(series_by_label.items()):
            # indicators use the full history, then crop, so the left edge of 7d is accurate
            full = core.add_indicators(s, window, show_ema, show_boll)
            if use_norm:
                view = core.crop(full[["price"]], days)
                view["price"] = core.rebase(view["price"])
            else:
                view = core.crop(full, days)
            export[lab] = view
            axis = "y2" if (multi and not use_norm and i == 1) else "y"
            fig.add_trace(go.Scatter(x=view.index, y=view["price"], name=lab, yaxis=axis, mode="lines"))
            if not multi:
                if show_boll and "upper" in view:
                    for col_name, nm in (("upper", "Upper band"), ("lower", "Lower band")):
                        fig.add_trace(go.Scatter(x=view.index, y=view[col_name], name=nm,
                                                 line=dict(width=1, dash="dot", color="gray")))
                if show_ma:
                    fig.add_trace(go.Scatter(x=view.index, y=view["ma"], name=f"{window}d MA",
                                             line=dict(dash="dash", width=2)))
                if show_ema:
                    fig.add_trace(go.Scatter(x=view.index, y=view["ema"], name=f"{window}d EMA",
                                             line=dict(dash="dashdot", width=2)))
        fig.update_layout(
            height=460, hovermode="x unified", margin=dict(l=10, r=10, t=30, b=10),
            legend=dict(orientation="h", y=-0.15),
            yaxis=dict(title="Index (start = 100)" if use_norm else None),
            yaxis2=dict(overlaying="y", side="right", showgrid=False) if multi and not use_norm else None)
        if series_by_label:
            st.plotly_chart(fig, width="stretch")
            if multi and not use_norm:
                st.caption("Two assets: the second uses the right-hand axis. "
                           "Moving averages show for a single asset.")
            if multi:
                table = pd.concat({lab: v["price"] for lab, v in export.items()}, axis=1)
            else:
                table = next(iter(export.values())).copy()
            table.index.name = "date"
            st.download_button("⬇️ Download chart data (CSV)", table.to_csv().encode("utf-8"),
                               file_name=f"rates_{days}d.csv", mime="text/csv")

# --------------------------------------------------------------------- alerts
with tab_alerts:
    st.subheader("New rule")
    c1, c2, c3 = st.columns(3)
    kind = c1.radio("Type", ["fx", "crypto"], horizontal=True,
                    format_func=lambda k: "FX pair" if k == "fx" else "Crypto")
    if kind == "fx":
        symbol = c2.selectbox("Pair", cfg["fx_pairs"] or ["USD/INR"], key="al_pair")
        rule_name = symbol
    else:
        symbol = c2.selectbox("Coin", coin_ids, format_func=lambda i: core.coin_name(i, coins, extra_names),
                              key="al_coin")
        rule_name = core.coin_name(symbol, coins, extra_names)
    op = c3.selectbox("Condition", list(core.OPS), format_func=lambda o: core.OPS[o])

    # live value next to the threshold, so you can see how far away a rule is
    current = None
    try:
        current = core.quote(kind, symbol, vs)
    except (core.ApiError, KeyError, ValueError):
        pass
    sig = (kind, symbol, op)
    if st.session_state.get("al_sig") != sig:
        st.session_state["al_sig"] = sig
        if "pct" in op:
            st.session_state["al_thr"] = 5.0
        elif current:
            st.session_state["al_thr"] = round(current["price"] * (1.02 if op == "above" else 0.98), 4)
        else:
            st.session_state["al_thr"] = 0.0
    c4, c5, c6 = st.columns(3)
    thr = c4.number_input("Percent" if "pct" in op else "Threshold", key="al_thr",
                          min_value=0.0, format="%.4f")
    cool = c5.number_input("Cooldown (minutes)", 0, 10_080, 60,
                           help="Don't repeat the same alert more often than this.")
    if current:
        note = f"Right now: **{fmt(current['price'])}**"
        if "pct" in op and current["change"] is not None:
            note += f" ({current['change']:+.2f}% today)"
        elif thr and current["price"]:
            note += f" - threshold is {((thr / current['price']) - 1) * 100:+.2f}% away"
        c6.write("")
        c6.caption(note)
    if st.button("Add rule", type="primary"):
        cfg["alerts"].append({"id": uuid.uuid4().hex[:8], "kind": kind, "symbol": symbol, "name": rule_name,
                              "vs": vs, "op": op, "threshold": thr, "cooldown_min": cool, "enabled": True,
                              "last_triggered": None})
        core.save_config(user, cfg)
        st.rerun()

    st.subheader("Rules")
    if not cfg["alerts"]:
        st.caption("No rules yet. Example: USD/INR is above 90.")
    status = {r["rule"]["id"]: r for r in alert_results}
    for rule in list(cfg["alerts"]):
        r = status.get(rule["id"], {})
        a, b, c, d = st.columns([5, 3, 1, 1])
        a.write(f"**{core.rule_label(rule)}**")
        if r.get("error"):
            b.caption(f"⚠️ {r['error']}")
        elif r.get("met"):
            b.caption("🔴 condition met" + (" (just fired)" if r.get("fired") else " (cooling down)"))
        elif r.get("price") is not None:
            b.caption(f"🟢 now {fmt(r['price'])}")
        on = c.checkbox("On", rule.get("enabled", True), key=f"on_{rule['id']}")
        if on != rule.get("enabled", True):
            rule["enabled"] = on
            core.save_config(user, cfg)
            st.rerun()
        if d.button("🗑", key=f"del_{rule['id']}"):
            cfg["alerts"] = [x for x in cfg["alerts"] if x["id"] != rule["id"]]
            core.save_config(user, cfg)
            st.rerun()

    st.subheader("Triggered history")
    log = core.load_log(user)
    if log:
        st.dataframe(pd.DataFrame(log[::-1]), hide_index=True, width="stretch")
    else:
        st.caption("Nothing has triggered yet.")
    st.caption("Alerts here fire while you're signed in with a page open. For Telegram alerts while "
               "you're away, set your chat id in the Account tab; the server schedules `check_alerts.py`.")

# ------------------------------------------------------------------ converter
with tab_conv:
    st.subheader("Converter")
    coin_map = {c["id"]: c for c in coins}
    options = [("fiat", c) for c in codes] + [("crypto", i) for i in coin_map]

    def label_of(o):
        return o[1] if o[0] == "fiat" else f"{coin_map[o[1]]['symbol'].upper()} · {coin_map[o[1]]['name']}"

    def short(o):
        return o[1] if o[0] == "fiat" else coin_map[o[1]]["symbol"].upper()

    c1, c2, c3 = st.columns([2, 3, 3])
    amount = c1.number_input("Amount", value=100.0, min_value=0.0, format="%.6f")
    d_from = options.index(("fiat", "USD")) if ("fiat", "USD") in options else 0
    d_to = options.index(("fiat", "INR")) if ("fiat", "INR") in options else 0
    src = c2.selectbox("From", options, index=d_from, format_func=label_of)
    dst = c3.selectbox("To", options, index=d_to, format_func=label_of)
    try:
        out = core.convert(amount, src, dst)
        one = core.convert(1.0, src, dst)
        st.metric(f"{fmt(amount)} {short(src)} =", f"{fmt(out)} {short(dst)}")
        st.caption(f"1 {short(src)} = {fmt(one)} {short(dst)} (routed through USD)")
    except (core.ApiError, ZeroDivisionError) as exc:
        st.warning(f"Can't convert right now: {exc}")

# -------------------------------------------------------------------- account
with tab_acct:
    st.subheader(f"Account: {user}")
    st.markdown("**Telegram alerts**")
    st.caption("Message your bot once, then paste your numeric chat id here (e.g. from @userinfobot). "
               "The server needs `TELEGRAM_BOT_TOKEN` set for messages to send.")
    tg = st.text_input("Telegram chat id", value=cfg.get("telegram_chat_id", ""))
    t1, t2 = st.columns(2)
    if t1.button("Save chat id"):
        save(telegram_chat_id=tg.strip())
        st.success("Saved.")
    if t2.button("Send test message"):
        ok = core.send_telegram(f"Rate tracker test for {user}: it works.", tg.strip())
        st.success("Sent!") if ok else st.error("Couldn't send. Check the chat id and that the server has "
                                               "TELEGRAM_BOT_TOKEN set.")
    st.divider()
    st.markdown("**Change password**")
    with st.form("pw_form", clear_on_submit=True):
        old = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password", help=f"At least {auth.MIN_PASSWORD} characters")
        go_pw = st.form_submit_button("Change password")
    if go_pw:
        try:
            auth.change_password(user, old, new)
            st.success("Password changed.")
        except auth.AuthError as exc:
            st.error(str(exc))
    st.divider()
    with st.expander("Delete account"):
        st.warning("This permanently deletes your watchlist, alerts and history.")
        pw_del = st.text_input("Confirm with your password", type="password", key="pw_del")
        if st.button("Delete my account"):
            try:
                auth.delete_user(user, pw_del)
                st.session_state.pop("user", None)
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))

# ------------------------------------------------------------ offline banner
if core.STATUS["stale_since"]:
    banner.warning(f"📴 Offline or rate-limited ({core.STATUS['reason']}). "
                   f"Showing the last successful fetch from {core.fmt_ts(core.STATUS['stale_since'])}.")
