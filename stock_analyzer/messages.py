"""Every Telegram message in one place, in one tidy style (Telegram HTML).

Style rules:
- line 1 = an emoji that says what kind of message it is + the key fact in bold
  🟢 BUY · 📈 price up · 🔴 SELL · ⏭️ skipped · ⚪ no trades · 📋 watchlist · 📊 day summary
  ⏸️ max buys reached · 🕐 hourly · 📅 weekly review · 🖥️ monitor on · ⚠️ problem · 🚨 stopped
- details below as a short tree (├ └), one fact per line
- times in Malaysia time (Telegram already timestamps each message)
- plain() turns any message back into plain text for the terminal log
"""
from __future__ import annotations

import html
import re

import pandas as pd

NY = "America/New_York"
MYT = "Asia/Kuala_Lumpur"

REASONS = {  # why a paper trade was sold: short label, full sentence
    "GIVEBACK": ("give-back", "Gave back {gb:.0f}% of its best gain"),
    "STOP_LOSS": ("stop-loss", "Fell {sl:.0f}% below the buy (stop-loss)"),
    "END_OF_DAY": ("held to close", "Market closing: sold at the end of the day"),
    "TAKE_PROFIT": ("target hit", "Reached the +{tp:.0f}% target"),
    "TRAILING_DROP": ("trailing stop", "Dropped {tr:.1f}% from its best"),
    "CHOPPY": ("choppy", "Going sideways (choppy), sold"),
}


def esc(x) -> str:
    return html.escape(str(x), quote=False)


def plain(text: str) -> str:
    """Telegram HTML -> plain text (terminal log, or fallback if Telegram rejects the HTML)."""
    return html.unescape(re.sub(r"</?(b|i|u|s|code|pre)>", "", text))


def pct(x: float) -> str:
    """0.0123 -> '+1.23%'"""
    return f"{x * 100:+.2f}%"


def tree(lines: list[str]) -> str:
    lines = [ln for ln in lines if ln]
    return "\n".join(("└ " if i == len(lines) - 1 else "├ ") + ln for i, ln in enumerate(lines))


def my_time(hhmm: str, day=None) -> str:
    """New York hh:mm (on `day`, default today) -> Malaysia time, e.g. '09:30' -> '10:30 pm'."""
    day = day or pd.Timestamp.now(tz=NY).date()
    return pd.Timestamp(f"{day} {hhmm}", tz=NY).tz_convert(MYT).strftime("%-I:%M %p").lower()


def my_clock(ts: pd.Timestamp) -> str:
    """A timestamp -> Malaysia time, e.g. '12:15 am'."""
    return ts.tz_convert(MYT).strftime("%-I:%M %p").lower()


def _span(x: str, y: str) -> str:
    return f"{x[:-3]}–{y}" if x[-2:] == y[-2:] else f"{x}–{y}"


def my_span(a: str, b: str, day=None) -> str:
    """'09:30', '10:15' -> '10:30–11:15 pm' (am/pm written once when both match)."""
    return _span(my_time(a, day), my_time(b, day))


def _reason(t, p, long: bool = True) -> str:
    short, sentence = REASONS.get(t.reason, (t.reason.lower(), t.reason))
    if not long:
        return short
    return sentence.format(gb=p.giveback * 100, sl=p.stop_loss * 100, tp=p.take_profit * 100,
                           tr=p.trail_drop * 100)


# ---------- before the open ----------

def ready() -> str:
    return (f"🖥️ <b>Monitor is on</b>\n"
            f"Stock list ~{my_time('09:20')} · market opens {my_time('09:30')}")


def watchlist(table: pd.DataFrame, picks: list[str], target: float, p=None, max_pos: int | None = None) -> str:
    if not picks:
        return "📋 <b>No stocks tonight</b>\nNone passed the filters (busy enough, often rising)."
    rows = [f"{'':<5} {'hit':>4} {'range':>6} {'pre':>7}"]
    for tk in picks:
        r = table.loc[tk]
        pm = r.get("premkt_%")
        pm_txt = "n/a" if pm is None or pd.isna(pm) else f"{pm:+.2f}%"
        rows.append(f"{tk:<5} {r['hit_rate'] * 100:>3.0f}% {r['avg_range_%']:>5.1f}% {pm_txt:>7}")
    out = [f"📋 <b>Tonight's watchlist</b> · {len(picks)} stocks",
           f"<i>hit = days it rose {target * 100:.0f}%+ after the open (last 3 months)</i>",
           "<pre>" + esc("\n".join(rows)) + "</pre>"]
    if p is not None and p.entry == "breakout":
        rules = []
        if p.market_filter:
            rules.append("QQQ (the market) is up after the first 10 minutes")
        rules.append(f"the stock closes above its {my_span('09:30', p.or_end)} high "
                     f"before {my_time(p.last_entry)}")
        out += ["<b>Buys only if</b>", tree(rules)]
        out.append(f"<i>Max {max_pos} buys · history, not a forecast</i>" if max_pos
                   else "<i>History, not a forecast</i>")
    else:
        out.append("<i>History, not a forecast or advice</i>")
    return "\n".join(out)


def watching(tickers: list[str]) -> str:
    return f"👀 <b>Watching</b> {esc(', '.join(tickers))}"


# ---------- during the session ----------

def buy(tk: str, entry: float, p, or_high: float | None = None, late_now: float | None = None) -> str:
    lines = [f"Stop {entry * (1 - p.stop_loss):.2f} (-{p.stop_loss * 100:.0f}%)" if p.stop_loss > 0 else ""]
    if p.take_profit > 0:
        lines.append(f"Target {entry * (1 + p.take_profit):.2f} (+{p.take_profit * 100:.0f}%)")
    if p.giveback > 0:
        lines.append(f"Sells if it gives back {p.giveback * 100:.0f}% of its best gain")
    if p.trail_drop > 0:
        lines.append(f"Sells if it drops {p.trail_drop * 100:.1f}% from its best")
    if or_high is not None:
        lines.append(f"Broke its {my_span('09:30', p.or_end)} high {or_high:.2f}")
    if late_now is not None:
        lines.append(f"<i>Late alert (missed a check): now {late_now:.2f}, {pct(late_now / entry - 1)}</i>")
    return f"🟢 <b>BUY  {esc(tk)}</b>  ~{entry:.2f}\n" + tree(lines)


def price_up(tk: str, gain: float, now: float, base: float, line: float | None = None,
             sold=None) -> str:
    if sold is None:
        return (f"📈 <b>{esc(tk)}  {pct(gain)}</b> since buy\n"
                + tree([f"Now {now:.2f} · bought ~{base:.2f}",
                        f"Sells below {line:.2f}" if line is not None else ""]))
    return (f"📈 <b>{esc(tk)}  {pct(gain)}</b> after the sale\n"
            + tree([f"Now {now:.2f} · sold ~{base:.2f} ({pct(sold.ret)})",
                    "<i>Already sold · not a new buy</i>"]))


def sell(tk: str, t, p, notes: list[str] | None = None) -> str:
    mark = "✅" if t.ret > 0 else "❌"
    return (f"🔴 <b>SELL  {esc(tk)}</b>  <b>{pct(t.ret)}</b> {mark}\n"
            + tree([f"Bought ~{t.entry:.2f} → sold ~{t.exit:.2f}",
                    f"Best was {pct(t.max_run_up)}",
                    _reason(t, p)] + [f"<i>{esc(n)}</i>" for n in notes or []]))


def sell_unknown(tk: str, detail: str) -> str:
    return f"🔴 <b>SELL  {esc(tk)}</b>\n{esc(detail)}"


def skip(kind: str, items: list[tuple[str, str]], p, detail: str = "") -> str:
    """kind: market | nobreak | gap | max | other. items: (ticker, note)."""
    names = " · ".join(esc(f"{tk} {note}".strip()) for tk, note in items)
    if kind == "market":
        return ("⚪ <b>No trades tonight</b>\n"
                f"QQQ (the market) is below its open after the first 10 minutes, so all "
                f"{len(items)} stocks are skipped.")
    if kind == "nobreak":
        return f"⏭️ <b>No breakout by {my_time(p.last_entry)}</b> · skipped\n{names}"
    if kind == "gap":
        return (f"⏭️ <b>Gapped up {p.max_gap * 100:.0f}%+ at the open</b> · skipped\n{names}\n"
                "<i>Big gap-ups tend to fade</i>")
    if kind == "max":
        return f"⏸️ <b>{esc(detail)} buys reached</b> · no more buys tonight\nAlso broke out: {names}"
    return f"⏭️ <b>Skipped</b> · {esc(detail)}\n{names}"


def hourly(now: pd.Timestamp, rows: list[dict]) -> str:
    """rows: ticker, price, ref (price at the last update or None), entry, line, sold, sell_px."""
    out = [f"🕐 <b>Hourly update</b> · {now.tz_convert(MYT).strftime('%-I:%M %p').lower()}"]
    for r in rows:
        tk, px, t = esc(r["ticker"]), r["price"], r["sold"]
        if t is not None:
            head = f"<b>{tk}</b>  sold ({pct(t.ret)})"
            if px is None:
                out.append(f"\n{head}\n└ no price right now")
                continue
            parts = [f"last hour {pct(px / r['ref'] - 1)}"] if r["ref"] is not None else []
            parts.append(f"since the sale {pct(px / r['sell_px'] - 1)}")
            out.append(f"\n{head} · now {px:.2f}\n" + tree([" · ".join(parts)]))
        elif px is None or r["entry"] is None:
            out.append(f"\n<b>{tk}</b>\n└ no price right now")
        else:
            parts = [f"last hour {pct(px / r['ref'] - 1)}"] if r["ref"] is not None else []
            parts.append(f"since buy {pct(px / r['entry'] - 1)}")
            out.append(f"\n<b>{tk}</b>  now {px:.2f}\n"
                       + tree([" · ".join(parts), f"Sells below {r['line']:.2f}" if r["line"] is not None else ""]))
    return "\n".join(out)


# ---------- after the session ----------

def day_summary(results: dict, after: dict | None = None, p=None) -> str:
    if not results:
        return "📊 <b>Day summary</b>\nNo trades closed today."
    after = after or {}
    lines = ["📊 <b>Day summary</b> · paper trades", ""]
    for tk, t in results.items():
        mark = "✅" if t.ret > 0 else "❌"
        lines.append(f"{mark} <b>{esc(tk)}</b>  {pct(t.ret)} · {_reason(t, p, long=False)} · best {pct(t.max_run_up)}")
        if tk in after:
            lines.append(f"      ↳ after the sale {pct(after[tk])} by the close")
    rets = [t.ret for t in results.values()]
    wins = sum(r > 0 for r in rets)
    lines += ["", f"<b>Average {pct(sum(rets) / len(rets))}</b> · {wins} of {len(rets)} won"]
    return "\n".join(lines)


def slept(start: pd.Timestamp, end: pd.Timestamp, missed_close: bool = False) -> str:
    return (f"⚠️ <b>Mac was asleep or offline</b> · {_span(my_clock(start), my_clock(end))}\n"
            + tree(["No checks and no alerts in that time",
                    "It missed the close: today's trades are settled from the day's prices" if missed_close
                    else "Catching up now from the day's prices"])
            + "\n<i>Keep the lid open and the charger in during the session</i>")


def data_warning(tk: str, err: str) -> str:
    return (f"⚠️ <b>Data problem · {esc(tk)}</b>\n"
            f"Price download failed 5 times in a row ({esc(err)}). Still retrying every 3 minutes.")


def crashed(err: str) -> str:
    return (f"🚨 <b>Monitor stopped</b> · error {esc(err)}\n"
            + tree(["No alerts until it starts again (automatically next weeknight, 9:00 pm)",
                    "Restart now: <code>bash deploy/mac_run.sh</code>"]))
