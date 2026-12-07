import numpy as np
import pandas as pd

from stock_analyzer.backtest import summarize
from stock_analyzer.data import to_3min
from stock_analyzer.strategy import Params, simulate_day

NOSLIP = Params(slippage=0.0)


def day(closes, start=100.0):
    idx = pd.date_range("2026-11-24 09:30", periods=len(closes), freq="3min", tz="America/New_York")
    opens = [start] + list(closes[:-1])
    return pd.DataFrame({"open": opens, "high": closes, "low": closes, "close": closes}, index=idx)


def test_take_profit_on_steady_climb():
    t = simulate_day(day(list(np.linspace(100, 103, 30))), NOSLIP)
    assert t.reason == "TAKE_PROFIT" and t.ret >= 0.02


def test_trailing_drop_after_run_up():
    closes = [100, 100.5, 101, 101.5, 101.9, 101.1, 101.0, 101.0]  # up 1.9% then falls 0.8%
    t = simulate_day(day(closes), NOSLIP)
    assert t.reason == "TRAILING_DROP"


def test_stop_loss():
    t = simulate_day(day([100, 99.6, 99.2, 98.9, 98.8]), NOSLIP)
    assert t.reason == "STOP_LOSS"


def test_choppy_exit():
    closes = [100, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.2]
    t = simulate_day(day(closes), Params(slippage=0.0, trail_drop=0.05, stop_loss=0.05))
    assert t.reason == "CHOPPY"


def test_end_of_day_when_nothing_happens():
    t = simulate_day(day([100, 100.1, 100.0, 100.05, 100.0, 100.02]), NOSLIP)
    assert t.reason == "END_OF_DAY"


def test_slippage_reduces_return():
    closes = list(np.linspace(100, 103, 30))
    assert simulate_day(day(closes), Params()).ret < simulate_day(day(closes), NOSLIP).ret


def test_resample_to_3min_regular_hours_only():
    idx = pd.date_range("2026-11-24 09:00", "2026-11-24 16:30", freq="1min", tz="America/New_York")
    df = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 10}, index=idx)
    out = to_3min(df)
    assert out.index[0].strftime("%H:%M") == "09:30" and out.index[-1].strftime("%H:%M") == "15:57"
    assert len(out) == 130 and out["volume"].iloc[0] == 30


def test_summarize():
    t = simulate_day(day(list(np.linspace(100, 103, 30))), NOSLIP)
    s = summarize([t, t])
    assert s["trades"] == 2 and s["win_rate"] == 1.0


def test_live_mode_does_not_force_end_of_day():
    from stock_analyzer.monitor import decide
    bars = day([100, 100.1, 100.0, 100.05, 100.0, 100.02])
    assert decide(bars, NOSLIP, final=False)[0] == "HOLD"
    assert decide(bars, NOSLIP, final=True)[0] == "SELL"


def test_live_decision_matches_backtest_when_replayed():
    from stock_analyzer.monitor import decide
    closes = list(np.linspace(100, 103, 30))
    bars = day(closes)
    expected = simulate_day(bars, NOSLIP)
    for n in range(2, len(bars) + 1):
        action, detail = decide(bars.iloc[:n], NOSLIP, final=(n == len(bars)))
        if action == "SELL":
            assert expected.reason in detail
            break
    else:
        raise AssertionError("never sold")


def test_buy_signal_fires_once_at_entry_bar():
    from stock_analyzer.monitor import decide
    bars = day([100, 100.1, 100.0, 100.05])
    p = Params(slippage=0.0, entry_delay=1)
    acts = [decide(bars.iloc[:n], p)[0] for n in range(1, 5)]
    assert acts == ["WAIT", "BUY", "HOLD", "HOLD"]


def test_notify_is_noop_without_env(monkeypatch):
    from stock_analyzer import notify
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert notify.send("hi") is False


def test_notify_posts_and_hides_token_on_failure(monkeypatch, capsys):
    from stock_analyzer import notify
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "SECRET123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    calls = []

    class R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda req, timeout: calls.append(req) or R())
    assert notify.send("BUY NVDA") is True and "SECRET123" in calls[0].full_url

    def boom(req, timeout): raise OSError(req.full_url)
    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    assert notify.send("x") is False
    assert "SECRET123" not in capsys.readouterr().out


def test_giveback_example_from_readme():
    # entry 100, peak 103 (+3%), 60% give-back -> sell at or below 101.20
    p = Params(slippage=0.0, take_profit=0, trail_drop=0, giveback=0.6, stop_loss=0.05)
    t = simulate_day(day([100, 101, 102, 103, 102.5, 101.5, 101.2, 101.0]), p)
    assert t.reason == "GIVEBACK" and abs(t.exit - 101.2) < 1e-9


def test_giveback_waits_until_armed():
    # only up 0.3% (< 0.5% arm), then dips: give-back must not fire
    p = Params(slippage=0.0, take_profit=0, trail_drop=0, giveback=0.6, stop_loss=0.05)
    t = simulate_day(day([100, 100.3, 100.05, 100.0, 100.1]), p)
    assert t.reason == "END_OF_DAY"


def test_giveback_off_by_default_keeps_old_behaviour():
    closes = [100, 100.5, 101, 101.5, 101.9, 101.1, 101.0, 101.0]
    assert simulate_day(day(closes), NOSLIP).reason == "TRAILING_DROP"


def test_hold_shows_giveback_sell_price():
    from stock_analyzer.monitor import decide
    p = Params(slippage=0.0, take_profit=0, trail_drop=0, giveback=0.6, stop_loss=0.05)
    action, detail = decide(day([100, 101, 103, 102.8]), p, final=False)
    assert action == "HOLD" and "sell if below 101.20" in detail


def test_scanner_score_and_top():
    from stock_analyzer import scanner
    idx = pd.date_range("2026-08-01", periods=30, freq="B")
    up = pd.DataFrame({"Open": 100.0, "High": 104.0, "Low": 99.0,
                       "Close": np.linspace(100, 110, 30), "Volume": 5e6}, index=idx)
    s = scanner.score(up, target=0.03)
    assert s["hit_rate"] == 1.0 and s["trend_up"] and s["dollar_vol_M"] > 200
    table = pd.DataFrame({
        "AAA": {"hit_rate": 0.5, "dollar_vol_M": 900.0, "trend_up": True, "avg_range_%": 4.0, "premkt_%": 1.0},
        "BBB": {"hit_rate": 0.9, "dollar_vol_M": 50.0, "trend_up": True, "avg_range_%": 6.0, "premkt_%": None},
        "CCC": {"hit_rate": 0.8, "dollar_vol_M": 900.0, "trend_up": False, "avg_range_%": 5.0, "premkt_%": None},
    }).T
    assert scanner.top(table, 3) == ["CCC", "AAA"]  # BBB illiquid
    assert scanner.top(table, 3, require_uptrend=True) == ["AAA"]
    from stock_analyzer.messages import plain
    msg = plain(scanner.format_message(table, ["AAA"], 0.03))
    row = [ln for ln in msg.splitlines() if ln.startswith("AAA")][0]
    assert "50%" in row and "4.0%" in row and "+1.00%" in row and "not a forecast" in msg


def test_journal_row_and_day_summary(tmp_path):
    from stock_analyzer.monitor import JOURNAL_COLS, day_summary, log_trade
    p = Params(slippage=0.0, take_profit=0, trail_drop=0, giveback=0.6, stop_loss=0.05)
    t = simulate_day(day([100, 101, 102, 103, 102.5, 101.5, 101.2, 101.0]), p)
    f = tmp_path / "j.csv"
    log_trade("NVDA", t, p, path=f)
    log_trade("TSLA", t, p, path=f)
    rows = pd.read_csv(f)
    assert list(rows.columns) == JOURNAL_COLS and len(rows) == 2
    assert rows.loc[0, "reason"] == "GIVEBACK" and abs(rows.loc[0, "ret_pct"] - 1.2) < 1e-6
    from stock_analyzer.messages import plain
    msg = plain(day_summary({"NVDA": t}))
    assert "✅ NVDA  +1.20% · give-back · best +3.00%" in msg and "Average +1.20% · 1 of 1 won" in msg
    assert "No trades closed today" in day_summary({})


def test_scanner_split_handles_batch_and_single():
    from stock_analyzer.scanner import _split
    idx = pd.date_range("2026-11-02", periods=3, freq="B")
    one = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1}, index=idx)
    batch = pd.concat({"AAA": one, "BBB": one * float("nan")}, axis=1)
    out = _split(batch, ["AAA", "BBB", "CCC"])
    assert list(out) == ["AAA"]  # BBB empty, CCC missing
    assert list(_split(one, ["ZZZ"])) == ["ZZZ"]


# ---------- breakout entry (RECOMMENDED preset) ----------
from stock_analyzer.strategy import (RECOMMENDED, breakout_entry, market_ok,  # noqa: E402
                                     opening_range_high, simulate_session)
from dataclasses import replace as _replace  # noqa: E402

BRK = _replace(RECOMMENDED, slippage=0.0)
OR_BARS = [100, 100.5, 101, 100.6, 100.2, 100.4, 100.8, 100.3, 100.1, 100.5, 100.7, 100.2, 100.4, 100.6, 100.5]


def qqq(green=True, n=40):
    step = 0.05 if green else -0.05
    return day([100 + step * (i + 1) for i in range(n)])


def test_market_filter_known_after_first_bars():
    assert market_ok(qqq(True), BRK) is True
    assert market_ok(qqq(False), BRK) is False
    assert market_ok(qqq(True, n=3), BRK) is None  # only 09:30-09:36 bars: not known yet


def test_breakout_buys_bar_after_close_above_opening_range():
    closes = OR_BARS + [101.5, 102, 103, 104, 103.5, 102.5, 102.2, 102.0]  # 10:15 bar closes above 101
    bars = day(closes)
    assert opening_range_high(bars, BRK) == 101
    assert breakout_entry(bars, BRK) == 16
    t = simulate_session(bars, BRK, index_bars=qqq(True))
    assert t is not None and t.entry == bars["open"].iloc[16] and t.reason == "GIVEBACK"


def test_no_trade_when_market_red_or_no_breakout_in_time():
    bars = day(OR_BARS + [101.5, 102, 103, 104])
    assert simulate_session(bars, BRK, index_bars=qqq(False)) is None
    late = day(OR_BARS + [100.5] * 17 + [102, 103])  # first close above 101 is the 11:06 bar
    assert breakout_entry(late, BRK) is None


def test_decide_breakout_states():
    from stock_analyzer.monitor import decide
    bars = day(OR_BARS + [101.5, 102, 103, 104, 103.5, 102.5, 102.2, 102.0])
    acts = [decide(bars.iloc[:n], BRK, index_bars=qqq(True))[0] for n in range(1, len(bars) + 1)]
    assert acts[:15] == ["WAIT"] * 15                 # opening range still forming
    assert acts[15] == "BUY"                          # 10:15 bar closed above the range high
    assert "SELL" in acts and acts.index("SELL") > 16
    assert decide(bars, BRK, index_bars=qqq(False))[0] == "SKIP"
    flat = day(OR_BARS + [100.5] * 20)
    assert decide(flat, BRK, index_bars=qqq(True))[0] == "SKIP"   # past 11:00, no breakout


def test_chop_rule_can_be_turned_off():
    closes = [100, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.4, 99.9, 100.2]
    t = simulate_day(day(closes), Params(slippage=0.0, trail_drop=0.05, stop_loss=0.05, chop_flips=0))
    assert t.reason == "END_OF_DAY"


def test_session_close_early_days():
    import datetime as dt
    from stock_analyzer.monitor import session_close
    assert session_close(dt.date(2026, 11, 27)) == "13:00"   # day after Thanksgiving
    assert session_close(dt.date(2027, 11, 26)) == "13:00"
    assert session_close(dt.date(2026, 12, 24)) == "13:00"
    assert session_close(dt.date(2026, 11, 25)) == "16:00"


def test_gap_up_rule_skips_big_gap_ups():
    from stock_analyzer.monitor import decide
    bars = day(OR_BARS + [101.5, 102, 103, 104, 103.5, 102.5, 102.2, 102.0])  # opens at 100
    assert simulate_session(bars, BRK, index_bars=qqq(True), prev_close=96.0) is None   # +4.2% gap
    assert simulate_session(bars, BRK, index_bars=qqq(True), prev_close=98.0) is not None  # +2.0%
    assert simulate_session(bars, BRK, index_bars=qqq(True), prev_close=None) is not None  # unknown: trade
    action, detail = decide(bars, BRK, index_bars=qqq(True), prev_close=96.0)
    assert action == "SKIP" and "gapped up +4.2%" in detail


def test_live_uses_only_completed_bars():
    from stock_analyzer.monitor import complete_bars
    idx = pd.date_range("2026-11-24 09:30", "2026-11-24 09:40", freq="1min", tz="America/New_York")
    raw = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 10}, index=idx)
    ny = lambda hm: pd.Timestamp(f"2026-11-24 {hm}", tz="America/New_York")
    got = complete_bars(raw, ny("09:40:20"))       # 09:39 bar is still forming
    assert [t.strftime("%H:%M") for t in got.index] == ["09:30", "09:33", "09:36"]
    got = complete_bars(raw.iloc[:8], ny("09:39:05"))  # 09:38 minute not published yet
    assert [t.strftime("%H:%M") for t in got.index] == ["09:30", "09:33"]
    got = complete_bars(raw.iloc[:8], ny("09:41:30"))  # still missing after 2 extra minutes: accept
    assert [t.strftime("%H:%M") for t in got.index] == ["09:30", "09:33", "09:36"]


def test_archive_merges_and_dedupes(tmp_path):
    from stock_analyzer.archive import load, merge_save
    idx = pd.date_range("2026-11-24 09:30", periods=5, freq="5min", tz="America/New_York")
    a = pd.DataFrame({"Open": 1.0, "High": 2.0, "Low": 0.5, "Close": 1.5, "Volume": 10}, index=idx)
    assert merge_save("ZZZ", "5m", a.iloc[:3], root=tmp_path) == 3
    b = a.iloc[2:].copy(); b["Close"] = 9.0            # overlaps one bar, newer value wins
    assert merge_save("ZZZ", "5m", b, root=tmp_path) == 5
    got = load("ZZZ", "5m", root=tmp_path)
    assert got.index[0] == idx[0] and got.loc[idx[2], "close"] == 9.0 and str(got.index.tz) == "America/New_York"


def test_review_wilson_and_verdicts():
    from stock_analyzer.review import review, wilson
    lo, hi = wilson(8, 10)
    assert 0.48 < lo < 0.50 and 0.93 < hi < 0.95
    row = lambda d, r: {"date": d, "ret_pct": r, "reason": "GIVEBACK", "settings": "entry=breakout sl=0.03"}
    few = pd.DataFrame([row("2026-11-30", 1.0), row("2026-12-01", -0.5)])
    assert "TOO EARLY" in review(few)
    days = [f"2026-12-{d:02d}" for d in range(1, 41 // 1) if d <= 28]
    bad = pd.DataFrame([row(days[i % len(days)], -1.5 if i % 4 else 0.5) for i in range(40)])
    assert "WORSE" in review(bad)
    old = pd.DataFrame([{"date": "2026-11-25", "ret_pct": 1.6, "reason": "CHOPPY", "settings": "tp=0.0 sl=0.03"}])
    out = review(old)
    assert "no trades with the recommended preset yet" in out and "1 older trades" in out


# ---------- hourly updates on bought stocks ----------
from types import SimpleNamespace  # noqa: E402

NY_TZ = "America/New_York"


def test_hourly_report_since_buy_then_last_hour_then_since_sell():
    from stock_analyzer.monitor import HourlyReport
    from stock_analyzer.strategy import Trade
    r = HourlyReport(60)
    t0 = pd.Timestamp("2026-11-24 10:18:15", tz=NY_TZ)
    r.bought("AAA", t0)
    r.update("AAA", 101.0, entry=100.0, line=97.0)
    assert not r.due(t0 + pd.Timedelta(minutes=30))
    from stock_analyzer.messages import plain
    m1 = plain(r.message(pd.Timestamp("2026-11-24 11:00:15", tz=NY_TZ)))
    assert m1.splitlines()[0] == "🕐 Hourly update · 12:00 am"
    assert "since buy +1.00%" in m1 and "last hour" not in m1 and "Sells below 97.00" in m1
    r.update("AAA", 102.01)
    m2 = plain(r.message(pd.Timestamp("2026-11-24 12:00:15", tz=NY_TZ)))
    assert "last hour +1.00% · since buy +2.01%" in m2
    trade = SimpleNamespace(entry=100.0, exit=101.9, reason="GIVEBACK", ret=0.019)
    r.sold("AAA", trade, 102.0)
    r.update("AAA", 100.98)
    m3 = plain(r.message(pd.Timestamp("2026-11-24 13:00:15", tz=NY_TZ)))
    assert "AAA  sold (+1.90%) · now 100.98" in m3 and "since the sale -1.00%" in m3 and "last hour" not in m3
    r.update("AAA", None)
    assert "no price right now" in r.message(pd.Timestamp("2026-11-24 14:00:15", tz=NY_TZ))
    assert r.waiting(pd.Timestamp("2026-11-24 15:57", tz=NY_TZ))   # 15:00 still to come
    r.message(pd.Timestamp("2026-11-24 15:00:15", tz=NY_TZ))
    assert not r.waiting(pd.Timestamp("2026-11-24 15:57", tz=NY_TZ))
    off = HourlyReport(0)
    off.bought("AAA", t0)
    assert not off.pos and not off.due(t0 + pd.Timedelta(hours=2))
    assert Trade  # imported for the real type the monitor passes


def test_entry_point_and_sell_line_match_simulator():
    from stock_analyzer.monitor import entry_point, sell_line
    bars = day(OR_BARS + [101.5, 102, 103, 104])
    t_entry = bars["open"].iloc[16] * (1 + RECOMMENDED.slippage)
    assert entry_point(bars.iloc[:16], RECOMMENDED) == bars["close"].iloc[15] * (1 + RECOMMENDED.slippage)
    assert abs(entry_point(bars, RECOMMENDED) - t_entry) < 1e-9
    peak = 104.0
    gb = t_entry + (peak - t_entry) * (1 - RECOMMENDED.giveback)
    assert abs(sell_line(bars, RECOMMENDED) - gb) < 1e-9
    assert entry_point(bars.iloc[:10], RECOMMENDED) is None


def _fake_live_day(monkeypatch, closes, **kw):
    """Run the REAL live loop on a made-up day with a fake clock. Returns (Telegram messages, end time)."""
    from stock_analyzer import monitor, notify
    closes = list(closes) + [closes[-1]] * (130 - len(closes))
    stock, index = day(closes), qqq(True, n=130)
    clock = [pd.Timestamp("2026-11-24 09:29:00", tz=NY_TZ)]
    sent: list[str] = []

    def sleep(s):
        clock[0] += pd.Timedelta(seconds=s)
        assert clock[0] < pd.Timestamp("2026-11-24 17:00", tz=NY_TZ), "loop did not stop"

    def fetch(tk, now=None):
        b = index if tk == monitor.INDEX else stock
        return b[b.index + pd.Timedelta(minutes=3) <= clock[0]]

    monkeypatch.setattr(monitor, "_now", lambda: clock[0])
    monkeypatch.setattr(monitor, "time", SimpleNamespace(sleep=sleep, time=lambda: clock[0].timestamp()))
    monkeypatch.setattr(monitor, "fetch_today", fetch)
    monkeypatch.setattr(monitor, "prev_closes", lambda tickers: {})
    monkeypatch.setattr(monitor, "log_trade", lambda *a, **k: None)
    monkeypatch.setattr(notify, "send", lambda text, html=False: sent.append(text) or True)
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monitor.run_live(["AAA"], RECOMMENDED, max_positions=5, **kw)
    return sent, clock[0]


# breaks out at 10:15, climbs to 105 (+3.3%), gives back 40% -> GIVEBACK sale near 12:10
RUN_UP = OR_BARS + [101.5] + list(np.linspace(101.6, 105, 30)) + list(np.linspace(105, 102.5, 15))


KIND = {"🟢": "BUY", "🔴": "SELL", "📈": "UP", "🕐": "HOURLY", "📊": "SUMMARY", "👀": "WATCH",
        "⏭": "SKIP", "⚪": "SKIP", "⏸": "SKIP", "📋": "LIST", "⚠": "WARN"}


def _kinds(sent):
    return [next(v for k, v in KIND.items() if m.startswith(k)) for m in sent]


def test_live_loop_sends_hourly_updates(monkeypatch):
    from stock_analyzer.messages import plain
    sent, end = _fake_live_day(monkeypatch, RUN_UP + [103.0], update_every=60, up_step=0)
    kinds = _kinds(sent)
    hourly = [plain(m) for m, k in zip(sent, kinds) if k == "HOURLY"]
    assert kinds[0] == "WATCH" and kinds.index("BUY") < kinds.index("HOURLY") < kinds.index("SELL")
    assert [m.splitlines()[0].split("· ")[1] for m in hourly] == ["12:00 am", "1:00 am", "2:00 am",
                                                                  "3:00 am", "4:00 am"]  # 11:00-15:00 NY
    assert "since buy" in hourly[0] and "last hour" not in hourly[0]
    assert "last hour" in hourly[1] and "since buy" in hourly[1]
    assert "sold (+" in hourly[2] and "since the sale" in hourly[2] and "last hour" not in hourly[2]
    assert "last hour +0.00%" in hourly[3]                    # flat after the sale
    assert kinds[-1] == "SUMMARY" and "AAA  +" in plain(sent[-1])
    assert end >= pd.Timestamp("2026-11-24 15:57", tz=NY_TZ)  # ran to the close for the summary
    assert "after the sale -0.55% by the close" in plain(sent[-1])  # sold ~103.57, 103.00 near the close
    assert "UP" not in kinds


def test_up_alerts_each_new_one_percent_level():
    from stock_analyzer.monitor import UpAlerts
    from stock_analyzer.messages import plain
    u = UpAlerts(0.01, after_sale=True)
    u.bought("AAA")
    assert u.check("AAA", 99.9, entry=100.0) is None           # below the buy price
    assert u.check("AAA", 100.9) is None
    first = plain(u.check("AAA", 101.0))
    assert first.startswith("📈 AAA  +1.00% since buy") and "Now 101.00 · bought ~100.00" in first
    assert u.check("AAA", 101.5) is None                        # still the +1% level
    assert u.check("AAA", 100.5) is None and u.check("AAA", 101.2) is None   # +1% again: no repeat
    assert "+3.20% since buy" in plain(u.check("AAA", 103.2, line=102.0))   # jumped two levels: one alert
    assert "Sells below 102.00" in u.check("AAA", 104.0, line=102.0)
    u.sold("AAA", SimpleNamespace(reason="GIVEBACK", ret=0.02), 102.0)
    assert u.watching() and u.check("AAA", 102.9) is None
    msg = plain(u.check("AAA", 103.02))
    assert "AAA  +1.00% after the sale" in msg and "sold ~102.00 (+2.00%)" in msg and "not a new buy" in msg
    quiet = UpAlerts(0.01)  # default: no after-sale alerts
    quiet.bought("AAA")
    quiet.sold("AAA", SimpleNamespace(reason="GIVEBACK", ret=0.02), 102.0)
    assert not quiet.watching() and quiet.check("AAA", 110.0) is None
    off = UpAlerts(0)
    off.bought("AAA")
    assert off.check("AAA", 200.0, entry=100.0) is None and not off.watching()


def _up_blocks(sent):
    from stock_analyzer.messages import plain
    return [b for m in sent if m.startswith("📈") for b in plain(m).split("\n\n")]


def test_live_loop_sends_up_alerts_any_time(monkeypatch):
    from stock_analyzer.messages import plain
    after = list(np.linspace(102.5, 106, 30))                  # rises again after the sale
    sent, end = _fake_live_day(monkeypatch, RUN_UP + after)    # defaults: up alerts on, hourly off
    kinds = _kinds(sent)
    blocks = _up_blocks(sent)
    assert "HOURLY" not in kinds
    assert [int(float(b.split()[2].strip("+%"))) for b in blocks] == [1, 2, 3]  # each new level once
    assert all("since buy" in b for b in blocks)                 # default: nothing after the sale
    assert kinds.index("BUY") < kinds.index("UP") < kinds.index("SELL")
    assert kinds[-1] == "SUMMARY" and "after the sale +2.34% by the close" in plain(sent[-1])
    assert end >= pd.Timestamp("2026-11-24 15:57", tz=NY_TZ)   # ran to the close for the summary


def test_live_loop_after_sale_alerts_when_asked(monkeypatch):
    sent, _ = _fake_live_day(monkeypatch, RUN_UP + list(np.linspace(102.5, 106, 30)), after_sale=True)
    blocks = _up_blocks(sent)
    assert sum("since buy" in b for b in blocks) == 3 and sum("after the sale" in b for b in blocks) == 2


# ---------- Telegram layouts ----------
def _valid_telegram_html(text):
    """Only tags Telegram accepts, properly nested, and no stray < or &."""
    from html.parser import HTMLParser
    stack, ok = [], {"b", "i", "u", "s", "code", "pre"}

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag in ok, tag
            stack.append(tag)

        def handle_endtag(self, tag):
            assert stack and stack.pop() == tag, tag

    P(convert_charrefs=True).feed(text)
    assert not stack
    import re
    assert not re.search(r"&(?!(amp|lt|gt|quot);)", text)


def test_every_message_layout_is_valid_telegram_html():
    from stock_analyzer import messages as m
    from stock_analyzer.strategy import Trade
    p = RECOMMENDED
    t = lambda reason, ret: Trade(pd.Timestamp("2026-12-03"), 20.56, 20.56 * (1 + ret),
                                  pd.Timestamp("2026-12-03 10:39", tz=NY_TZ), reason, ret, 5, 0.0068)
    table = pd.DataFrame({"A&B": {"hit_rate": 0.5, "avg_range_%": 4.0, "premkt_%": None}}).T
    texts = [m.ready(), m.watchlist(table, ["A&B"], 0.03, p, 5), m.watchlist(table, [], 0.03),
             m.watching(["NVDA", "<X>"]), m.buy("RIOT", 20.56, p, 20.42), m.buy("RIOT", 20.56, p, None, 20.9),
             m.price_up("RIOT", 0.0205, 17.82, 17.46, 17.67), m.price_up("RGTI", 0.0101, 12.56, 12.43, None,
                                                                          t("GIVEBACK", -0.0002)),
             m.sell_unknown("X", "a < b & c"), m.day_summary({}), m.data_warning("X", "HTTPError"),
             m.crashed("ValueError"), m.skip("market", [("A", "")] * 15, p),
             m.skip("nobreak", [("NET", ""), ("WDC", "")], p), m.skip("gap", [("IONQ", "+7.6%")], p),
             m.skip("max", [("CIFR", "")], p, "5"), m.skip("other", [("X", "")], p, "no data <odd>")]
    for reason in ["GIVEBACK", "STOP_LOSS", "END_OF_DAY", "TAKE_PROFIT", "TRAILING_DROP", "CHOPPY"]:
        texts += [m.sell("RIOT", t(reason, 0.0072), p), m.sell("RIOT", t(reason, -0.03), p)]
    texts.append(m.day_summary({"SMR": t("GIVEBACK", 0.0077), "RIOT": t("STOP_LOSS", -0.03)}, {"RIOT": 0.012}))
    from stock_analyzer.review import review
    texts.append(review(pd.DataFrame([{"date": "2026-12-03", "ret_pct": 0.77, "reason": "GIVEBACK",
                                       "settings": "entry=breakout"}])))
    for x in texts:
        _valid_telegram_html(x)
        assert "<" not in m.plain(x).replace("<X>", "").replace("<odd>", "").replace("a < b", "")
    assert m.my_time("09:30", pd.Timestamp("2026-12-07").date()) == "10:30 pm"   # US winter
    assert m.my_time("09:30", pd.Timestamp("2026-07-07").date()) == "9:30 pm"    # US summer
    assert m.my_span("09:30", "10:15", pd.Timestamp("2026-12-07").date()) == "10:30–11:15 pm"
    assert m.my_span("10:30", "11:00", pd.Timestamp("2026-12-07").date()) == "11:30 pm–12:00 am"
    assert "Gave back 40% of its best gain" in m.sell("RIOT", t("GIVEBACK", 0.0072), p)
    assert "Fell 3% below the buy" in m.sell("RIOT", t("STOP_LOSS", -0.03), p)


def test_notify_falls_back_to_plain_text_if_telegram_rejects_html(monkeypatch):
    import urllib.error
    from stock_analyzer import notify
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "SECRET123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    bodies = []

    class R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def urlopen(req, timeout):
        bodies.append(req.data.decode())
        if "parse_mode=HTML" in bodies[-1]:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, None)
        return R()

    monkeypatch.setattr(notify.urllib.request, "urlopen", urlopen)
    assert notify.send("<b>BUY</b> A &amp; B", html=True) is True
    assert len(bodies) == 2 and "parse_mode" not in bodies[1] and "%3Cb%3E" not in bodies[1]


# ---------- the Mac sleeps (lid closed on battery) ----------
def _fake_live(monkeypatch, stocks: dict, jumps=(), max_positions=5, **kw):
    """Live loop with several made-up stocks; jumps = [(when, to)]: the clock jumps (the Mac slept).
    Returns (Telegram messages, trades written to the journal, end time)."""
    from stock_analyzer import monitor, notify
    data = {tk: day(list(c) + [c[-1]] * (130 - len(c))) for tk, c in stocks.items()}
    data[monitor.INDEX] = qqq(True, n=130)
    clock = [pd.Timestamp("2026-11-24 09:29:00", tz=NY_TZ)]
    todo = [(pd.Timestamp(f"2026-11-24 {a}", tz=NY_TZ), pd.Timestamp(b, tz=NY_TZ)) for a, b in jumps]
    sent, logged = [], []

    def sleep(s):
        clock[0] += pd.Timedelta(seconds=s)
        for i, (at, to) in enumerate(todo):
            if at is not None and clock[0] >= at:
                clock[0], todo[i] = to, (None, to)
        assert clock[0] < pd.Timestamp("2026-11-26", tz=NY_TZ), "loop did not stop"

    def fetch(tk, now=None, day=None):
        b = data[tk]
        return b[b.index + pd.Timedelta(minutes=3) <= clock[0]]

    monkeypatch.setattr(monitor, "_now", lambda: clock[0])
    monkeypatch.setattr(monitor, "time", SimpleNamespace(sleep=sleep, time=lambda: clock[0].timestamp()))
    monkeypatch.setattr(monitor, "fetch_today", fetch)
    monkeypatch.setattr(monitor, "prev_closes", lambda tickers: {})
    monkeypatch.setattr(monitor, "log_trade", lambda tk, t, p, **k: logged.append((tk, t)))
    monkeypatch.setattr(notify, "send", lambda text, html=False: sent.append(text) or True)
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monitor.run_live(list(stocks), RECOMMENDED, max_positions=max_positions, announce=False, **kw)
    return sent, logged, clock[0]


# breaks out at 10:45 instead of 10:15, climbs to 103, then gives back
LATE_BREAK = OR_BARS + [100.5] * 10 + [101.5] + list(np.linspace(101.6, 103, 20)) + [102.0]


def test_mac_asleep_through_the_close_settles_every_trade(monkeypatch):
    from stock_analyzer.messages import plain
    # AAA bought 10:18 (alert sent); the Mac sleeps 10:40 -> 16:09, BBB breaks out while asleep
    sent, logged, _ = _fake_live(monkeypatch, {"AAA": RUN_UP + [103.0], "BBB": LATE_BREAK},
                                 jumps=[("10:40", "2026-11-24 16:09")])
    text = [plain(m) for m in sent]
    asleep = [m for m in text if m.startswith("⚠️ Mac was asleep")]
    assert len(asleep) == 1 and "missed the close" in asleep[0] and "· 11:39 pm–5:09 am" in asleep[0]
    assert sorted(tk for tk, _ in logged) == ["AAA", "BBB"]       # nothing lost from the journal
    sells = {m.split()[2]: m for m in text if m.startswith("🔴 SELL")}
    assert "Late alert: the rules sold at" in sells["AAA"] and "while the Mac was asleep" in sells["AAA"]
    assert "No BUY alert was sent: bought ~101.60 at 11:48 pm" in sells["BBB"]   # 10:48 NY, +0.1% cost
    assert text[-1].startswith("📊 Day summary") and "AAA" in text[-1] and "BBB" in text[-1]


def test_trades_match_the_backtest_after_a_sleep(monkeypatch):
    from stock_analyzer.strategy import simulate_session
    stocks = {"AAA": RUN_UP + [103.0], "BBB": LATE_BREAK}
    _, logged, _ = _fake_live(monkeypatch, stocks, jumps=[("10:40", "2026-11-24 16:09")])
    assert len(logged) == 2
    for tk, t in logged:
        c = stocks[tk]
        bt = simulate_session(day(list(c) + [c[-1]] * (130 - len(c))), RECOMMENDED, index_bars=qqq(True, n=130))
        assert (t.reason, round(t.ret, 10), t.exit_time) == (bt.reason, round(bt.ret, 10), bt.exit_time)


def test_mac_asleep_past_midnight_new_york_still_settles_that_day(monkeypatch):
    from stock_analyzer.messages import plain
    sent, logged, end = _fake_live(monkeypatch, {"AAA": RUN_UP + [103.0]},
                                   jumps=[("10:40", "2026-11-25 02:00")])   # 3 pm Malaysia next day
    assert [tk for tk, _ in logged] == ["AAA"]
    assert any(plain(m).startswith("⚠️ Mac was asleep") for m in sent)
    assert end < pd.Timestamp("2026-11-25 02:05", tz=NY_TZ)   # settled once, then stopped


def test_short_sleep_during_the_session_catches_up_and_continues(monkeypatch):
    from stock_analyzer.messages import plain
    sent, logged, end = _fake_live(monkeypatch, {"AAA": RUN_UP + [103.0]},
                                   jumps=[("10:40", "2026-11-24 13:00")])
    text = [plain(m) for m in sent]
    asleep = [m for m in text if m.startswith("⚠️")]
    assert len(asleep) == 1 and "Catching up now" in asleep[0]
    assert [tk for tk, _ in logged] == ["AAA"] and "Late alert" in [m for m in text if "SELL" in m][0]
    assert end >= pd.Timestamp("2026-11-24 15:57", tz=NY_TZ)   # kept running to the close


def test_missed_buys_are_taken_in_breakout_order_like_the_backtest(monkeypatch):
    # DDD is first in the list but breaks out later (10:45) than CCC (10:15); room for only 1 buy
    _, logged, _ = _fake_live(monkeypatch, {"DDD": LATE_BREAK, "CCC": RUN_UP + [103.0]},
                              jumps=[("10:00", "2026-11-24 13:00")], max_positions=1)
    assert [tk for tk, _ in logged] == ["CCC"]


def test_no_sleep_message_on_a_normal_night(monkeypatch):
    sent, _, _ = _fake_live(monkeypatch, {"AAA": RUN_UP + [103.0]})
    assert not any(m.startswith("⚠️") for m in sent)
