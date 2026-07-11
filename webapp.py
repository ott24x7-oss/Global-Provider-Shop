"""
webapp.py — Telegram Mini App (WebApp) backend.

Serves the custom-UI shop (web/webapp.html) and a small JSON API, all on the bot's
public Railway domain via the Flask app. Every request is authenticated by validating
Telegram's signed `initData` with the bot token (HMAC-SHA256) — no separate login.

Mounted by web_admin.py:  from webapp import bp ; app.register_blueprint(bp)
Set the bot's WebApp button by giving WEBAPP_URL = https://<your-domain>/webapp
"""
import os, hmac, hashlib, json, time, urllib.parse, urllib.request
from flask import Blueprint, request, jsonify, Response, send_file
from config import BOT_TOKEN, ADMIN_IDS, ADMIN_CONTACT, REFER_ENABLED, CATEGORIES, WEBAPP_BRAND
from helpers import current_usd_to_inr, get_balance
from button_styles import raw_button
import database as db
import stock_manager as sm
import supplier_client
from product_visuals import brand_of, is_ms_product

bp = Blueprint("webapp", __name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_brand = None


# ── auth ──────────────────────────────────────────────────────────────────────
def _validate(init_data, max_age=86400):
    """Validate Telegram WebApp initData. Returns the user dict, or None."""
    if not init_data or not BOT_TOKEN:
        return None
    try:
        pairs = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None
    recv = pairs.pop("hash", None)
    if not recv:
        return None
    try:
        if max_age and time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
    except Exception:
        pass
    dcs = "\n".join("%s=%s" % (k, pairs[k]) for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, recv):
        return None
    try:
        return json.loads(pairs.get("user", "{}"))
    except Exception:
        return None


def _user_from_request():
    data = request.get_json(silent=True) or {}
    tg_user = _validate(data.get("initData", ""))
    if not tg_user or not tg_user.get("id"):
        return None, data
    uid = int(tg_user["id"])
    db.get_or_create_user(uid, tg_user.get("username"), tg_user.get("first_name"))
    return uid, data


def _qr_path(m):
    """Resolve a payment method's QR image to an existing file path, or None.
    image_file is stored by the bot/web admin as a relative path (images/pm_X_qr.jpg)."""
    img = ((m or {}).get("image_file") or "").strip()
    if not img:
        return None
    for p in (img, os.path.join(BASE_DIR, img)):
        if os.path.exists(p):
            return p
    return None


def _tg_send(chat_id, text, kb=None):
    try:
        fields = {"chat_id": chat_id, "text": text}
        if kb is not None:
            fields["reply_markup"] = json.dumps(kb)
        body = urllib.parse.urlencode(fields).encode()
        urllib.request.urlopen(
            "https://api.telegram.org/bot%s/sendMessage" % BOT_TOKEN, data=body, timeout=8)
    except Exception:
        pass


def _brand_name():
    global _brand
    if WEBAPP_BRAND:
        return WEBAPP_BRAND
    if _brand is None:
        try:
            r = urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % BOT_TOKEN, timeout=6)
            _brand = json.loads(r.read()).get("result", {}).get("first_name") or "Shop"
        except Exception:
            _brand = "Shop"
    return _brand


def _branding():
    """Mini App branding — editable from the web admin (Branding page). Defaults to
    the default look so nothing changes until the admin customizes it."""
    g = db.get_setting
    logo_fn = g("brand_logo")
    return {
        "name":       g("brand_name") or WEBAPP_BRAND or "",
        "tagline":    g("brand_tagline") or "",
        "hero_title": g("brand_hero_title") or "Premium OTT & Software",
        "hero_sub":   g("brand_hero_sub") or "Instant Delivery · 24×7",
        "accent":     g("brand_accent") or "#FBBF24",
        "accent2":    g("brand_accent2") or g("brand_accent") or "#F97316",
        "support":    g("brand_support") or "",
        "logo":       ("/webapp/api/brand/logo?v=" + str(g("brand_logo_v") or "1")) if logo_fn else "",
    }


def _bot_info():
    global _brand
    if _brand is None:
        _brand_name()
    if _brand is None:
        return {}
    try:
        r = urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % BOT_TOKEN, timeout=6)
        info = json.loads(r.read()).get("result", {})
        return info or {}
    except Exception:
        return {}


def _bot_username():
    try:
        return _bot_info().get("username")
    except Exception:
        return None


def _brand_logo_domain(name):
    """Resolve a brand domain for the Mini App logo (custom emoji can't render on the
    web). The client tries clearbit then a favicon service, so we just need the domain."""
    try:
        from web_admin import product_logo_domain
        return product_logo_domain(name) or ""
    except Exception:
        return ""


# ── routes ────────────────────────────────────────────────────────────────────
_HTML_CACHE = None

@bp.route("/webapp")
@bp.route("/webapp/")
def webapp_index():
    global _HTML_CACHE
    if _HTML_CACHE is None:
        try:
            with open(os.path.join(BASE_DIR, "web", "webapp.html"), encoding="utf-8") as f:
                _HTML_CACHE = f.read()
        except Exception:
            _HTML_CACHE = "<h3>Shop app not found.</h3>"
    # Inject the current Mini App logo (cache-busted by its version) into the splash,
    # so it shows the uploaded brand logo immediately — not a stale CDN-cached fallback.
    logo_fn = (db.get_setting("brand_logo") or "").strip()
    if logo_fn:
        logo_url = "/webapp/api/brand/logo?v=" + str(db.get_setting("brand_logo_v") or "1")
    else:
        # No logo uploaded yet — leave empty so the splash degrades to the loading
        # bar (never a placeholder/old-brand image). Upload a logo in /admin/branding.
        logo_url = ""
    html = _HTML_CACHE.replace("__BRAND_LOGO__", logo_url)
    return Response(html, content_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store"})

def _safe_api_payload(error=None):
    return jsonify(ok=True, error=error, brand=_brand_name(), rate=current_usd_to_inr(),
                   user={"id": None, "first_name": "Guest", "balance": 0, "guest": True},
                   products=[],
                   categories=[{"id": key, "name": meta.get("name", key.title()), "emoji": meta.get("emoji", "")}
                               for key, meta in CATEGORIES.items()],
                   referral={"enabled": REFER_ENABLED, "unlocked": False, "link": None,
                             "stats": None, "unlock_amount": None},
                   support={"contact": ADMIN_CONTACT},
                   branding=_branding(),
                   bot={"username": None, "url": None})

@bp.errorhandler(Exception)
def webapp_error(e):
    return _safe_api_payload(str(e)), 200

@bp.route("/webapp/api/data", methods=["GET", "POST"])
def api_data():
    uid, _ = _user_from_request()
    guest = uid is None
    u = {} if guest else (db.get_user(uid) or {})
    prods = []
    brand_emojis = db.get_brand_emojis()
    _img_ver = db.get_setting("prod_img_ver", "1") or "1"
    for p in db.get_products():
        auto = p["delivery_type"] == "auto"
        stock = sm.get_stock_count(p.get("stock_file") or "") if auto else None
        if auto and (stock or 0) <= 0:
            continue   # hide out-of-stock auto products from the Mini App (in-stock only)
        bkey = brand_of(p["name"])[0]
        # Prefer an admin-uploaded product image; else fall back to the auto logo.
        if (p.get("image_file") or "").strip():
            _logo = "/assets/product/%d?v=%s" % (p["id"], _img_ver)
            _logo2 = ""
        else:
            dom = _brand_logo_domain(p["name"])
            _logo = ("https://unavatar.io/" + dom) if dom else ""
            _logo2 = ("https://www.google.com/s2/favicons?sz=128&domain=" + dom) if dom else ""
        prods.append({
            "id": p["id"], "name": p["name"],
            "emoji": brand_emojis.get(bkey) or (p.get("emoji") or ""),
            "logo":  _logo,
            "logo2": _logo2,
            "price": p["price"], "category": p.get("category", "other"),
            "delivery_type": p["delivery_type"],
            "stock": stock if stock is not None else -1,
            "is_ms": is_ms_product(p["name"]),
            "description": p.get("short_description") or p.get("description") or "",
        })
    bot_username = _bot_username()
    referral_unlocked = db.is_ref_unlocked(uid) if REFER_ENABLED and not guest else False
    referral_link = None
    if REFER_ENABLED and referral_unlocked and bot_username and not guest:
        referral_link = f"https://t.me/{bot_username}?start=ref_{uid}"
    categories = []
    seen = set()
    for key, meta in CATEGORIES.items():
        categories.append({"id": key, "name": meta.get("name", key.title()), "emoji": meta.get("emoji", "🛍")})
        seen.add(key)
    for p in prods:
        if p["category"] not in seen:
            categories.append({"id": p["category"], "name": p["category"].title(), "emoji": "🛍"})
            seen.add(p["category"])

    bot_url = f"https://t.me/{bot_username}" if bot_username else None
    return jsonify(ok=True, brand=_brand_name(), rate=current_usd_to_inr(),
                   user={"id": uid, "first_name": (u.get("first_name") or "Guest"),
                         "balance": (get_balance(uid) if uid else 0), "guest": guest},
                   products=prods,
                   categories=categories,
                   referral={
                       "enabled": REFER_ENABLED,
                       "unlocked": referral_unlocked,
                       "link": referral_link,
                       "stats": db.get_ref_stats(uid) if REFER_ENABLED and not guest else None,
                       "unlock_amount": int(db.get_ref_setting("min_unlock", "500")) if REFER_ENABLED else None,
                   },
                   support={"contact": ADMIN_CONTACT},
                   branding=_branding(),
                   bot={"username": bot_username, "url": bot_url},
                   )


@bp.route("/webapp/api/brand/logo")
def api_brand_logo():
    """Serve the brand logo uploaded from the web admin Branding page (public)."""
    a = db.get_asset("brand_logo")
    if a:
        resp = Response(a[1], mimetype=a[0])
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp
    fn = (db.get_setting("brand_logo") or "").strip()
    if fn and fn != "db":
        for p in (fn, os.path.join(BASE_DIR, fn)):
            if os.path.exists(p):
                resp = send_file(p)
                resp.headers["Cache-Control"] = "public, max-age=300"
                return resp
    return Response(status=404)


@bp.route("/webapp/api/support", methods=["POST"])
def api_support():
    uid, _ = _user_from_request()
    if uid is None:
        return jsonify(ok=False), 401
    msg = (
        f"🆘 Support request received via WebApp.\n"
        f"We have notified our team and will reach out in your chat soon.\n"
        f"If you need immediate help, message @{ADMIN_CONTACT}."
    )
    _tg_send(uid, msg)
    for aid in ADMIN_IDS:
        _tg_send(aid, f"🆘 WebApp Support Request from user {uid}. Please follow up.")
    return jsonify(ok=True)


@bp.route("/webapp/api/deposit", methods=["POST"])
def api_deposit():
    uid, _ = _user_from_request()
    if uid is None:
        return jsonify(ok=False), 401
    kb = {"inline_keyboard": [[raw_button("Open Deposit", callback_data="pay_topup_menu", action_type="deposit")]]}
    _tg_send(uid, "💳 Add funds to your wallet — tap below 👇", kb)
    return jsonify(ok=True)


@bp.route("/webapp/api/orders", methods=["POST"])
def api_orders():
    uid, _ = _user_from_request()
    if uid is None:
        return jsonify(ok=False), 401
    out = []
    for o in db.get_user_orders(uid, limit=30):
        o = dict(o)
        out.append({
            "id": o.get("id"), "name": o.get("product_name", ""),
            "price": o.get("credits_used", 0), "qty": o.get("quantity", 1),
            "status": o.get("status", "pending"),
            "date": str(o.get("created_at", ""))[:16],
            "keys": o.get("delivery_data") or "",
        })
    return jsonify(ok=True, orders=out)


@bp.route("/webapp/api/buy", methods=["POST"])
def api_buy():
    uid, data = _user_from_request()
    if uid is None:
        return jsonify(ok=False, error="auth"), 401
    try:
        pid = int(data.get("product_id"))
        qty = max(1, min(int(data.get("qty", 1)), 99))
    except Exception:
        return jsonify(ok=False, error="bad request"), 400

    p = db.get_product(pid)
    if not p or not p.get("active", 1):
        return jsonify(ok=False, error="Product unavailable"), 404
    bal = get_balance(uid)
    total = p["price"] * qty
    if bal < total:
        return jsonify(ok=False, error="insufficient", need=total - bal)

    # deliver auto-stock if available (same logic as the bot's wallet purchase)
    items, delivered = [], 0
    if str(p.get("stock_file") or "").startswith("supplier:"):
        items = supplier_client.fulfill(p["stock_file"], qty)
        delivered = len(items)
    elif p["delivery_type"] == "auto" and p.get("stock_file"):
        items = sm.pop_stock_multi(p["stock_file"], qty)
        delivered = len(items)

    db.deduct_credits(uid, total, "WebApp:%s x%d" % (p["name"], qty))
    # Supplier-backed product the provider couldn't deliver -> refund (an admin can't fulfill it).
    is_supplier = str(p.get("stock_file") or "").startswith("supplier:")
    if is_supplier and delivered < qty:
        refund = p["price"] * (qty - delivered)
        if refund > 0:
            db.refund_credits(uid, refund, "Out of stock: %s" % p["name"])
        if delivered == 0:
            return jsonify(ok=False, error="out_of_stock",
                           message="Temporarily out of stock — your wallet was refunded.",
                           balance=get_balance(uid))
        total = p["price"] * delivered   # keep the charge only for what was delivered
    dtxt = "\n".join(items) if items else None
    status = "delivered" if (delivered == qty and delivered > 0) or (is_supplier and delivered > 0) else "pending"
    oid = db.create_order(uid, pid, p["name"], total, qty, delivered, dtxt, status)
    try:
        db.log_sale(pid, p["name"], uid, qty, total, "webapp")
    except Exception:
        pass
    new_bal = get_balance(uid)

    # notify in the chat too (keys persist) + ping admin for anything pending
    if delivered > 0 and dtxt:
        _tg_send(uid, "✅ Order #%d delivered!\n%s %s × %d\n\nKeys:\n%s" %
                 (oid, p.get("emoji", "📦"), p["name"], qty, dtxt))
    if delivered < qty:
        from config import ADMIN_IDS
        for aid in ADMIN_IDS:
            _tg_send(aid, "🛒 WebApp order #%d — ACTION NEEDED\n%s × %d · %s\n%d/%d auto-delivered." %
                     (oid, p["name"], qty, "₹%d" % total, delivered, qty))

    return jsonify(ok=True, order_id=oid, delivered=delivered, keys=items,
                   status=status, balance=new_bal)


# ── In-app payment (top-up) — reuses the bot's unique-amount + IMAP auto-verify ──
# Flow: client tops up the wallet shortfall here -> the background payment_autoverify_job
# matches the UPI/USDT email and credits the wallet -> client polls balance and then
# completes the purchase via /api/buy. Only auto-verifiable methods (UPI / USDT-Binance)
# are offered; if none/IMAP off, the client falls back to the in-bot checkout.
@bp.route("/webapp/api/pay/methods", methods=["POST"])
def api_pay_methods():
    uid, _ = _user_from_request()
    if uid is None:
        return jsonify(ok=False), 401
    import imap_verify
    # Only offer in-app pay when the auto-verify safety net is actually running.
    # Without IMAP the background job (payment.py) never reads the reservation —
    # no credit, no admin record, no expiry notice. In that case return no methods
    # so the client falls back to the in-bot checkout (which logs a payment_request).
    if not imap_verify.configured():
        return jsonify(ok=True, auto=False, methods=[])
    out = []
    for m in db.get_payment_methods(active_only=True):
        prov = imap_verify.provider_for(m.get("method_type"))
        if prov not in ("upi", "binance"):
            continue  # only auto-verifiable methods can confirm in-app
        out.append({"id": m["id"], "name": m.get("display_name") or "Pay",
                    "kind": "upi" if prov == "upi" else "usdt"})
    return jsonify(ok=True, auto=True, methods=out)


@bp.route("/webapp/api/pay/create", methods=["POST"])
def api_pay_create():
    uid, data = _user_from_request()
    if uid is None:
        return jsonify(ok=False, error="auth"), 401
    import imap_verify
    if not imap_verify.configured():                # safety net off → use in-bot checkout
        return jsonify(ok=False, error="Auto-pay unavailable"), 503
    try:
        mid  = int(data.get("method_id"))
        need = int(data.get("amount", 0))          # INR top-up the wallet needs
    except Exception:
        return jsonify(ok=False, error="bad request"), 400
    if need < 1:
        need = 1
    m = db.get_payment_method(mid)
    if not m or not m.get("active", 1):
        return jsonify(ok=False, error="Method unavailable"), 404
    prov = imap_verify.provider_for(m.get("method_type"))
    if prov not in ("upi", "binance"):
        return jsonify(ok=False, error="not auto-verifiable"), 400
    rate = current_usd_to_inr() or 1
    db.release_pay_amount(uid)                      # one reservation per user
    note = m.get("extra_note") or ""
    qr   = ("/webapp/api/pay/qr/%d" % mid) if _qr_path(m) else None
    if prov == "binance":
        usd_base = round(float(need) / rate, 2)
        usd_uniq = imap_verify.unique_amount(usd_base, "binance", db.active_pay_amounts("binance"))
        grant    = int(round(usd_uniq * rate))
        disp     = "%.2f USDT" % usd_uniq
        db.reserve_pay_amount(uid, "binance", usd_uniq, method_id=mid, credits=grant,
                              display=disp, purpose="wallet")
        return jsonify(ok=True, auto=imap_verify.configured(), provider="usdt",
                       name=m.get("display_name") or "USDT", address=(m.get("value") or "").strip(),
                       note=note, pay_value=("%.2f" % usd_uniq), pay_display=disp, credits=grant, qr=qr)
    # UPI — INR, 1:1 credit
    inr_uniq = int(imap_verify.unique_amount(float(need), "upi", db.active_pay_amounts("upi")))
    disp     = "₹%d" % inr_uniq
    db.reserve_pay_amount(uid, "upi", float(inr_uniq), method_id=mid, credits=inr_uniq,
                          display=disp, purpose="wallet")
    # No upi:// deep link: Telegram's in-app webview can't handle custom schemes
    # (it throws ERR_UNKNOWN_URL_SCHEME and breaks the Mini App). The client shows a
    # copy-the-UPI-ID + pay-in-your-app flow instead.
    vpa  = (m.get("value") or "").strip()
    return jsonify(ok=True, auto=imap_verify.configured(), provider="upi",
                   name=m.get("display_name") or "UPI", address=vpa, note=note,
                   pay_value=str(inr_uniq), pay_display=disp, credits=inr_uniq, qr=qr)


@bp.route("/webapp/api/pay/status", methods=["POST"])
def api_pay_status():
    uid, _ = _user_from_request()
    if uid is None:
        return jsonify(ok=False), 401
    # A reservation is DELETED the instant a matching payment auto-verifies
    # (payment.py -> release_pay_amount), whereas one that merely lapses is kept and
    # flagged expired=1. So "no reservation" == confirmed. This is the reliable signal
    # — it works even for admins (ADMIN_UNLIMITED_BALANCE) whose displayed balance
    # never changes, so the old balance-only check never fired the success message.
    res = db.get_reservation(uid)
    return jsonify(ok=True, balance=(get_balance(uid) if uid else 0),
                   confirmed=(res is None), expired=bool(res and res.get("expired")))


@bp.route("/webapp/api/pay/qr/<int:mid>")
def api_pay_qr(mid):
    """Serve a payment method's QR image (public — it's shown to every customer at
    checkout). Also used by the web admin preview. Path comes from the DB, not the
    request, so there is no traversal risk."""
    path = _qr_path(db.get_payment_method(mid))
    if not path:
        return Response(status=404)
    resp = send_file(path)
    resp.headers["Cache-Control"] = "no-cache"   # so a re-uploaded QR shows immediately
    return resp
