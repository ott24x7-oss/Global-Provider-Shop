"""Custom payment links — admin-generated, unique-amount, IMAP auto-verified.

Admin generates a link for a custom amount (for external / WhatsApp sales); the
customer pays via UPI on a public web page; the existing Gmail IMAP unique-amount
matcher verifies the payment and the admin is notified. No wallet credit.
"""
import os
import secrets
import zlib
import io
import base64
import time
import datetime
import urllib.parse
import urllib.request

import database as db
import imap_verify
from config import BOT_TOKEN, ADMIN_IDS, BINANCE_PAY_LINK
try:
    from helpers import current_usd_to_inr
except Exception:
    current_usd_to_inr = lambda: 90.0

EXPIRY_HOURS = 24


def _token():
    return secrets.token_urlsafe(9)

def _syn_uid(token):
    # Synthetic reservation id so bot payments + other links avoid this amount.
    return 10 ** 13 + (zlib.crc32(token.encode()) & 0x7fffffff)


def public_base():
    """Public https base for the pay page (no trailing slash)."""
    for key in ("PAY_BASE_URL", "PUBLIC_URL"):
        v = os.environ.get(key, "").strip().rstrip("/")
        if v:
            return v
    wa = os.environ.get("WEBAPP_URL", "").strip().rstrip("/")
    if wa.endswith("/webapp"):
        return wa[:-len("/webapp")]
    return wa

def pay_url(token):
    base = public_base()
    return (base + "/pay/" + token) if base else ("/pay/" + token)


def generate(base_amount, note=""):
    """Create a payment link with a unique UPI (INR) amount + a unique Binance/USDT
    (USD) amount, so either method auto-verifies. Returns the link dict."""
    base = max(1, int(round(float(base_amount))))
    inr = int(imap_verify.unique_amount(base, "upi", db.active_pay_amounts("upi") | db.pending_link_amounts("upi")))
    usd = None
    try:
        rate = float(current_usd_to_inr())
        if rate > 0:
            usd = imap_verify.unique_amount(round(base / rate, 2), "binance", db.active_pay_amounts("binance"))
    except Exception:
        usd = None
    token = _token()
    db.create_payment_link(token, base, inr, "upi", (note or "").strip(), amount_usd=usd)
    try:
        db.reserve_pay_amount(_syn_uid(token), "upi", inr)
        if usd:
            db.reserve_pay_amount(_syn_uid(token) + 1, "binance", usd)
    except Exception:
        pass
    return db.get_payment_link(token)


def verify(token):
    """Check Gmail for a matching UPI (INR) or Binance/USDT (USD) payment. On match,
    mark paid + notify. Returns (status, link): 'paid'|'pending'|'expired'|'notfound'."""
    link = db.get_payment_link(token)
    if not link:
        return "notfound", None
    if link["status"] == "paid":
        return "paid", link
    if expired(link):
        return "expired", link
    if not imap_verify.configured():
        return "pending", link
    try:
        used = set(db.used_email_refs())
    except Exception:
        used = set()
    match = None
    try:
        match = imap_verify.check_payment(float(link["amount"]), "upi", 20, used)
    except Exception:
        match = None
    if not match and link.get("amount_usd"):
        try:
            match = imap_verify.check_payment(float(link["amount_usd"]), "binance", 20, used)
        except Exception:
            match = None
    if not match:
        return "pending", link
    try:
        db.mark_email_used(match.get("ref"))
    except Exception:
        pass
    db.mark_payment_link_paid(token, match.get("ref"))
    try:
        db.release_pay_amount(_syn_uid(token), "upi")
        db.release_pay_amount(_syn_uid(token) + 1, "binance")
    except Exception:
        pass
    link = db.get_payment_link(token)
    _notify_admins(link, match)
    return "paid", link


def _created_epoch(link):
    try:
        dt = datetime.datetime.strptime(str(link["created_at"])[:19], "%Y-%m-%d %H:%M:%S")
        return dt.replace(tzinfo=datetime.timezone.utc).timestamp()
    except Exception:
        return time.time()

def expired(link):
    if not link or link.get("status") == "paid":
        return False
    return time.time() > _created_epoch(link) + EXPIRY_HOURS * 3600

def expires_epoch_ms(link):
    return int((_created_epoch(link) + EXPIRY_HOURS * 3600) * 1000)

def _method(types):
    try:
        for m in db.get_payment_methods(True):
            if m.get("method_type") in types:
                return m
    except Exception:
        pass
    return None

def page_data(link):
    """Everything the pay page needs: amounts, methods (UPI/Binance/USDT), QRs, timer."""
    inr = int(link["amount"])
    usd = link.get("amount_usd")
    usd_s = ("%.2f" % float(usd)) if usd else None
    note = link.get("note") or ""
    methods = []
    upi = _method(("upi_id", "upi_qr"))
    upi_img = str((upi or {}).get("image_file") or "")
    if upi and (upi.get("value") or upi_img):
        vpa = upi.get("value") or ""
        dl = upi_deeplink(vpa, upi.get("display_name") or "Payment", inr, note or "Payment") if vpa else ""
        # Show the admin-uploaded UPI QR exactly as added in the bot.
        # Never bake the custom amount into an auto-generated QR.
        if upi_img.startswith("http"):
            qr = upi_img
        elif upi_img and os.path.exists(upi_img):
            qr = _file_data_uri(upi_img)
        elif vpa:
            qr = qr_data_uri("upi://pay?" + urllib.parse.urlencode({"pa": vpa, "pn": upi.get("display_name") or "Payment"}))
        else:
            qr = ""
        methods.append({"key": "upi", "title": "UPI Payment", "tag": "FASTEST", "icon": "upi", "sym": "₹",
                        "amount": "₹%d" % inr, "value": vpa, "payee": upi.get("display_name") or "",
                        "qr": qr, "deeplink": dl, "is_upi": True,
                        "desc": "GPay, PhonePe, Paytm, BHIM &amp; all UPI apps.", "net": ""})
    bina = _method(("binance",))
    if bina and bina.get("value"):
        img = str(bina.get("image_file") or "")
        methods.append({"key": "binance", "title": "Binance Pay", "tag": "USD", "icon": "binance", "sym": "◈",
                        "amount": ("$%s" % usd_s) if usd_s else "", "value": bina["value"], "payee": bina.get("display_name") or "",
                        "qr": (img if img.startswith("http") else qr_data_uri(bina["value"])),
                        "deeplink": (bina.get("pay_link") or BINANCE_PAY_LINK or ""), "is_upi": False,
                        "desc": "Pay with your Binance Pay ID, scan the QR, or tap Open Binance.", "net": ""})
    usdt = _method(("usdt_bep20", "usdt_trc20"))
    if usdt and usdt.get("value"):
        net = "BEP20" if usdt.get("method_type") == "usdt_bep20" else "TRC20"
        methods.append({"key": "usdt", "title": "USDT (%s)" % net, "tag": net, "icon": "usdt", "sym": "₮",
                        "amount": ("$%s" % usd_s) if usd_s else "", "value": usdt["value"], "payee": usdt.get("display_name") or "",
                        "qr": qr_data_uri(usdt["value"]), "deeplink": "", "is_upi": False,
                        "desc": "Send only on the %s network." % net, "net": net})
    return {"token": link["token"], "amount_inr": inr, "amount_usd": usd_s, "note": note,
            "status": link["status"], "paid": link["status"] == "paid",
            "expired": expired(link), "expires_ms": expires_epoch_ms(link), "methods": methods}


def _notify_admins(link, match=None):
    text = ("✅ <b>Payment received!</b>\n\n"
            "\U0001F4B0 Amount: <b>₹%s</b>\n"
            "\U0001F4DD Note: %s\n"
            "\U0001F517 Link: <code>%s</code>") % (int(link["amount"]), (link.get("note") or "—"), link["token"])
    if match and match.get("ref"):
        text += "\n\U0001F4E9 Ref: <code>%s</code>" % str(match["ref"])[:60]
    for aid in ADMIN_IDS:
        _tg_send(aid, text)

def _tg_send(chat_id, text):
    if not BOT_TOKEN:
        return
    try:
        body = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML"}).encode()
        urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % BOT_TOKEN, data=body, timeout=8)
    except Exception:
        pass


# ── UPI helpers for the public page ──
def upi_method():
    """Active UPI payment method dict (VPA in 'value'), or None."""
    try:
        for m in db.get_payment_methods(True):
            if m.get("method_type") in ("upi_id", "upi_qr"):
                return m
    except Exception:
        pass
    return None

def upi_deeplink(vpa, payee, amount, note=""):
    return "upi://pay?" + urllib.parse.urlencode({
        "pa": vpa, "pn": payee or "Payment", "am": "%d" % int(amount), "cu": "INR", "tn": note or "Payment"})

def qr_data_uri(text):
    """base64 PNG data URI for a QR of `text`, or '' if qrcode is unavailable."""
    try:
        import qrcode
        img = qrcode.make(text)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""

def _file_data_uri(path):
    """data: URI for a local image file (the admin-uploaded QR), or '' if unreadable."""
    try:
        import mimetypes
        with open(path, "rb") as f:
            raw = f.read()
        mime = mimetypes.guess_type(path)[0] or "image/jpeg"
        return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode())
    except Exception:
        return ""
