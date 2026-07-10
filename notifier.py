"""
notifier.py — fire-and-forget admin DMs via the Telegram HTTP API.

Context-agnostic: safe to call from sync DB code, the Flask web app, or the
async bot — each send runs in a daemon thread so it never blocks the caller
(or the bot's event loop) and never raises. Used for owner alerts on new
orders. Set ADMIN_ALERTS=0 in the env to silence.
"""
import os, urllib.request, urllib.parse, threading


def _send(text):
    if os.environ.get("ADMIN_ALERTS", "1") == "0":
        return
    try:
        from config import BOT_TOKEN, ADMIN_IDS
    except Exception:
        return
    if not BOT_TOKEN or not ADMIN_IDS:
        return
    url = "https://api.telegram.org/bot%s/sendMessage" % BOT_TOKEN
    for aid in ADMIN_IDS:
        try:
            data = urllib.parse.urlencode({
                "chat_id": aid,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }).encode()
            urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=10).read()
        except Exception:
            pass


def notify_admins(text):
    """Queue an admin DM without blocking the caller. Never raises."""
    try:
        threading.Thread(target=_send, args=(str(text),), daemon=True).start()
    except Exception:
        pass
