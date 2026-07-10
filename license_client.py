"""
license_client.py — gates this rented Telegram bot against the Landlord Console.

Phones home to LICENSE_API_URL (the console's /api/license.php) with LICENSE_KEY,
caches the verdict to data/license_cache.json, and exposes is_locked()/status().
When the subscription is locked (overdue past grace / suspended / cancelled /
invalid key) the bot stops serving (shows a "renew" notice) and the Flask web
admin locks — but nothing bricks: fail-OPEN on any network/console error, and
with no cache at all we stay UNLOCKED so a console outage never kills a paying bot.

Env vars (Railway):
  LICENSE_KEY          RP-XXXX-XXXX-XXXX-XXXX
  LICENSE_API_URL      https://rentalsmmpanel.com/api/license.php
  LICENSE_VENDOR_MODE  1 -> skip the check entirely (the operator's own deploys)
Unset LICENSE_API_URL -> STANDALONE mode (unlocked).
"""
import os, json, time, threading, urllib.request, urllib.parse

_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "license_cache.json")
_TIMEOUT = 12
_BEAT_OK = 12 * 3600         # healthy -> occasional re-check
_BEAT_LOCKED = 20 * 60       # locked/grace -> re-check often so a renewal auto-unlocks


def _vendor():   return os.environ.get("LICENSE_VENDOR_MODE", "").strip() == "1"
def _key():      return os.environ.get("LICENSE_KEY", "").strip().upper()
def _server():   return (os.environ.get("LICENSE_API_URL") or os.environ.get("LICENSE_SERVER") or "").strip().rstrip("/")
def configured(): return (not _vendor()) and bool(_server()) and bool(_key())


def _read():
    try:
        with open(_CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write(o):
    try:
        os.makedirs(os.path.dirname(_CACHE), exist_ok=True)
        with open(_CACHE, "w", encoding="utf-8") as f:
            json.dump(o, f)
    except Exception:
        pass


def verify(host=""):
    """Phone home once. Returns the console JSON, or None on any failure (cache kept)."""
    if not configured():
        return None
    base = _server()
    q = urllib.parse.urlencode({"key": _key(), "domain": host or ""})
    url = base + ("&" if "?" in base else "?") + q
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        if not isinstance(j, dict) or "locked" not in j:
            return None
        _write({
            "locked": bool(j.get("locked")),
            "status": j.get("status") or ("locked" if j.get("locked") else "active"),
            "message": j.get("message") or "",
            "renew_url": j.get("renew_url") or "",
            "support": j.get("support") or "",
            "business": j.get("business") or "",
            "product": j.get("product") or "",
            "plan": j.get("plan") or "",
            "next_due": j.get("next_due"),
            "days_to_due": j.get("days_to_due"),
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        return j
    except Exception:
        return None  # fail-open: keep the last cached verdict


def status():
    if _vendor():
        return {"locked": False, "state": "vendor"}
    if not _server() or not _key():
        return {"locked": False, "state": "standalone"}
    c = _read()
    if not c:
        return {"locked": False, "state": "pending"}   # never checked -> unlocked
    c["locked"] = bool(c.get("locked"))
    return c


def is_locked():
    return bool(status().get("locked"))


def console_origin():
    """scheme://host of the console (derived from the licence API URL), or ''."""
    s = _server()
    if not s:
        return ""
    try:
        p = urllib.parse.urlparse(s)
        if p.scheme and p.netloc:
            return p.scheme + "://" + p.netloc
    except Exception:
        pass
    return ""


def portal_link():
    """Ask the console to mint a single-use magic login link for this key, so the
    operator can jump straight into their billing portal. Returns the absolute
    portal URL, or '' on any failure (the key never leaves the server)."""
    key = _key()
    origin = console_origin()
    if not key or not origin:
        return ""
    url = origin + "/api/portal-login.php?key=" + urllib.parse.quote(key)
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        if isinstance(j, dict) and j.get("ok") and j.get("url"):
            return j["url"]
    except Exception:
        pass
    return ""


def lock_text():
    """Telegram message shown to anyone who interacts while the bot is locked."""
    c = _read() or {}
    msg = c.get("message") or "This bot's subscription has expired."
    t = "⛔ <b>Subscription expired</b>\n\n" + msg
    if c.get("renew_url"):
        t += "\n\n\U0001f517 Renew: " + c["renew_url"]
    if c.get("support"):
        t += "\n\U0001f4ac Support: " + c["support"]
    return t


def lock_html():
    """Lock page for the Flask web admin."""
    c = _read() or {}
    renew = (c.get("renew_url") or "").replace('"', "&quot;")
    msg = (c.get("message") or "This deployment's subscription has lapsed.").replace("<", "").replace(">", "")
    support = (c.get("support") or "").replace("<", "").replace(">", "")
    return (
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Subscription paused</title>'
        '<style>body{margin:0;font-family:Inter,system-ui,Segoe UI,Roboto,sans-serif;background:#0a0f1c;color:#e8eefc;'
        'display:grid;place-items:center;min-height:100vh;padding:24px}.b{max-width:440px;text-align:center;'
        'background:#111a2e;border:1px solid rgba(255,255,255,.08);border-radius:18px;padding:34px 28px}'
        '.b h1{font-size:20px;margin:12px 0 8px}.b p{color:#9fb0cc;font-size:14px;line-height:1.6;margin:0}'
        'a.btn{display:inline-block;margin-top:18px;background:linear-gradient(135deg,#ffbf3f,#ff8a1f);color:#241500;'
        'font-weight:800;padding:12px 24px;border-radius:11px;text-decoration:none}.s{margin-top:14px;font-size:12.5px;color:#6b7a96}</style>'
        '<div class="b"><div style="font-size:46px">\U0001f512</div><h1>Admin temporarily locked</h1><p>' + msg + '</p>'
        + ('<a class="btn" href="' + renew + '" target="_blank" rel="noopener">Renew now →</a>' if renew else '')
        + ('<div class="s">Need help? ' + support + '</div>' if support else
           '<div class="s">Renew to restore your admin.</div>')
        + '</div>'
    )


async def tg_guard(update, context):
    """PTB v20+ handler. Add at group=-2 so it runs before everything. Soft lock —
    matches the console's web model: when the rent lapses, the OPERATOR/admin loses
    bot access and sees a renew prompt, but CUSTOMERS keep shopping so the rented
    bot keeps earning (which is exactly what pushes the operator to renew)."""
    if not is_locked():
        return
    try:
        from config import ADMIN_IDS
        uid = update.effective_user.id if (update and update.effective_user) else 0
        if uid not in ADMIN_IDS:
            return  # customer — let them through
    except Exception:
        return  # can't tell → fail-open (don't block)
    from telegram.ext import ApplicationHandlerStop
    try:
        if update.effective_chat:
            await context.bot.send_message(
                update.effective_chat.id, lock_text(),
                parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        pass
    raise ApplicationHandlerStop


_started = False


def _loop():
    time.sleep(60)  # first check ~60s after boot; never blocks startup
    host = ""
    try:
        host = urllib.parse.urlparse(_server()).netloc
    except Exception:
        pass
    while True:
        verify(host)
        time.sleep(_BEAT_LOCKED if is_locked() else _BEAT_OK)


def start_heartbeat():
    global _started
    if _started or not configured():
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="license").start()
