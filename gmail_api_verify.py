"""
gmail_api_verify.py — Gmail-API path for payment auto-verification.

Unlike imap_verify (which needs an IMAP app-password per inbox), this uses a
one-click OAuth login from the web admin. The owner clicks "Connect Gmail",
signs in with Google, and a refresh token is stored in the DB (bot_settings,
which lives on the persistent volume and is shared with the bot process).

Design notes:
  • Credentials live in bot_settings, NOT token.json — Railway's filesystem is
    ephemeral, so a file would vanish on redeploy. The DB volume survives.
  • Matching (senders / amount regex / de-dup) is reused verbatim from
    imap_verify so the Gmail-API path and the IMAP path behave identically.
  • imap_verify.check_payment() calls search() here as an extra source, so every
    existing caller (UPI, USDT, PayPal, payment links, mini-app) benefits with
    no change to their code.

Requires a Google Cloud OAuth 2.0 *Web* client (client id + secret) with the
Gmail API enabled and this app's /admin/gmail/callback registered as a redirect
URI. Client id/secret are entered in the admin panel (or GOOGLE_OAUTH_CLIENT_ID
/ GOOGLE_OAUTH_CLIENT_SECRET env vars).
"""
import os
import time
import base64
import logging

import database as db
import imap_verify

logger = logging.getLogger(__name__)

# Google sometimes returns extra granted scopes (e.g. it echoes back the same
# scope in a different order); without this, oauthlib raises "Scope has changed".
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

# bot_settings keys
K_CLIENT_ID = "gmail_api_client_id"
K_CLIENT_SECRET = "gmail_api_client_secret"
K_TOKEN = "gmail_api_token"
K_EMAIL = "gmail_api_email"

_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_TOKEN_URI = "https://oauth2.googleapis.com/token"


# ── Client (OAuth app) config ────────────────────────────────────────────────
def client_id():
    return (db.get_setting(K_CLIENT_ID, "") or os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")).strip()


def client_secret():
    return (db.get_setting(K_CLIENT_SECRET, "") or os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")).strip()


def client_config(redirect_uri=None):
    """Dict for google_auth_oauthlib Flow.from_client_config, or None if unset."""
    cid, csec = client_id(), client_secret()
    if not cid or not csec:
        return None
    web = {
        "client_id": cid,
        "client_secret": csec,
        "auth_uri": _AUTH_URI,
        "token_uri": _TOKEN_URI,
    }
    if redirect_uri:
        web["redirect_uris"] = [redirect_uri]
    return {"web": web}


def has_client():
    return bool(client_id() and client_secret())


# ── Stored user credentials (the connected inbox) ────────────────────────────
def connected():
    return bool((db.get_setting(K_TOKEN, "") or "").strip())


def account_email():
    return (db.get_setting(K_EMAIL, "") or "").strip()


def save_credentials(creds):
    db.set_setting(K_TOKEN, creds.to_json())


def disconnect():
    db.delete_setting(K_TOKEN)
    db.delete_setting(K_EMAIL)


def _load_creds():
    """Build Credentials from the stored token, refreshing (and re-saving) if stale."""
    raw = (db.get_setting(K_TOKEN, "") or "").strip()
    if not raw:
        return None
    try:
        import json
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request

        info = json.loads(raw)
        # Fold in the app's client id/secret if the stored token omitted them
        # (needed so the refresh call can authenticate).
        info.setdefault("client_id", client_id())
        info.setdefault("client_secret", client_secret())
        info.setdefault("token_uri", _TOKEN_URI)
        creds = Credentials.from_authorized_user_info(info, SCOPES)
        if not creds.valid and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            save_credentials(creds)
        return creds if creds.valid else creds
    except Exception as e:
        logger.error("Gmail API load creds failed: %s", e)
        return None


def build_service():
    creds = _load_creds()
    if not creds:
        return None
    try:
        from googleapiclient.discovery import build
        return build("gmail", "v1", credentials=creds, cache_discovery=False)
    except Exception as e:
        logger.error("Gmail API build failed: %s", e)
        return None


def refresh_profile_email():
    """Fetch and persist the connected inbox address. Returns it, or None."""
    svc = build_service()
    if not svc:
        return None
    try:
        prof = svc.users().getProfile(userId="me").execute()
        addr = prof.get("emailAddress", "")
        if addr:
            db.set_setting(K_EMAIL, addr)
        return addr
    except Exception as e:
        logger.error("Gmail API getProfile failed: %s", e)
        return None


def test_connection():
    """Return (ok, message) for the admin 'Test' button."""
    svc = build_service()
    if not svc:
        return False, "Not connected or token invalid — click Connect Gmail again."
    try:
        prof = svc.users().getProfile(userId="me").execute()
        return True, "Connected: %s (%s messages)" % (
            prof.get("emailAddress", "?"), prof.get("messagesTotal", "?"))
    except Exception as e:
        return False, "Gmail API error: %s" % e


# ── Message body extraction ──────────────────────────────────────────────────
def _decode(data):
    try:
        return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", "replace")
    except Exception:
        return ""


def _extract_body(payload):
    """Recursively pull plain text (HTML stripped) from a Gmail API payload."""
    mime = payload.get("mimeType", "")
    data = payload.get("body", {}).get("data", "")
    if data:
        text = _decode(data)
        if mime == "text/html":
            return imap_verify._html_to_text(text)
        if mime.startswith("text/"):
            return text
    out = []
    for part in payload.get("parts", []) or []:
        t = _extract_body(part)
        if t:
            out.append(t)
    return " ".join(out)


# ── Search (mirrors imap_verify._search_account, via the API) ────────────────
def search(expected_amt, provider, lookback_min=20, used_ids=None):
    """Find a matching, unused payment email in the connected inbox.
    Returns the same dict shape as imap_verify.check_payment, or None."""
    used_ids = used_ids or set()
    cfg = imap_verify.PROVIDERS.get(provider)
    if not cfg or imap_verify._num(expected_amt) is None:
        return None
    svc = build_service()
    if not svc:
        return None

    hours = max(1, (int(lookback_min) + 59) // 60)
    senders = cfg.get("senders", [])
    from_q = " OR ".join("from:%s" % s for s in senders) if senders else ""
    query = ("(%s) " % from_q if from_q else "") + "newer_than:%dh" % hours

    try:
        resp = svc.users().messages().list(userId="me", q=query, maxResults=25).execute()
    except Exception as e:
        logger.error("Gmail API list failed: %s", e)
        return None

    msgs = resp.get("messages", []) or []
    if not msgs:
        return None

    cutoff = time.time() - int(lookback_min) * 60
    acct = account_email() or "gmail-api"
    for ref in msgs:
        try:
            msg = svc.users().messages().get(userId="me", id=ref["id"], format="full").execute()
        except Exception:
            continue

        ts = int(msg.get("internalDate", 0)) / 1000.0
        if ts and ts < cutoff:
            continue

        headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
        frm = str(headers.get("from", "")).lower()
        if senders and not any(s in frm for s in senders):
            continue

        subject = headers.get("subject", "")
        text = subject + " " + _extract_body(msg.get("payload", {}))
        amount, body_ref = imap_verify.match_text(text, provider, expected_amt)
        if amount is None:
            continue

        uref = body_ref or headers.get("message-id", "") or ("gmailapi:" + ref["id"])
        if uref in used_ids:
            continue
        return {"ref": uref, "amount": amount, "from": frm, "subject": subject, "account": acct}
    return None


def diagnose(provider, lookback_min=60):
    """List recent sender-matching emails in the connected inbox + the amount read.
    Mirrors imap_verify._diagnose_account for the admin diagnostic panel."""
    cfg = imap_verify.PROVIDERS.get(provider)
    rows = []
    if not cfg:
        return rows
    svc = build_service()
    if not svc:
        return rows
    hours = max(1, (int(lookback_min) + 59) // 60)
    senders = cfg.get("senders", [])
    from_q = " OR ".join("from:%s" % s for s in senders) if senders else ""
    query = ("(%s) " % from_q if from_q else "") + "newer_than:%dh" % hours
    try:
        resp = svc.users().messages().list(userId="me", q=query, maxResults=25).execute()
    except Exception as e:
        raise RuntimeError("Gmail API list failed: %s" % e)
    acct = account_email() or "gmail-api"
    for ref in resp.get("messages", []) or []:
        try:
            msg = svc.users().messages().get(userId="me", id=ref["id"], format="full").execute()
        except Exception:
            continue
        headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
        frm = str(headers.get("from", "")).lower()
        if senders and not any(s in frm for s in senders):
            continue
        subject = headers.get("subject", "")
        text = subject + " " + _extract_body(msg.get("payload", {}))
        ts = int(msg.get("internalDate", 0)) / 1000.0
        rows.append({"source": acct, "from": frm[:70], "subject": subject[:90],
                     "amount": imap_verify.find_amount(text, provider),
                     "when": time.strftime("%H:%M", time.localtime(ts)) if ts else ""})
    return rows
