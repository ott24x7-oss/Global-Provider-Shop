"""
imap_verify.py — Auto-verify received payments via Gmail IMAP (app password).

Supports MULTIPLE Gmail inboxes (set in Railway):
  IMAP_EMAIL   + IMAP_APP_PASSWORD     (account 1)
  IMAP_EMAIL_2 + IMAP_APP_PASSWORD_2   (account 2)
  ... up to IMAP_EMAIL_9               (account 9)
  IMAP_HOST    optional, default imap.gmail.com

Providers (patterns from real sample emails):
  upi      — slice bank   noreply@slice.bank.in   "received ₹X via UPI"  (INR)
  binance  — Binance      ...binance.com          "Amount: X USDT" / "X USDT"  (USDT; covers Binance Pay + on-chain USDT BEP20/TRC20 deposits)
  paypal   — PayPal       ...paypal...            "sent you $X USD" / "Payment received $X USD"  (USD)

Matching = correct sender + exact amount + within time window + de-dup (each email once).
Pair with a unique paise/cent offset on the request amount to avoid same-amount collisions.
"""
import os, re, imaplib, email, email.header, logging
from email.utils import parsedate_to_datetime
from helpers import current_usd_to_inr
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

PROVIDERS = {
    "upi": {
        # slice bank + Paytm for Business ("Payment Received" / "Rs. X paid") alerts
        "senders": ["slice.bank.in", "paytm.com"],
        "amount_res": [r"received\s*₹\s*([\d,]+(?:\.\d{1,2})?)\s*via\s*upi",
                       r"received\s*₹\s*([\d,]+(?:\.\d{1,2})?)\s*in\s*your",
                       r"rs\.?\s*([\d,]+(?:\.\d{1,2})?)\s*paid",            # Paytm subject "Rs. 3.00 paid at ..."
                       r"payment\s*received\s*₹\s*([\d,]+(?:\.\d{1,2})?)",   # Paytm body "Payment Received ₹ 3"
                       r"₹\s*([\d,]+(?:\.\d{1,2})?)\s*rupees"],              # Paytm body "₹ 3 Rupees Three only"
        "ref_re": r"rrn[:\s]*([0-9]{6,})",
    },
    "binance": {
        "senders": ["binance.com"],
        "amount_res": [r"amount[:\s]*([\d,]+(?:\.\d+)?)\s*usdt",
                       r"deposited?\s*([\d,]+(?:\.\d+)?)\s*usdt",
                       r"([\d,]+(?:\.\d+)?)\s*usdt"],
        "ref_re": None,
    },
    "paypal": {
        "senders": ["paypal"],
        "amount_res": [r"sent you\s*\$\s*([\d,]+(?:\.\d{2})?)\s*usd",
                       r"payment received\s*\$\s*([\d,]+(?:\.\d{2})?)\s*usd",
                       r"\$\s*([\d,]+(?:\.\d{2})?)\s*usd"],
        "ref_re": r"transaction id\s*([a-z0-9]{8,})",
    },
}


def _accounts():
    """List of (email, app_password) — env inboxes (IMAP_EMAIL[_2.._9]) plus the
    one saved from the web admin (bot_settings: imap_email / imap_app_password)."""
    accts = []
    e, p = os.environ.get("IMAP_EMAIL"), os.environ.get("IMAP_APP_PASSWORD")
    if e and p:
        accts.append((e.strip(), p.replace(" ", "").strip()))
    for i in range(2, 10):
        e, p = os.environ.get("IMAP_EMAIL_%d" % i), os.environ.get("IMAP_APP_PASSWORD_%d" % i)
        if e and p:
            accts.append((e.strip(), p.replace(" ", "").strip()))
    # Web-admin saved fallback inbox (stored in the DB volume, survives redeploys).
    try:
        import database as _db
        de = (_db.get_setting("imap_email", "") or "").strip()
        dp = (_db.get_setting("imap_app_password", "") or "").replace(" ", "").strip()
        if de and dp and not any(a[0].lower() == de.lower() for a in accts):
            accts.append((de, dp))
    except Exception:
        pass
    return accts


def db_email():
    """The Gmail address of the admin-saved IMAP fallback inbox (or '')."""
    try:
        import database as _db
        return (_db.get_setting("imap_email", "") or "").strip()
    except Exception:
        return ""


def account_count():
    return len(_accounts())


def _gmail_api():
    """The Gmail-API verifier module if a mailbox is connected, else None.
    Imported lazily to avoid a circular import (gmail_api_verify imports us)."""
    try:
        import gmail_api_verify as g
        return g if g.connected() else None
    except Exception:
        return None


def configured():
    return len(_accounts()) > 0 or _gmail_api() is not None


def provider_for(method_type):
    """Which verification provider handles a given payment method_type (None = manual)."""
    if method_type in ("upi_id", "upi_qr"):
        return "upi"
    if method_type in ("binance", "usdt_bep20", "usdt_trc20"):
        return "binance"
    if method_type == "paypal":
        return "paypal"
    return None


def expected_amount(method_type, credits_inr):
    """The amount to look for in the email, in that method's currency.
    credits are INR. UPI=INR, Binance/USDT=USD(T), PayPal=USD +10% fee."""
    try:
        rate = current_usd_to_inr()
        c = float(credits_inr)
    except Exception:
        return None
    if method_type in ("upi_id", "upi_qr"):
        return round(c, 2)
    if method_type == "paypal":
        return round(c / rate * 1.10, 2)
    if method_type in ("binance", "usdt_bep20", "usdt_trc20"):
        return round(c / rate, 2)
    return None


def unique_amount(base, provider, used=None):
    """Pick a payable amount near `base` that no other in-flight payment is using,
    so each incoming email matches exactly one customer.

      upi      → whole-rupee offsets: +1..+9, then +10..+50, then -1..-9 as a last
                 resort. Keeps the amount (and the 1:1 credit) a clean integer.
      binance  → +0.01..+0.10 USDT-cent offsets first (per spec), widening toward
                 +0.99 only if those ten slots are all taken at once.

    Matching precision is two decimals (see _num), so offsets stay at cent level.
    Returns a float; callers cast UPI amounts back to int.
    """
    try:
        taken = {round(float(a), 2) for a in (used or ())}
    except Exception:
        taken = set()
    if provider == "upi":
        b = int(round(float(base)))
        for off in list(range(1, 10)) + list(range(10, 51)) + [-o for o in range(1, 10)]:
            amt = b + off
            if amt > 0 and float(amt) not in taken:
                return float(amt)
        return float(b)
    # binance / USDT family — USD with cent offsets
    b = round(float(base), 2)
    for cents in list(range(1, 11)) + list(range(11, 100)):
        amt = round(b + cents / 100.0, 2)
        if amt not in taken:
            return amt
    return b


def _num(s):
    try:
        return round(float(str(s).replace(",", "").strip()), 2)
    except Exception:
        return None


def _html_to_text(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s)


def _body_text(msg):
    parts = []
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if ct in ("text/plain", "text/html"):
                try:
                    payload = part.get_payload(decode=True)
                    if payload:
                        txt = payload.decode(part.get_content_charset() or "utf-8", "replace")
                        parts.append(_html_to_text(txt) if ct == "text/html" else txt)
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload:
                parts.append(_html_to_text(payload.decode(msg.get_content_charset() or "utf-8", "replace")))
        except Exception:
            pass
    return " ".join(parts)


def find_amount(text, provider):
    """First amount the provider's regexes extract from `text` (any value), or None.
    Used by the admin diagnostic to show what the matcher reads, without needing a
    specific expected amount."""
    cfg = PROVIDERS.get(provider)
    if not cfg:
        return None
    low = text.lower()
    for ar in cfg["amount_res"]:
        m = re.search(ar, low, re.I)
        if m:
            return _num(m.group(1))
    return None


def match_text(text, provider, expected_amt):
    """Pure matcher (no IMAP) — returns (matched_amount, body_ref) or (None, ref). Unit-testable."""
    cfg = PROVIDERS.get(provider)
    exp = _num(expected_amt)
    if not cfg or exp is None:
        return None, None
    low = text.lower()
    ref = None
    if cfg.get("ref_re"):
        m = re.search(cfg["ref_re"], low, re.I)
        if m:
            ref = provider + ":" + m.group(1)
    for ar in cfg["amount_res"]:
        m = re.search(ar, low, re.I)
        if m and _num(m.group(1)) == exp:
            return exp, ref
    return None, ref


def _search_account(M, cfg, provider, expected_amt, lookback_min, used_ids):
    M.select("INBOX")
    since = (datetime.now(timezone.utc) - timedelta(minutes=lookback_min + 5)).strftime("%d-%b-%Y")
    typ, data = M.search(None, "SINCE", since)
    ids = data[0].split() if data and data[0] else []
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=lookback_min)
    for eid in reversed(ids[-60:]):
        typ, md = M.fetch(eid, "(RFC822)")
        if not md or not md[0]:
            continue
        msg = email.message_from_bytes(md[0][1])
        frm = str(msg.get("From", "")).lower()
        if not any(s in frm for s in cfg["senders"]):
            continue
        try:
            dt = parsedate_to_datetime(msg.get("Date"))
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt < cutoff:
                    continue
        except Exception:
            pass
        subject = str(email.header.make_header(email.header.decode_header(msg.get("Subject", ""))))
        text = subject + " " + _body_text(msg)
        amount, body_ref = match_text(text, provider, expected_amt)
        if amount is None:
            continue
        ref = body_ref or str(msg.get("Message-ID", "") or eid.decode())
        if ref in used_ids:
            continue
        return {"ref": ref, "amount": amount, "from": frm, "subject": subject}
    return None


def check_payment(expected_amt, provider, lookback_min=20, used_ids=None):
    """Search ALL configured Gmail inboxes for a matching, unused email. Returns dict or None."""
    used_ids = used_ids or set()
    cfg = PROVIDERS.get(provider)
    if not cfg or _num(expected_amt) is None:
        return None
    # Source 1 — Gmail API (one-click OAuth inbox from the web admin), if connected.
    gapi = _gmail_api()
    if gapi:
        try:
            res = gapi.search(expected_amt, provider, lookback_min, used_ids)
            if res:
                return res
        except Exception as e:
            logger.error("Gmail API search error: %s", e)
    # Source 2 — IMAP app-password inboxes.
    host = os.environ.get("IMAP_HOST", "imap.gmail.com")
    for (user, pw) in _accounts():
        try:
            M = imaplib.IMAP4_SSL(host)
            M.login(user, pw)
        except Exception as e:
            logger.error("IMAP login failed for %s: %s", user, e)
            continue
        try:
            res = _search_account(M, cfg, provider, expected_amt, lookback_min, used_ids)
            if res:
                res["account"] = user
                return res
        except Exception as e:
            logger.error("IMAP search error on %s: %s", user, e)
        finally:
            try:
                M.logout()
            except Exception:
                pass
    return None


# ── Diagnostic (admin) ────────────────────────────────────────────────────────
def _diagnose_account(M, cfg, provider, lookback_min, user):
    """List recent sender-matching emails in one IMAP inbox + the amount read."""
    M.select("INBOX")
    since = (datetime.now(timezone.utc) - timedelta(minutes=lookback_min + 5)).strftime("%d-%b-%Y")
    typ, data = M.search(None, "SINCE", since)
    ids = data[0].split() if data and data[0] else []
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=lookback_min)
    rows = []
    for eid in reversed(ids[-40:]):
        typ, md = M.fetch(eid, "(RFC822)")
        if not md or not md[0]:
            continue
        msg = email.message_from_bytes(md[0][1])
        frm = str(msg.get("From", "")).lower()
        if not any(s in frm for s in cfg["senders"]):
            continue
        dt = None
        try:
            dt = parsedate_to_datetime(msg.get("Date"))
            if dt is not None and dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt is not None and dt < cutoff:
                continue
        except Exception:
            dt = None
        subject = str(email.header.make_header(email.header.decode_header(msg.get("Subject", ""))))
        text = subject + " " + _body_text(msg)
        rows.append({"source": user, "from": frm[:70], "subject": subject[:90],
                     "amount": find_amount(text, provider),
                     "when": dt.astimezone().strftime("%H:%M") if dt else ""})
    return rows


def diagnose(provider, lookback_min=60):
    """Scan every configured inbox (Gmail API + IMAP) for recent payment emails of
    `provider` and return what the matcher sees — for the admin diagnostic panel.
    Does NOT filter by amount; shows the amount each email yields."""
    cfg = PROVIDERS.get(provider)
    out = {"provider": provider, "sources": [], "emails": [], "errors": []}
    if not cfg:
        out["errors"].append("Unknown provider: %s" % provider)
        return out
    # Source 1 — Gmail API.
    gapi = _gmail_api()
    if gapi:
        label = "Gmail API (%s)" % (gapi.account_email() or "connected")
        out["sources"].append(label)
        try:
            out["emails"].extend(gapi.diagnose(provider, lookback_min))
        except Exception as e:
            out["errors"].append("%s: %s" % (label, e))
    # Source 2 — IMAP app-password inboxes.
    host = os.environ.get("IMAP_HOST", "imap.gmail.com")
    for (user, pw) in _accounts():
        out["sources"].append("IMAP (%s)" % user)
        try:
            M = imaplib.IMAP4_SSL(host)
            M.login(user, pw)
        except Exception as e:
            out["errors"].append("IMAP login failed for %s: %s" % (user, e))
            continue
        try:
            out["emails"].extend(_diagnose_account(M, cfg, provider, lookback_min, user))
        except Exception as e:
            out["errors"].append("IMAP scan error on %s: %s" % (user, e))
        finally:
            try:
                M.logout()
            except Exception:
                pass
    if not out["sources"]:
        out["errors"].append("No inbox configured — connect Gmail or save an IMAP fallback below.")
    return out
