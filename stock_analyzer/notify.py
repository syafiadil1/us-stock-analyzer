"""Optional Telegram alerts. Does nothing unless both env vars are set:

    TELEGRAM_BOT_TOKEN  (from @BotFather)
    TELEGRAM_CHAT_ID    (your chat id, e.g. from @userinfobot)

Never put the token in code or commit it.
"""
from __future__ import annotations

import os
import urllib.parse
import urllib.request


def enabled() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _post(text: str, parse_mode: str | None) -> tuple[bool, int | None]:
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    fields = {"chat_id": chat, "text": text}
    if parse_mode:
        fields["parse_mode"] = parse_mode
    data = urllib.parse.urlencode(fields).encode()
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200, r.status
    except Exception as e:  # the error text can contain the token URL, so print only the type
        print(f"[notify] Telegram send failed: {type(e).__name__}")
        return False, getattr(e, "code", None)


def send(text: str, html: bool = False) -> bool:
    """Send a Telegram message (html=True: bold/italic/monospace). Returns True on success; never raises."""
    if not enabled():
        return False
    ok, code = _post(text, "HTML" if html else None)
    if not ok and html and code == 400:  # Telegram rejected the formatting: send it as plain text
        from .messages import plain
        ok, _ = _post(plain(text), None)
    return ok
