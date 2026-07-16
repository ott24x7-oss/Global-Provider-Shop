"""
web_admin.py — Admin Web Panel (brand set via WEBAPP_BRAND)
Access: https://your-railway-url.railway.app/admin
Set ADMIN_SECRET in Railway variables to protect it.
"""
import csv, hmac, io, json, mimetypes, os, random, re, secrets, string, sys, time, sqlite3, urllib.request
from datetime import datetime
from functools import wraps

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from flask import (Flask, Response, render_template, render_template_string, request, redirect,
                   url_for, session, jsonify, flash)
import database as app_db
import update_notifier as update_posts
import reseller_api as reseller_api
import force_join
import payment_links as paylinks
import supplier_client

app_db.init_db()
reseller_api.ensure_schema()

app = Flask(__name__,
            template_folder=os.path.join(BASE_DIR, "web", "templates"),
            static_folder=os.path.join(BASE_DIR, "web", "static"))

# Session signing key — NEVER fall back to a public/static default (that would let
# anyone forge an admin session cookie and take over). Random one if unset.
_sk = os.environ.get("WEB_SECRET_KEY", "").strip()
if not _sk:
    _sk = secrets.token_hex(32)
    print("⚠️  WEB_SECRET_KEY not set — using a random key for this run. "
          "Set WEB_SECRET_KEY in env so admin sessions survive restarts.")
app.secret_key = _sk

# Admin-panel password — never a guessable static default. If unset, generate a
# random one and print it to the logs so the owner can find it.
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "").strip()
if not ADMIN_SECRET:
    ADMIN_SECRET = secrets.token_urlsafe(12)
    print("⚠️  ADMIN_SECRET not set — temporary admin password for THIS run:")
    print("    >>>  %s  <<<" % ADMIN_SECRET)
    print("    Set ADMIN_SECRET in env for a permanent password.")

# ── License gate — locks ONLY the /admin web when the rent lapses. No-op unless
# LICENSE_API_URL + LICENSE_KEY are set. The bot, reseller API + /upi keep running.
import license_client
# Stay reachable even while locked, so the operator can always see their billing
# status, grab a Renew / portal link, and sign in/out to do so.
_LICENSE_GATE_EXEMPT = ("/admin/subscription", "/admin/login", "/admin/logout")
@app.before_request
def _license_gate():
    p = request.path or ""
    if p.startswith("/admin") and not p.startswith(_LICENSE_GATE_EXEMPT) and license_client.is_locked():
        return license_client.lock_html(), 402

@app.context_processor
def _inject_license_flags():
    # Drives the sidebar "Subscription" link — shown only on rented (licence-managed) deploys.
    # `brand` powers all admin brand text — set WEBAPP_BRAND in Railway to rename the whole panel.
    brand = (os.environ.get("WEBAPP_BRAND", "") or "").strip() or "Shop"
    try:
        return {"license_managed": license_client.configured(), "brand": brand}
    except Exception:
        return {"license_managed": False, "brand": brand}

# Harden the session cookie: HTTPS-only, not readable by JS, blocks cross-site POST (CSRF).
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=True,
    PERMANENT_SESSION_LIFETIME=7 * 24 * 3600,
)

# ── Brand logo from a product name (first 1–2 words → domain → logo.clearbit.com).
#    Registered as product_logo(name) for templates; the <img> falls back to emoji. ──
_BRAND_DOMAINS = {
    "amazon prime": "primevideo.com", "prime video": "primevideo.com",
    "disney hotstar": "hotstar.com", "disney+ hotstar": "hotstar.com",
    "sony liv": "sonyliv.com", "hbo max": "hbomax.com", "apple music": "apple.com",
    "apple tv": "apple.com", "youtube premium": "youtube.com", "microsoft 365": "microsoft.com",
    "google gemini": "gemini.google.com", "alt balaji": "altbalaji.com",
    "netflix": "netflix.com", "spotify": "spotify.com", "youtube": "youtube.com",
    "chatgpt": "openai.com", "openai": "openai.com", "prime": "primevideo.com",
    "amazon": "amazon.com", "hotstar": "hotstar.com", "disney": "disneyplus.com",
    "jiocinema": "jiocinema.com", "jio": "jio.com", "sonyliv": "sonyliv.com",
    "zee5": "zee5.com", "nordvpn": "nordvpn.com", "expressvpn": "expressvpn.com",
    "canva": "canva.com", "figma": "figma.com", "adobe": "adobe.com",
    "linkedin": "linkedin.com", "capcut": "capcut.com", "gemini": "gemini.google.com",
    "claude": "claude.ai", "perplexity": "perplexity.ai", "telegram": "telegram.org",
    "gmail": "google.com", "google": "google.com", "microsoft": "microsoft.com",
    "office": "microsoft.com", "apple": "apple.com", "crunchyroll": "crunchyroll.com",
    "hbo": "hbomax.com", "grammarly": "grammarly.com", "duolingo": "duolingo.com",
    "tinder": "tinder.com", "ullu": "ullu.app", "altbalaji": "altbalaji.com",
    "coursera": "coursera.org", "udemy": "udemy.com", "skillshare": "skillshare.com",
    "leetcode": "leetcode.com", "scribd": "scribd.com", "quillbot": "quillbot.com",
    # catalog brands where "<first-word>.com" guesses wrong — point at the real logo domain
    "coreldraw": "coreldraw.com", "corel": "coreldraw.com", "edx": "edx.org",
    "notion": "notion.so", "beautiful": "beautiful.ai", "notegpt": "notegpt.io",
    "iask": "iask.ai", "supergrok": "x.ai", "grok": "x.ai", "autodesk": "autodesk.com",
    "picsart": "picsart.com", "miro": "miro.com", "mcafee": "mcafee.com",
    # AI tools / SaaS — catalog "new stock" + brands whose "<first-word>.com" guess 404s
    "elevenlabs": "elevenlabs.io", "gamma": "gamma.app", "lovable": "lovable.dev",
    "n8n": "n8n.io", "replit": "replit.com", "midjourney": "midjourney.com",
    "runway": "runwayml.com", "runwayml": "runwayml.com", "synthesia": "synthesia.io",
    "heygen": "heygen.com", "jasper": "jasper.ai", "suno": "suno.com", "udio": "udio.com",
    "krea": "krea.ai", "ideogram": "ideogram.ai", "leonardo": "leonardo.ai",
    "descript": "descript.com", "pictory": "pictory.ai", "veed": "veed.io",
    "invideo": "invideo.io", "fliki": "fliki.ai", "murf": "murf.ai",
    "speechify": "speechify.com", "writesonic": "writesonic.com", "deepl": "deepl.com",
    "manus": "manus.im", "deepseek": "deepseek.com", "mistral": "mistral.ai",
    "elevenlab": "elevenlabs.io",
    # learning
    "masterclass": "masterclass.com", "brilliant": "brilliant.org", "datacamp": "datacamp.com",
    "codecademy": "codecademy.com", "pluralsight": "pluralsight.com", "chegg": "chegg.com",
    "quizlet": "quizlet.com", "turnitin": "turnitin.com",
    # streaming (non-.com)
    "mubi": "mubi.com", "viki": "viki.com", "hoichoi": "hoichoi.tv", "aha": "aha.video",
}

def product_logo_domain(name):
    """Best-guess brand DOMAIN from a product name. Tries the first 1-2 words, then
    scans the rest of the name for any known brand keyword (so 'Premium ChatGPT' or
    '1 Year ElevenLabs' still match without renaming the product), then falls back to
    '<first-word>.com'. Returns '' only for an empty name."""
    n = re.sub(r"\s+", " ", (name or "").strip().lower())
    if not n:
        return ""
    words = n.split(" ")
    # 1) highest confidence: first two words, then first word
    domain = _BRAND_DOMAINS.get(" ".join(words[:2])) or _BRAND_DOMAINS.get(words[0])
    # 2) any known 2-word brand anywhere in the name
    if not domain:
        for i in range(len(words) - 1):
            domain = _BRAND_DOMAINS.get(words[i] + " " + words[i + 1])
            if domain:
                break
    # 3) any known single-word brand anywhere in the name
    if not domain:
        for w in words:
            if w in _BRAND_DOMAINS:
                domain = _BRAND_DOMAINS[w]
                break
    # 4) fallback: '<first-word>.com'
    if not domain:
        slug   = re.sub(r"[^a-z0-9]", "", words[0])
        domain = (slug + ".com") if slug else ""
    return domain

def product_logo_url(name):
    """Brand logo URL (clearbit) from a product name; '' if none."""
    d = product_logo_domain(name)
    return ("https://logo.clearbit.com/" + d) if d else ""

app.jinja_env.globals["product_logo"] = product_logo_url

# Brand key parity with the bot (so web previews resolve the same configured icon).
try:
    from product_visuals import brand_of as _pv_brand_of
except Exception:
    def _pv_brand_of(name):
        words = str(name or "").split()
        if not words:
            return ("other", "Other")
        return ("".join(c for c in words[0].lower() if c.isalnum()) or "other", words[0])

def brand_emoji_override(name):
    """Admin-set unicode brand emoji for a product name, or '' if none/custom."""
    try:
        key = _pv_brand_of(name)[0]
        row = q1("SELECT emoji_id FROM brand_logos WHERE brand_key=? AND COALESCE(kind,'custom')='unicode'", (key,))
        return row["emoji_id"] if row else ""
    except Exception:
        return ""

app.jinja_env.globals["brand_emoji"] = brand_emoji_override

def category_label(cat, fallback=""):
    """Emoji + name, de-duplicated — built-in category names already embed the emoji,
    so prepending it again would double it (🎬 🎬 Streaming…)."""
    if not cat:
        return fallback
    name  = str(cat.get("name") or "").strip()
    emoji = str(cat.get("emoji") or "").strip()
    if not name:
        return emoji or fallback
    if emoji and name.startswith(emoji):
        return name
    return (emoji + " " + name).strip() if emoji else name

app.jinja_env.globals["cat_label"] = category_label

try:
    from webapp import bp as webapp_bp
    app.register_blueprint(webapp_bp)
except Exception as e:
    print(f"WebApp blueprint not registered: {e}")

# Public SEO website (home, /products, /product/<id>, /about, /faq, sitemap, robots).
# Owns "/", so the admin lives under /admin.
try:
    from public_site import bp as public_bp
    app.register_blueprint(public_bp)
except Exception as e:
    print(f"Public site blueprint not registered: {e}")

# ── UPI tap-to-pay redirect: https -> upi://pay (Telegram can't link upi:// directly) ──
@app.route("/upi")
def upi_pay_redirect():
    from urllib.parse import urlencode
    from markupsafe import escape
    pa = request.args.get("pa", "").strip()
    _brand = (os.environ.get("WEBAPP_BRAND", "") or "").strip() or "Shop"
    pn = request.args.get("pn", _brand).strip()
    am = request.args.get("am", "").strip()
    cu = request.args.get("cu", "INR").strip()
    tn = request.args.get("tn", _brand + " Top-Up").strip()
    if "@" not in pa or (am and not re.match(r"^\d+(\.\d{1,2})?$", am)):
        return Response("Invalid UPI parameters", status=400)
    upi = "upi://pay?" + urlencode({"pa": pa, "pn": pn, "am": am, "cu": cu, "tn": tn})
    j   = json.dumps(upi)   # safely quoted for the JS string + href attribute
    html = (
        "<!doctype html><html><head>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Open UPI app</title>"
        f"<script>setTimeout(function(){{window.location.href={j};}},80);</script>"
        "</head><body style='font-family:sans-serif;text-align:center;padding:48px 20px;background:#0f1115;color:#eee'>"
        "<h2>💸 Opening your UPI app…</h2>"
        f"<p style='font-size:20px;margin:16px 0'>Pay <b>₹{escape(am)}</b></p>"
        f"<p style='color:#9aa'>to <code>{escape(pa)}</code></p>"
        f"<p style='margin-top:26px'><a href={j} style='display:inline-block;padding:16px 28px;"
        "background:#1a73e8;color:#fff;border-radius:10px;text-decoration:none;font-size:18px'>Open UPI App</a></p>"
        "<p style='color:#888;font-size:13px;margin-top:18px'>If it doesn't open automatically, tap the button — "
        "then return to the bot and tap “I Paid”.</p>"
        "</body></html>"
    )
    return Response(html, mimetype="text/html")


# ── Use a direct sqlite3 connection (separate from bot's thread-local conn) ──
DATABASE_FILE = os.environ.get("DATABASE_FILE", "data/shop.db")

def get_conn():
    """Get a fresh SQLite connection for web requests (not shared with bot)."""
    conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn

def q(sql, args=()):
    """Execute a query and return all rows as dicts."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, args)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

def q1(sql, args=()):
    """Execute a query and return first row as dict or None."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, args)
        r = cur.fetchone()
        return dict(r) if r else None
    finally:
        conn.close()

def qval(sql, args=()):
    """Execute a query and return single scalar value."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, args)
        r = cur.fetchone()
        return r[0] if r else 0
    finally:
        conn.close()

def qcount(sql, args=()):
    try:
        return qval(sql, args)
    except Exception:
        return 0

def execute(sql, args=()):
    """Execute an INSERT/UPDATE/DELETE."""
    conn = get_conn()
    try:
        conn.execute(sql, args)
        conn.commit()
        return True
    except Exception as e:
        print(f"DB error: {e}")
        return False
    finally:
        conn.close()

def _normalize_force_channel(chat_id, invite_link):
    chat_id = (chat_id or "").strip()
    invite_link = (invite_link or "").strip()
    link_ref = ""
    if "t.me/" in invite_link.lower():
        slug = invite_link.split("t.me/", 1)[-1].strip().strip("/")
        slug = slug.split("?", 1)[0].split("/", 1)[0]
        if slug and not slug.startswith("+") and not slug.lower().startswith("joinchat"):
            link_ref = "@" + slug
    if "t.me/" in chat_id.lower():
        slug = chat_id.split("t.me/", 1)[-1].strip("/")
        if slug and not slug.startswith("+") and not slug.lower().startswith("joinchat"):
            chat_id = "@" + slug
            invite_link = invite_link or "https://t.me/" + slug
    elif link_ref and not chat_id.startswith("@") and not re.fullmatch(r"-?\d+", chat_id):
        chat_id = link_ref
    if chat_id.startswith("@") and not invite_link:
        invite_link = "https://t.me/" + chat_id[1:]
    return chat_id, invite_link

# ── Stock manager (file-based, safe to import) ──
def _sm():
    import stock_manager as s
    return s

def _safe_stock_file(name, pid):
    safe = re.sub(r"[^a-z0-9]+", "_", (name or "product").lower())[:40].strip("_")
    return f"data/stock/{safe or 'product'}_{pid}.txt"

def _ensure_stock_file(pid, name=None):
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if not p:
        return None
    sf = p.get("stock_file")
    if not sf:
        sf = _safe_stock_file(name or p.get("name"), pid)
        execute("UPDATE products SET stock_file=?, delivery_type='auto' WHERE id=?", (sf, pid))
    else:
        execute("UPDATE products SET delivery_type='auto' WHERE id=?", (pid,))
    os.makedirs(os.path.dirname(sf) if os.path.dirname(sf) else ".", exist_ok=True)
    if not os.path.exists(sf):
        open(sf, "w", encoding="utf-8").close()
    return sf

def _parse_price(value, default=0):
    try:
        cleaned = re.sub(r"[^0-9.]", "", str(value or ""))
        return int(float(cleaned)) if cleaned else default
    except Exception:
        return default

def _category_key(value, categories):
    raw = (value or "other").strip()
    if not raw:
        return "other"
    if raw in categories:
        return raw
    lowered = raw.lower()
    for key, meta in categories.items():
        if lowered in (key.lower(), str(meta.get("name", "")).lower()):
            return key
    key = re.sub(r"[^a-z0-9]+", "_", lowered).strip("_") or "other"
    if key not in categories:
        execute("INSERT OR IGNORE INTO custom_categories(key,name,emoji) VALUES(?,?,?)", (key, raw.title(), "📦"))
    return key

def _create_product(name, price, category, delivery_type="manual", emoji="📦", description="", stock_lines=None):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO products(name,emoji,price,delivery_type,category,description,active) VALUES(?,?,?,?,?,?,1)",
            (name.strip(), (emoji or "📦").strip()[:8], int(price), delivery_type, category, description.strip()))
        conn.commit()
        pid = cur.lastrowid
    finally:
        conn.close()
    if delivery_type == "auto" or stock_lines:
        sf = _ensure_stock_file(pid, name)
        if stock_lines:
            _sm().add_stock(sf, stock_lines, product_id=pid)
            product = q1("SELECT * FROM products WHERE id=?", (pid,))
            if product:
                update_posts.sendUpdatePostRaw("new_stock", {"product": product, "old_stock": 0})
    return pid

def _parse_bulk_product_rows(text):
    rows = []
    reader = csv.reader(io.StringIO(text), delimiter="|")
    for raw in reader:
        if not raw or not "".join(raw).strip():
            continue
        if len(raw) == 1:
            raw = next(csv.reader([raw[0]]))
        cells = [c.strip() for c in raw]
        if cells and cells[0].lower() in ("name", "product", "product name"):
            continue
        rows.append(cells)
    return rows

def _admin_user_id():
    raw = os.environ.get("ADMIN_IDS", "")
    first = next((x.strip() for x in raw.split(",") if x.strip().isdigit()), "0")
    return int(first or 0)

def _generate_voucher_code(amount):
    return "CR" + str(int(amount)) + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))

def _broadcast_recipients():
    return q("""SELECT user_id, first_name, username FROM users
                WHERE approved=1 AND banned=0
                AND user_id NOT IN (
                    SELECT CAST(SUBSTR(key, 11) AS INTEGER) FROM bot_settings
                    WHERE key LIKE 'notif_off_%' AND value='1'
                )
                ORDER BY joined_at DESC""")

def _telegram_api(method, payload=None, files=None):
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN is not set")
    url = f"https://api.telegram.org/bot{token}/{method}"
    if files:
        boundary = "----GlobalProviderShopForm" + "".join(random.choices(string.ascii_letters + string.digits, k=16))
        body = io.BytesIO()
        for key, value in (payload or {}).items():
            body.write(f"--{boundary}\r\n".encode())
            body.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
            body.write(str(value).encode("utf-8"))
            body.write(b"\r\n")
        for key, fileinfo in files.items():
            filename, content, ctype = fileinfo
            body.write(f"--{boundary}\r\n".encode())
            body.write(f'Content-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'.encode())
            body.write(f"Content-Type: {ctype or 'application/octet-stream'}\r\n\r\n".encode())
            body.write(content)
            body.write(b"\r\n")
        body.write(f"--{boundary}--\r\n".encode())
        data = body.getvalue()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    else:
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _reseller_token_from_request():
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    return request.headers.get("X-Reseller-Token") or request.args.get("token")


def _api_auth():
    reseller, status = reseller_api.authenticate(
        _reseller_token_from_request(),
        ip=request.headers.get("X-Forwarded-For", request.remote_addr),
        user_agent=request.headers.get("User-Agent"),
    )
    if reseller:
        return reseller, None
    code = 429 if status.get("error") == "rate_limited" else 401
    if status.get("error") in {"token_disabled", "reseller_disabled"}:
        code = 403
    return None, (jsonify(status), code)


@app.route("/reseller/check-token", methods=["POST"])
def api_reseller_check_token():
    reseller, error = _api_auth()
    if error:
        return error
    return jsonify({"ok": True, "reseller": reseller_api.reseller_summary(reseller["reseller_id"])})


@app.route("/reseller/products")
def api_reseller_products():
    reseller, error = _api_auth()
    if error:
        return error
    products = reseller_api.reseller_products(reseller["reseller_id"], include_hidden=False)
    reseller_api.audit("api.products", "success", reseller["reseller_id"], {"count": len(products)}, request.remote_addr, request.headers.get("User-Agent"))
    return jsonify({"ok": True, "products": products})


@app.route("/reseller/balance")
def api_reseller_balance():
    reseller, error = _api_auth()
    if error:
        return error
    summary = reseller_api.reseller_summary(reseller["reseller_id"])
    reseller_api.audit("api.balance", "success", reseller["reseller_id"], {}, request.remote_addr, request.headers.get("User-Agent"))
    return jsonify({"ok": True, "balance": summary["balance"], "formatted_balance": fmt_inr(summary["balance"])})


@app.route("/reseller/orders")
def api_reseller_orders():
    reseller, error = _api_auth()
    if error:
        return error
    filter_name = request.args.get("filter", "30d")
    orders = reseller_api.recent_orders(reseller["reseller_id"], filter_name=filter_name)
    reseller_api.audit("api.orders", "success", reseller["reseller_id"], {"filter": filter_name, "count": len(orders)}, request.remote_addr, request.headers.get("User-Agent"))
    return jsonify({"ok": True, "filter": filter_name, "orders": orders})


@app.route("/reseller/purchase", methods=["POST"])
def api_reseller_purchase():
    reseller, error = _api_auth()
    if error:
        return error
    payload = request.get_json(silent=True) or request.form.to_dict()
    status, body = reseller_api.purchase(
        reseller["reseller_id"],
        int(payload.get("product_id") or 0),
        int(payload.get("quantity") or payload.get("qty") or 1),
        payload.get("buyer_info") or {},
    )
    return jsonify(body), status


@app.route("/reseller/disable-token", methods=["POST"])
def api_reseller_disable_token():
    reseller, error = _api_auth()
    if error:
        return error
    reseller_api.disable_token(reseller["reseller_id"])
    return jsonify({"ok": True, "status": "disabled"})


@app.route("/reseller/rotate-token", methods=["POST"])
def api_reseller_rotate_token():
    reseller, error = _api_auth()
    if error:
        return error
    token = reseller_api.rotate_token(reseller["reseller_id"], created_by=reseller["reseller_id"])
    return jsonify({"ok": True, "token": token, "warning": "Store this token now. It is not shown again."})


@app.route("/reseller/settings")
def api_reseller_settings():
    reseller, error = _api_auth()
    if error:
        return error
    return jsonify({"ok": True, "settings": {"base_url": reseller_api.public_base_url(), "reseller": reseller_api.reseller_summary(reseller["reseller_id"])}})


@app.route("/reseller/categories")
def api_reseller_categories():
    reseller, error = _api_auth()
    if error:
        return error
    return jsonify({"ok": True, "categories": reseller_api.categories_payload()})


# ══════════════════════════════════════════════════
# AUTH
# ══════════════════════════════════════════════════
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

# "/" is served by the public_site blueprint (the marketing website).
# The admin dashboard lives at /admin.

_LOGIN_FAILS = {}   # client-ip -> [fail_count, window_start]  (in-memory brute-force guard)

def _client_ip():
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() if fwd else (request.remote_addr or "")) or "?"

def _login_blocked(ip):
    rec = _LOGIN_FAILS.get(ip)
    if not rec:
        return False
    if time.time() - rec[1] > 900:        # 15-minute window
        _LOGIN_FAILS.pop(ip, None)
        return False
    return rec[0] >= 8                     # max 8 tries per window

@app.route("/admin/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        ip = _client_ip()
        if _login_blocked(ip):
            error = "Too many attempts. Try again in a few minutes."
        elif hmac.compare_digest(request.form.get("password", ""), ADMIN_SECRET):
            _LOGIN_FAILS.pop(ip, None)
            session["admin_logged_in"] = True
            session.permanent = True
            return redirect(url_for("dashboard"))
        else:
            rec = _LOGIN_FAILS.get(ip)
            if not rec or time.time() - rec[1] > 900:
                _LOGIN_FAILS[ip] = [1, time.time()]
            else:
                rec[0] += 1
            error = "Wrong password!"
    return render_template("login.html", error=error)

@app.route("/admin/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ── Suppliers: connect THIS bot to another provider's reseller API ──
@app.route("/admin/suppliers", methods=["GET", "POST"])
@login_required
def suppliers():
    if request.method == "POST":
        code = (request.form.get("conn_code") or "").strip()
        url, key = supplier_client.decode_conn(code)
        if not url:
            flash("Invalid connection code — paste the full conn_… code from your provider.", "error")
            return redirect(url_for("suppliers"))
        res = supplier_client.check(url, key)
        if not (isinstance(res, dict) and res.get("ok")):
            flash("Could not connect: %s" % ((res or {}).get("message") or (res or {}).get("error") or "validation failed"), "error")
            return redirect(url_for("suppliers"))
        try:
            name = (res.get("reseller") or {}).get("name") or ""
        except Exception:
            name = ""
        app_db.set_supplier_conn(url, key, name)
        flash("Connected to provider ✓", "success")
        return redirect(url_for("suppliers"))
    conn = app_db.get_supplier_conn()
    bal, prods, err = None, [], None
    if conn and conn.get("enabled"):
        b = supplier_client.balance(conn["url"], conn["key"])
        if isinstance(b, dict) and b.get("ok"):
            v = b.get("balance")
            bal = b.get("formatted_balance") or (("$%.2f" % v) if isinstance(v, (int, float)) else v)
        prods, praw = supplier_client.products(conn["url"], conn["key"])
        if not (isinstance(praw, dict) and praw.get("ok")):
            err = (praw.get("message") or praw.get("error")) if isinstance(praw, dict) else "Could not fetch products"
    # Products already imported from this provider (local products linked via the marker)
    # Provider currency + a per-product cost label for the tables (robust to odd field
    # names / string prices, so nothing silently shows blank or floors to ₹1).
    is_usd = supplier_client.is_usd_provider(conn["url"]) if conn else False
    def _cost_disp(pp):
        c, _f = supplier_client.cost_of(pp)
        if c is None:
            return None
        return ("$%.2f" % c) if is_usd else ("₹%d" % int(round(c)))
    for pp in (prods or []):
        pp["_cost_disp"] = _cost_disp(pp)
    imported = []
    sm = _sm()
    live_by_id = {str(pp.get("id")): pp for pp in (prods or []) if pp.get("id") is not None}
    for row in q("SELECT id, name, emoji, price, active, stock_file FROM products WHERE stock_file LIKE ? ORDER BY active DESC, name", ("supplier:%",)):
        rid = supplier_client.parse_ref(row["stock_file"])
        pp = live_by_id.get(str(rid)) if rid is not None else None
        their = _cost_disp(pp) if pp else None
        imported.append({"id": row["id"], "name": row["name"], "emoji": row["emoji"] or "📦",
                         "price": row["price"], "active": row["active"], "rid": rid,
                         "stock": sm.get_stock_count(row["stock_file"]), "their": their, "listed": pp is not None})
    return render_template("suppliers.html", conn=conn, balance=bal, products=prods, err=err,
                           imported=imported,
                           markup=app_db.get_setting("supplier_markup_pct", "20"))

@app.route("/admin/suppliers/toggle", methods=["POST"])
@login_required
def suppliers_toggle():
    conn = app_db.get_supplier_conn()
    if conn:
        new_state = not conn.get("enabled")
        app_db.set_supplier_enabled(new_state)
        flash("Provider connection %s." % ("enabled" if new_state else "disabled"), "success")
    return redirect(url_for("suppliers"))

@app.route("/admin/suppliers/disconnect", methods=["POST"])
@login_required
def suppliers_disconnect():
    app_db.clear_supplier_conn()
    flash("Disconnected from provider.", "success")
    return redirect(url_for("suppliers"))

@app.route("/admin/suppliers/import", methods=["POST"])
@login_required
def suppliers_import():
    conn = app_db.get_supplier_conn()
    if not conn or not conn.get("enabled"):
        flash("Connect and enable a provider first.", "error")
        return redirect(url_for("suppliers"))
    try:
        markup = max(0, int(float(request.form.get("markup_pct") or 0)))
    except Exception:
        markup = 0
    app_db.set_setting("supplier_markup_pct", str(markup))
    sel = set(request.form.getlist("sel"))
    if not sel:
        flash("Select at least one product to import (tick the boxes).", "error")
        return redirect(url_for("suppliers"))
    prods, praw = supplier_client.products(conn["url"], conn["key"])
    if not (isinstance(praw, dict) and praw.get("ok")):
        flash("Could not fetch products: %s" % ((praw or {}).get("message") or (praw or {}).get("error") or "error"), "error")
        return redirect(url_for("suppliers"))
    try:
        from helpers import current_usd_to_inr
        rate = float(current_usd_to_inr() or 90.0)
    except Exception:
        rate = 90.0
    is_usd = supplier_client.is_usd_provider(conn["url"])         # external panel → USD, own reseller API → INR
    created, updated = 0, 0
    for p in prods:
        rid = p.get("id")
        if rid is None or str(rid) not in sel:
            continue
        rid = str(rid).replace(":", "")
        cost, _fld = supplier_client.cost_of(p)                   # robust: many field names + string/currency parse
        cost = cost or 0.0
        cost_inr = (cost * rate) if is_usd else cost              # USD → INR; INR providers already correct
        price = supplier_client.markup_price(cost_inr, markup)    # sell = cost(INR) + markup %
        stk = p.get("stock")
        count = int(stk) if isinstance(stk, (int, float)) and stk >= 0 else 100
        sf = "supplier:%s:%d" % (rid, count)
        name = (str(p.get("name_en") or p.get("name") or p.get("name_ar") or "Product"))[:120]
        emoji = "📦"
        cat = str(p.get("category") or "other")
        desc = str(p.get("desc_en") or p.get("description") or "")
        row = q1("SELECT id FROM products WHERE stock_file LIKE ?", ("supplier:%s:%%" % rid,))
        if row:
            execute("UPDATE products SET name=?, emoji=?, price=?, category=?, delivery_type='auto', stock_file=?, active=1 WHERE id=?",
                    (name, emoji, price, cat, sf, row["id"]))
            updated += 1
        else:
            execute("INSERT INTO products(name,emoji,price,delivery_type,stock_file,category,description,active) VALUES(?,?,?,?,?,?,?,1)",
                    (name, emoji, price, "auto", sf, cat, desc))
            created += 1
    flash("Imported %d new, updated %d products from the provider (markup %d%%). They now sell &amp; auto-deliver." % (created, updated, markup), "success")
    return redirect(url_for("suppliers"))

@app.route("/admin/suppliers/sync", methods=["POST"])
@login_required
def suppliers_sync():
    """Re-pull the provider's LIVE stock and update every imported product's count."""
    conn = app_db.get_supplier_conn()
    if not conn or not conn.get("enabled"):
        flash("Connect and enable a provider first.", "error")
        return redirect(url_for("suppliers"))
    prods, praw = supplier_client.products(conn["url"], conn["key"])
    if not (isinstance(praw, dict) and praw.get("ok")):
        flash("Could not fetch live stock: %s" % ((praw or {}).get("message") or (praw or {}).get("error") or "error"), "error")
        return redirect(url_for("suppliers"))
    live = {}
    for p in prods:
        rid = p.get("id")
        if rid is None:
            continue
        is_manual = bool(p.get("is_manual")) or str(p.get("delivery_type")) == "manual"
        stk = p.get("stock")
        live[str(rid)] = 100 if is_manual else (int(stk) if isinstance(stk, (int, float)) and stk >= 0 else 0)
    updated = 0
    for row in q("SELECT id, stock_file FROM products WHERE stock_file LIKE ?", ("supplier:%",)):
        rid = supplier_client.parse_ref(row["stock_file"])
        if rid is None or str(rid) not in live:
            continue
        sf = "supplier:%s:%d" % (rid, live[str(rid)])
        if sf != row["stock_file"]:
            app_db.update_product_stock_file(row["id"], sf)
            updated += 1
    flash("Synced live stock from the provider — %d imported product(s) updated." % updated, "success")
    return redirect(url_for("suppliers"))

# ══════════════════════════════════════════════════
# DASHBOARD
# ══════════════════════════════════════════════════
@app.route("/admin")
@app.route("/admin/dashboard")
@login_required
def dashboard():
    stats = {
        "users":           qcount("SELECT COUNT(*) FROM users"),
        "approved_users":  qcount("SELECT COUNT(*) FROM users WHERE approved=1"),
        "banned_users":    qcount("SELECT COUNT(*) FROM users WHERE banned=1"),
        "wallet_balance":  qcount("SELECT COALESCE(SUM(credits),0) FROM users"),
        "products":        qcount("SELECT COUNT(*) FROM products"),
        "active_products": qcount("SELECT COUNT(*) FROM products WHERE active=1"),
        "orders":          qcount("SELECT COUNT(*) FROM orders"),
        "pending":         qcount("SELECT COUNT(*) FROM orders WHERE status='pending'"),
        "processing":      qcount("SELECT COUNT(*) FROM orders WHERE status='processing'"),
        "delivered":       qcount("SELECT COUNT(*) FROM orders WHERE status='delivered'"),
        "cancelled":       qcount("SELECT COUNT(*) FROM orders WHERE status='cancelled'"),
        "pay_pending":     qcount("SELECT COUNT(*) FROM payment_requests WHERE status='pending'"),
        "revenue":         qcount("SELECT COALESCE(SUM(credits_used),0) FROM orders WHERE status='delivered'"),
        "today_orders":    qcount("SELECT COUNT(*) FROM orders WHERE date(created_at)=date('now')"),
        "today_revenue":   qcount("SELECT COALESCE(SUM(credits_used),0) FROM orders WHERE status='delivered' AND date(created_at)=date('now')"),
        "auto_prods":      qcount("SELECT COUNT(*) FROM products WHERE delivery_type='auto'"),
        "manual_prods":    qcount("SELECT COUNT(*) FROM products WHERE delivery_type='manual'"),
        "resellers":       qcount("SELECT COUNT(*) FROM resellers WHERE approved=1"),
        "pending_resellers": qcount("SELECT COUNT(*) FROM resellers WHERE approved=0"),
        "chat_requests":   qcount("SELECT COUNT(*) FROM chat_requests WHERE status='pending'"),
        "product_requests": qcount("SELECT COUNT(*) FROM product_requests WHERE status='pending'"),
    }
    prods = q("SELECT * FROM products ORDER BY id")
    sm    = _sm()
    low_stock = []
    for p in prods:
        sf  = p.get("stock_file") or ""
        cnt = sm.get_stock_count(sf) if sf else 0
        if p["delivery_type"] == "auto" and cnt <= 3:
            low_stock.append({**p, "stock": cnt})

    recent_orders    = q("SELECT o.*, u.first_name, u.username FROM orders o LEFT JOIN users u ON u.user_id=o.user_id ORDER BY o.created_at DESC LIMIT 10")
    pending_payments = q("""SELECT pr.*, pr.amount_display AS amount, pr.txn_id AS utr,
                            u.first_name, u.username
                            FROM payment_requests pr
                            LEFT JOIN users u ON u.user_id=pr.user_id
                            WHERE pr.status='pending' ORDER BY pr.created_at DESC LIMIT 10""")
    recent_users = q("SELECT * FROM users ORDER BY joined_at DESC LIMIT 8")
    top_products = q("""SELECT product_name, SUM(quantity) AS qty, SUM(credits_used) AS revenue,
                        COUNT(*) AS orders
                        FROM orders
                        WHERE status='delivered'
                        GROUP BY product_name
                        ORDER BY revenue DESC
                        LIMIT 8""")
    stock_summary = {
        "out": len([p for p in low_stock if p.get("stock", 0) == 0]),
        "low": len([p for p in low_stock if 0 < p.get("stock", 0) <= 3]),
    }

    return render_template("dashboard.html", stats=stats, low_stock=low_stock,
                           recent_orders=recent_orders, pending_payments=pending_payments,
                           recent_users=recent_users, top_products=top_products,
                           stock_summary=stock_summary)

# ══════════════════════════════════════════════════
# SUBSCRIPTION (rental billing — exempt from the lock so it's always reachable)
# ══════════════════════════════════════════════════
@app.route("/admin/subscription")
@login_required
def subscription_page():
    lic = dict(license_client.status() or {})
    # Normalise: the cached verdict uses 'status'; vendor/standalone/pending use 'state'.
    lic.setdefault("status", lic.get("state", "unknown"))
    return render_template("subscription.html", lic=lic,
                           configured=license_client.configured())

@app.route("/admin/subscription/portal")
@login_required
def subscription_portal():
    # Mint a single-use magic link server-side and bounce straight into the portal.
    link = license_client.portal_link()
    if link:
        return redirect(link)
    flash("Could not open the billing portal right now — please try again.", "error")
    return redirect("/admin/subscription")

# ══════════════════════════════════════════════════
# PRODUCTS
# ══════════════════════════════════════════════════
@app.route("/admin/products")
@login_required
def products():
    sm    = _sm()
    search = request.args.get("q", "").strip()
    dtype = request.args.get("type", "").strip()
    cat_filter = request.args.get("category", "").strip()
    where = ["deleted_at IS NULL"]   # never show trashed products in the catalog list
    args = []
    if search:
        where.append("(LOWER(name) LIKE ? OR LOWER(description) LIKE ?)")
        needle = f"%{search.lower()}%"
        args.extend([needle, needle])
    if dtype:
        where.append("delivery_type=?")
        args.append(dtype)
    if cat_filter:
        where.append("category=?")
        args.append(cat_filter)
    sql = "SELECT * FROM products"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY active DESC, id DESC"
    prods = q(sql, tuple(args))
    cats  = _get_cats()
    result = []
    for p in prods:
        sf  = p.get("stock_file") or ""
        cnt = sm.get_stock_count(sf) if sf else 0
        result.append({**p, "stock": cnt})
    return render_template("products.html", products=result, categories=cats,
                           search=search, dtype=dtype, cat_filter=cat_filter,
                           bot_username=os.environ.get("BOT_USERNAME", "").strip().lstrip("@"))


_BRAND_ICONS_HTML = """
<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Brand Icons Preview</title>
<style>
 body{font-family:system-ui,Segoe UI,Arial,sans-serif;background:#0f1115;color:#e8eaed;margin:0;padding:24px}
 h1{font-size:20px;margin:0 0 4px} .sub{color:#9aa0a6;font-size:13px;margin-bottom:20px}
 a.back{color:#8ab4f8;text-decoration:none;font-size:14px} a.back:hover{text-decoration:underline}
 .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px;margin-top:18px}
 .card{background:#1b1e24;border:1px solid #2a2e36;border-radius:12px;padding:16px;text-align:center}
 .icon{height:48px;display:flex;align-items:center;justify-content:center;font-size:40px;margin-bottom:8px}
 .icon img{max-height:46px;max-width:46px;border-radius:8px}
 .label{font-weight:600;font-size:14px} .key{color:#9aa0a6;font-size:12px;margin-top:2px}
 .tag{display:inline-block;margin-top:8px;font-size:11px;padding:2px 8px;border-radius:10px}
 .tag.custom{background:#2d2a14;color:#f5c542} .tag.uni{background:#14241b;color:#5bd07f}
 .empty{color:#9aa0a6;background:#1b1e24;border:1px solid #2a2e36;border-radius:12px;padding:28px;text-align:center;margin-top:18px}
 .note{color:#9aa0a6;font-size:12px;margin-top:22px;line-height:1.5;max-width:760px}
</style></head><body>
 <a class="back" href="/admin/products">&larr; Products</a>
 <h1 style="margin-top:10px">🎨 Brand Icons Preview</h1>
 <div class="sub">Icons configured in the bot (Settings &rarr; Brand Icons). {{ rows|length }} set.</div>
 {% if rows %}
 <div class="grid">
  {% for r in rows %}
   <div class="card">
    <div class="icon">
     {% if r.kind == 'unicode' %}{{ r.emoji_id }}
     {% else %}{% set lg = product_logo(r.label or r.brand_key) %}
       {% if lg %}<img src="{{ lg }}" onerror="this.replaceWith('🏷')" alt="">{% else %}🏷{% endif %}
     {% endif %}
    </div>
    <div class="label">{{ r.label or r.brand_key }}</div>
    <div class="key">{{ r.brand_key }}</div>
    {% if r.kind == 'unicode' %}<span class="tag uni">emoji</span>
    {% else %}<span class="tag custom">Telegram logo</span>{% endif %}
   </div>
  {% endfor %}
 </div>
 {% else %}
 <div class="empty">No brand icons configured yet. Set them in the bot: <b>/admin &rarr; Settings &rarr; Brand Icons</b>.</div>
 {% endif %}
 <div class="note">Note: custom-emoji <b>logos</b> live inside Telegram and can't be rendered as web images, so
 those tiles show the closest brand logo (Clearbit) with a “Telegram logo” tag. Plain <b>emoji</b> overrides
 render exactly as shown.</div>
</body></html>
"""

@app.route("/admin/brand-icons")
@login_required
def brand_icons():
    try:
        rows = q("SELECT brand_key, emoji_id, label, COALESCE(kind,'custom') AS kind FROM brand_logos ORDER BY brand_key")
    except Exception:
        rows = []
    return render_template_string(_BRAND_ICONS_HTML, rows=rows)


@app.route("/admin/products/export.csv")
@login_required
def products_export():
    sm = _sm()
    rows = q("SELECT * FROM products ORDER BY id")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "emoji", "name", "price", "category", "delivery_type", "active", "stock", "description"])
    for p in rows:
        sf = p.get("stock_file") or ""
        writer.writerow([
            p.get("id"), p.get("emoji"), p.get("name"), p.get("price"), p.get("category"),
            p.get("delivery_type"), p.get("active"),
            sm.get_stock_count(sf) if sf else 0,
            p.get("description") or "",
        ])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=globalprovidershop-products.csv"})

@app.route("/admin/products/bulk", methods=["GET", "POST"])
@login_required
def products_bulk():
    categories = _get_cats()
    sample = "Netflix Premium 1 Month|199|ott|auto|🎬|Instant code delivery|CODE-1;CODE-2\nPrime Video 1 Month|99|ott|manual|📺|Manual delivery"
    result = None
    if request.method == "POST":
        text = request.form.get("bulk_text", "")
        upload = request.files.get("file")
        if upload and upload.filename:
            text += "\n" + upload.read().decode("utf-8", errors="ignore")
        created, skipped, errors = 0, 0, []
        for line_no, cells in enumerate(_parse_bulk_product_rows(text), start=1):
            try:
                name = cells[0].strip() if len(cells) > 0 else ""
                if not name:
                    skipped += 1
                    continue
                price = _parse_price(cells[1] if len(cells) > 1 else 0)
                category = _category_key(cells[2] if len(cells) > 2 else "other", categories)
                dtype = (cells[3] if len(cells) > 3 else "manual").strip().lower()
                dtype = "auto" if dtype in ("auto", "instant", "stock") else "manual"
                emoji = cells[4] if len(cells) > 4 and cells[4] else "📦"
                desc = cells[5] if len(cells) > 5 else ""
                stock_text = cells[6] if len(cells) > 6 else ""
                stock_lines = [x.strip() for x in re.split(r"[;\n]", stock_text) if x.strip()]
                if stock_lines:
                    dtype = "auto"
                _create_product(name, price, category, dtype, emoji, desc, stock_lines)
                created += 1
            except Exception as e:
                errors.append(f"Line {line_no}: {e}")
        result = {"created": created, "skipped": skipped, "errors": errors[:20]}
        flash(f"Bulk import complete: {created} products created, {skipped} skipped.", "success" if created else "error")
    return render_template("products_bulk.html", categories=categories, sample=sample, result=result)

@app.route("/admin/products/bulk-edit", methods=["GET", "POST"])
@login_required
def products_bulk_edit():
    cats = _get_cats()
    if request.method == "POST":
        ids = [int(x) for x in request.form.get("ids", "").split(",") if x.strip().isdigit()]
        updated = 0
        for pid in ids:
            name = request.form.get("name_%d" % pid, "").strip()
            if not name:
                continue
            price  = _parse_price(request.form.get("price_%d" % pid, "0"))
            emoji  = (request.form.get("emoji_%d" % pid, "📦").strip() or "📦")[:8]
            cat    = _category_key(request.form.get("category_%d" % pid, "other"), cats)
            dtype  = "auto" if request.form.get("delivery_%d" % pid, "manual").strip().lower() == "auto" else "manual"
            active = 1 if request.form.get("active_%d" % pid) else 0
            desc   = request.form.get("description_%d" % pid, "").strip()[:2000]
            try:
                execute("UPDATE products SET name=?,price=?,emoji=?,category=?,delivery_type=?,active=?,description=? WHERE id=?",
                        (name, price, emoji, cat, dtype, active, desc, pid))
                if dtype == "auto":
                    _ensure_stock_file(pid, name)
                updated += 1
            except Exception as e:
                flash("#%d: %s" % (pid, e), "error")
        flash("Bulk edit saved — %d product(s) updated." % updated, "success" if updated else "error")
        return redirect(url_for("products"))
    # GET — render the editable table for the selected ids
    ids = [int(x) for x in request.args.getlist("sel") if str(x).isdigit()]
    if not ids:
        flash("Select at least one product, then click Bulk Edit.", "error")
        return redirect(url_for("products"))
    placeholders = ",".join("?" * len(ids))
    prods = q("SELECT * FROM products WHERE id IN (%s) ORDER BY id DESC" % placeholders, tuple(ids))
    return render_template("products_bulk_edit.html", products=prods, categories=cats)

@app.route("/admin/products/quick", methods=["GET"])
@login_required
def products_quick():
    sm = _sm()
    allprods = q("SELECT id,name,emoji,price FROM products ORDER BY active DESC, name")
    pid = request.args.get("pid", "")
    product, stock = None, 0
    if pid.isdigit():
        product = q1("SELECT * FROM products WHERE id=?", (int(pid),))
        if product:
            sf = product.get("stock_file") or ""
            stock = sm.get_stock_count(sf) if sf else 0
    return render_template("products_quick.html", products=allprods, product=product, stock=stock)

@app.route("/admin/products/quick/save", methods=["POST"])
@login_required
def products_quick_save():
    pid = request.form.get("pid", "")
    if not pid.isdigit():
        return redirect(url_for("products_quick"))
    pid = int(pid)
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if not p:
        flash("Product not found.", "error"); return redirect(url_for("products_quick"))
    price = _parse_price(request.form.get("price", p.get("price", 0)))
    desc  = request.form.get("description", "").strip()
    old_price = int(p.get("price", 0))
    execute("UPDATE products SET price=?, description=? WHERE id=?", (price, desc, pid))
    if price != old_price:
        up = q1("SELECT * FROM products WHERE id=?", (pid,))
        if up:
            update_posts.sendUpdatePostRaw("price_update", {"product": up, "old_price": old_price})
    flash("Updated '%s' — price & description saved." % p["name"], "success")
    return redirect(url_for("products_quick", pid=pid))

@app.route("/admin/products/quick/stock", methods=["POST"])
@login_required
def products_quick_stock():
    sm = _sm()
    pid = request.form.get("pid", "")
    if not pid.isdigit():
        return redirect(url_for("products_quick"))
    pid = int(pid)
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if not p:
        flash("Product not found.", "error"); return redirect(url_for("products_quick"))
    sf = _ensure_stock_file(pid, p.get("name") or "product")
    text = request.form.get("keys", "")
    upload = request.files.get("file")
    if upload and upload.filename:
        text += "\n" + upload.read().decode("utf-8", errors="ignore")
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if lines:
        old_stock = sm.get_stock_count(sf)
        added, dupes = sm.add_stock(sf, lines, product_id=pid)
        if added:
            update_posts.sendUpdatePostRaw("new_stock", {"product": {**p, "stock_file": sf}, "old_stock": old_stock})
        flash("Added %d keys, %d duplicates skipped." % (added, dupes), "success")
    else:
        flash("No keys provided.", "error")
    return redirect(url_for("products_quick", pid=pid))

@app.route("/admin/products/bulk-delete", methods=["POST"])
@login_required
def products_bulk_delete():
    ids = [int(x) for x in request.form.getlist("sel") if str(x).isdigit()]
    deleted = 0
    for pid in ids:
        try:
            app_db.delete_product(pid)
            deleted += 1
        except Exception as e:
            flash("#%d: %s" % (pid, e), "error")
    flash("Moved %d product(s) to Trash — recover within 6 months." % deleted, "success" if deleted else "error")
    return redirect(url_for("products"))

@app.route("/admin/products/bulk-delivery", methods=["POST"])
@login_required
def products_bulk_delivery():
    ids = [int(x) for x in request.form.getlist("sel") if str(x).isdigit()]
    dtype = "auto" if request.form.get("dtype") == "auto" else "manual"
    changed = 0
    for pid in ids:
        try:
            if dtype == "auto":
                p = q1("SELECT stock_file FROM products WHERE id=?", (pid,))
                if p and str(p.get("stock_file") or "").startswith("supplier:"):
                    execute("UPDATE products SET delivery_type='auto' WHERE id=?", (pid,))  # keep supplier link
                else:
                    _ensure_stock_file(pid)   # creates a stock file + sets delivery_type='auto'
            else:
                execute("UPDATE products SET delivery_type='manual' WHERE id=?", (pid,))
            changed += 1
        except Exception as e:
            flash("#%d: %s" % (pid, e), "error")
    flash("Set %d product(s) to %s delivery." % (changed, dtype.title()), "success" if changed else "error")
    return redirect(url_for("products"))

@app.route("/admin/products/bulk-prices", methods=["POST"])
@login_required
def products_bulk_prices():
    text = request.form.get("price_updates", "")
    updated, errors = 0, []
    for line_no, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"[|,]", line, maxsplit=1)]
        if len(parts) != 2:
            errors.append(f"Line {line_no}: use product id/name | price")
            continue
        lookup, price = parts[0], _parse_price(parts[1], None)
        if price is None:
            errors.append(f"Line {line_no}: invalid price")
            continue
        product = q1("SELECT * FROM products WHERE id=?" if lookup.isdigit() else "SELECT * FROM products WHERE LOWER(name)=LOWER(?)", (int(lookup),) if lookup.isdigit() else (lookup,))
        old_price = int(product.get("price", 0)) if product else None
        if lookup.isdigit():
            ok = execute("UPDATE products SET price=? WHERE id=?", (price, int(lookup)))
        else:
            ok = execute("UPDATE products SET price=? WHERE LOWER(name)=LOWER(?)", (price, lookup))
        if ok:
            updated += 1
            if product and old_price != price:
                product = {**product, "price": price}
                update_posts.sendUpdatePostRaw("price_update", {"product": product, "old_price": old_price})
    if errors:
        flash("; ".join(errors[:4]), "error")
    flash(f"Updated {updated} product prices.", "success")
    return redirect(url_for("products"))

@app.route("/admin/stock", methods=["GET", "POST"])
@login_required
def stock_center():
    sm = _sm()
    products_raw = q("SELECT * FROM products ORDER BY active DESC, name")
    products_with_stock = []
    for p in products_raw:
        sf = p.get("stock_file") or ""
        products_with_stock.append({**p, "stock": sm.get_stock_count(sf) if sf else 0})
    if request.method == "POST":
        mode = request.form.get("mode", "single")
        added_total, dupes_total = 0, 0
        if mode == "single":
            pid = int(request.form.get("product_id", "0") or 0)
            p = q1("SELECT * FROM products WHERE id=?", (pid,))
            lines = [x.strip() for x in request.form.get("keys", "").splitlines() if x.strip()]
            if p and lines:
                sf = _ensure_stock_file(pid, p.get("name"))
                old_stock = sm.get_stock_count(sf)
                added, dupes = sm.add_stock(sf, lines, product_id=pid)
                added_total += added; dupes_total += dupes
                if added:
                    update_posts.sendUpdatePostRaw("new_stock", {"product": {**p, "stock_file": sf}, "old_stock": old_stock})
        else:
            current = None
            buckets = {}
            lookup_by_name = {str(p["name"]).strip().lower(): p for p in products_raw}
            lookup_by_id = {str(p["id"]): p for p in products_raw}
            for raw in request.form.get("bulk_keys", "").splitlines():
                line = raw.strip()
                if not line:
                    continue
                header = None
                if line.startswith("#"):
                    header = lookup_by_id.get(line[1:].strip())
                elif line.endswith(":"):
                    header = lookup_by_name.get(line[:-1].strip().lower())
                if header:
                    current = header
                    buckets.setdefault(current["id"], [])
                    continue
                if current:
                    buckets.setdefault(current["id"], []).append(line)
            for pid, lines in buckets.items():
                p = lookup_by_id.get(str(pid))
                if not p or not lines:
                    continue
                sf = _ensure_stock_file(pid, p.get("name"))
                old_stock = sm.get_stock_count(sf)
                added, dupes = sm.add_stock(sf, lines, product_id=pid)
                added_total += added; dupes_total += dupes
                if added:
                    update_posts.sendUpdatePostRaw("new_stock", {"product": {**p, "stock_file": sf}, "old_stock": old_stock})
        flash(f"Stock updated: {added_total} keys added, {dupes_total} duplicates skipped.", "success")
        return redirect(url_for("stock_center"))
    return render_template("stock_center.html", products=products_with_stock)

@app.route("/admin/products/<int:pid>")
@login_required
def product_detail(pid):
    sm   = _sm()
    p    = q1("SELECT * FROM products WHERE id=?", (pid,))
    if not p: return redirect(url_for("products"))
    sf   = p.get("stock_file") or ""
    page = int(request.args.get("page", 0))
    items, total = sm.get_stock_items(sf, page, 50) if sf else ([], 0)
    cats = _get_cats()
    return render_template("product_detail.html", product=p, stock_items=items,
                           stock_total=total, categories=cats, page=page,
                           total_pages=max(1, (total + 49) // 50))

def _bump_prod_img_ver():
    try:
        app_db.set_setting("prod_img_ver", str(int(app_db.get_setting("prod_img_ver", "0") or "0") + 1))
    except Exception:
        app_db.set_setting("prod_img_ver", "1")

def _save_product_image(pid, f):
    """Store an admin-uploaded product image. Persists in the DB (survives redeploys,
    served to the website + Mini App) AND writes a file on the volume so the bot can
    send it as a product photo (user_panel uses products.image_file)."""
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in _MIME:
        ext = ".png"
    data = f.read()
    if not data:
        return
    app_db.set_asset("prod_img_%d" % pid, _MIME.get(ext, "image/png"), data)
    updir = os.path.join(BASE_DIR, "data", "uploads")
    os.makedirs(updir, exist_ok=True)
    # drop any previous file with a different extension for this product
    for e in _MIME:
        if e != ext:
            old = os.path.join(updir, "prod_%d%s" % (pid, e))
            if os.path.exists(old):
                try: os.remove(old)
                except Exception: pass
    rel = "data/uploads/prod_%d%s" % (pid, ext)
    with open(os.path.join(BASE_DIR, rel), "wb") as out:
        out.write(data)
    app_db.update_product_image(pid, rel)
    _bump_prod_img_ver()

def _remove_product_image(pid):
    app_db.delete_asset("prod_img_%d" % pid)
    row = q1("SELECT image_file FROM products WHERE id=?", (pid,))
    if row and row.get("image_file"):
        fp = os.path.join(BASE_DIR, row["image_file"])
        if os.path.exists(fp):
            try: os.remove(fp)
            except Exception: pass
    app_db.update_product_image(pid, None)
    _bump_prod_img_ver()

@app.route("/admin/products/<int:pid>/edit", methods=["POST"])
@login_required
def product_edit(pid):
    old_product = q1("SELECT * FROM products WHERE id=?", (pid,))
    name  = request.form.get("name", "").strip()
    price = request.form.get("price", "0")
    emoji = request.form.get("emoji", "📦").strip()
    cat   = request.form.get("category", "other")
    dtype = request.form.get("delivery_type", "manual")
    desc  = request.form.get("description", "").strip()
    try:
        execute(
            "UPDATE products SET name=?,price=?,emoji=?,category=?,delivery_type=?,description=? WHERE id=?",
            (name, int(price), emoji, cat, dtype, desc, pid))
        # If switching to auto, create stock file path
        if dtype == "auto":
            _ensure_stock_file(pid, name)
        # Product image: upload a new one, or remove the existing one.
        if request.form.get("remove_image"):
            _remove_product_image(pid)
        else:
            _f = request.files.get("image")
            if _f and _f.filename:
                _save_product_image(pid, _f)
        old_price = int(old_product.get("price", 0)) if old_product else None
        new_price = int(price)
        if old_price is not None and old_price != new_price:
            updated_product = q1("SELECT * FROM products WHERE id=?", (pid,))
            if updated_product:
                update_posts.sendUpdatePostRaw("price_update", {"product": updated_product, "old_price": old_price})
        flash(f"Product '{name}' updated.", "success")
    except Exception as e:
        flash(f"Error: {e}", "error")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/<int:pid>/delete", methods=["POST"])
@login_required
def product_delete(pid):
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if p:
        app_db.delete_product(pid)
        flash(f"Product '{p['name']}' moved to Trash — recover within 6 months.", "success")
    return redirect(url_for("products"))

@app.route("/admin/products/trash")
@login_required
def products_trash():
    try: app_db.purge_old_trash(6)   # lazy auto-purge of trash older than 6 months
    except Exception: pass
    items = app_db.get_trashed_products()
    return render_template("products_trash.html", products=items)

@app.route("/admin/products/<int:pid>/restore", methods=["POST"])
@login_required
def product_restore(pid):
    p = q1("SELECT name FROM products WHERE id=? AND deleted_at IS NOT NULL", (pid,))
    if p:
        app_db.restore_product(pid)
        flash(f"Restored '{p['name']}' to the catalog (active).", "success")
    return redirect(url_for("products_trash"))

@app.route("/admin/products/<int:pid>/purge", methods=["POST"])
@login_required
def product_purge(pid):
    p = q1("SELECT name FROM products WHERE id=? AND deleted_at IS NOT NULL", (pid,))
    if p:
        app_db.purge_product(pid)
        flash(f"Permanently deleted '{p['name']}'.", "success")
    return redirect(url_for("products_trash"))

@app.route("/admin/products/<int:pid>/stock/add", methods=["POST"])
@login_required
def stock_add(pid):
    sm    = _sm()
    p     = q1("SELECT * FROM products WHERE id=?", (pid,))
    sf    = _ensure_stock_file(pid, p.get("name") if p else "product")
    text  = request.form.get("keys", "")
    lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
    if lines:
        old_stock = sm.get_stock_count(sf)
        added, dupes = sm.add_stock(sf, lines, product_id=pid)
        if added and p:
            update_posts.sendUpdatePostRaw("new_stock", {"product": {**p, "stock_file": sf}, "old_stock": old_stock})
        flash(f"Added {added} keys. {dupes} duplicates skipped.", "success")
    else:
        flash("No keys provided.", "error")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/<int:pid>/stock/upload", methods=["POST"])
@login_required
def stock_upload(pid):
    sm = _sm()
    if "file" not in request.files:
        flash("No file selected.", "error")
        return redirect(url_for("product_detail", pid=pid))
    f  = request.files["file"]
    if not f.filename.endswith(".txt"):
        flash("Only .txt files allowed.", "error")
        return redirect(url_for("product_detail", pid=pid))
    p  = q1("SELECT * FROM products WHERE id=?", (pid,))
    sf = _ensure_stock_file(pid, p.get("name") if p else "product")
    raw   = f.read().decode("utf-8", errors="ignore")
    lines = [l.strip() for l in raw.split("\n") if l.strip()]
    old_stock = sm.get_stock_count(sf)
    added, dupes = sm.add_stock(sf, lines, product_id=pid)
    if added and p:
        update_posts.sendUpdatePostRaw("new_stock", {"product": {**p, "stock_file": sf}, "old_stock": old_stock})
    flash(f"Uploaded! Added {added} keys, {dupes} duplicates skipped.", "success")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/<int:pid>/stock/delete/<int:idx>", methods=["POST"])
@login_required
def stock_delete_item(pid, idx):
    sm = _sm()
    p  = q1("SELECT * FROM products WHERE id=?", (pid,))
    sf = p.get("stock_file") if p else None
    if sf: sm.delete_stock_by_index(sf, idx)
    flash("Key deleted.", "success")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/<int:pid>/stock/clear", methods=["POST"])
@login_required
def stock_clear(pid):
    sm  = _sm()
    p   = q1("SELECT * FROM products WHERE id=?", (pid,))
    sf  = p.get("stock_file") if p else None
    cnt = sm.clear_all_stock(sf) if sf else 0
    flash(f"Cleared {cnt} stock keys.", "success")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/add", methods=["POST"])
@login_required
def product_add():
    name  = request.form.get("name", "").strip()
    price = _parse_price(request.form.get("price", "0"))
    emoji = request.form.get("emoji", "📦").strip()
    cat   = request.form.get("category", "other")
    dtype = request.form.get("delivery_type", "manual")
    desc  = request.form.get("description", "").strip()
    if not name:
        flash("Product name required.", "error")
        return redirect(url_for("products"))
    pid = _create_product(name, price, cat, dtype, emoji, desc)
    flash(f"Product '{name}' added!", "success")
    return redirect(url_for("product_detail", pid=pid))

@app.route("/admin/products/<int:pid>/toggle", methods=["POST"])
@login_required
def product_toggle(pid):
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if p:
        new_state = 0 if p.get("active") else 1
        execute("UPDATE products SET active=? WHERE id=?", (new_state, pid))
        flash(f"Product {'shown' if new_state else 'hidden'}: {p.get('name')}", "success")
    return redirect(request.referrer or url_for("products"))

# ══════════════════════════════════════════════════
# ORDERS
# ══════════════════════════════════════════════════
@app.route("/admin/orders")
@login_required
def orders():
    status = request.args.get("status", "all")
    search = request.args.get("q", "").strip()
    where = []
    args = []
    if status != "all":
        where.append("o.status=?")
        args.append(status)
    if search:
        where.append("(LOWER(o.product_name) LIKE ? OR LOWER(u.first_name) LIKE ? OR LOWER(u.username) LIKE ? OR CAST(o.id AS TEXT)=?)")
        needle = f"%{search.lower()}%"
        args.extend([needle, needle, needle, search])
    sql = "SELECT o.*, u.first_name, u.username FROM orders o LEFT JOIN users u ON u.user_id=o.user_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY o.created_at DESC LIMIT 200"
    order_list = q(sql, tuple(args))
    counts = {
        "all": qcount("SELECT COUNT(*) FROM orders"),
        "pending": qcount("SELECT COUNT(*) FROM orders WHERE status='pending'"),
        "delivered": qcount("SELECT COUNT(*) FROM orders WHERE status='delivered'"),
        "cancelled": qcount("SELECT COUNT(*) FROM orders WHERE status='cancelled'"),
    }
    return render_template("orders.html", orders=order_list, status=status,
                           search=search, counts=counts)

@app.route("/admin/orders/<int:oid>")
@login_required
def order_detail(oid):
    o = q1("SELECT o.*, u.first_name, u.username FROM orders o LEFT JOIN users u ON u.user_id=o.user_id WHERE o.id=?", (oid,))
    if not o: return redirect(url_for("orders"))
    return render_template("order_detail.html", order=o)

@app.route("/admin/orders/<int:oid>/deliver", methods=["POST"])
@login_required
def order_deliver(oid):
    keys = request.form.get("delivery_data", "").strip()
    o    = q1("SELECT * FROM orders WHERE id=?", (oid,))
    if o:
        qty = o.get("quantity", 1)
        execute("UPDATE orders SET status='delivered', delivery_data=?, delivered_qty=? WHERE id=?",
                (keys, qty, oid))
        flash(f"Order #{oid} delivered.", "success")
    return redirect(url_for("order_detail", oid=oid))

@app.route("/admin/orders/<int:oid>/cancel", methods=["POST"])
@login_required
def order_cancel(oid):
    execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
    flash(f"Order #{oid} cancelled.", "success")
    return redirect(url_for("orders"))

# ══════════════════════════════════════════════════
# PAYMENTS
# ══════════════════════════════════════════════════
@app.route("/admin/payments")
@login_required
def payments():
    status = request.args.get("status", "pending")
    search = request.args.get("q", "").strip()
    where = []
    args = []
    if status != "all":
        where.append("pr.status=?")
        args.append(status)
    if search:
        where.append("(LOWER(u.first_name) LIKE ? OR LOWER(u.username) LIKE ? OR LOWER(pr.txn_id) LIKE ? OR CAST(pr.id AS TEXT)=?)")
        needle = f"%{search.lower()}%"
        args.extend([needle, needle, needle, search])
    sql = """SELECT pr.*, pr.amount_display AS amount, pr.txn_id AS utr,
             u.first_name, u.username, pm.display_name AS method_name
             FROM payment_requests pr
             LEFT JOIN users u ON u.user_id=pr.user_id
             LEFT JOIN payment_methods pm ON pm.id=pr.method_id"""
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY pr.created_at DESC LIMIT 200"
    pay_list = q(sql, tuple(args))
    counts = {
        "pending": qcount("SELECT COUNT(*) FROM payment_requests WHERE status='pending'"),
        "approved": qcount("SELECT COUNT(*) FROM payment_requests WHERE status='approved'"),
        "rejected": qcount("SELECT COUNT(*) FROM payment_requests WHERE status='rejected'"),
        "all": qcount("SELECT COUNT(*) FROM payment_requests"),
    }
    return render_template("payments.html", payments=pay_list, status=status,
                           search=search, counts=counts)

@app.route("/admin/payments/<int:rid>/approve", methods=["POST"])
@login_required
def payment_approve(rid):
    pr = q1("SELECT * FROM payment_requests WHERE id=?", (rid,))
    if pr and pr["status"] == "pending":
        if (pr.get("purpose") or "wallet") != "wallet":
            # Direct PRODUCT (pay-now) payments must be approved from the bot's /admin
            # so the product is actually delivered — crediting the wallet here is wrong.
            flash(f"Payment #{rid} is a direct product payment — approve it from the bot (/admin) so the product gets delivered. Not changed here.", "error")
            return redirect(url_for("payments"))
        execute("UPDATE payment_requests SET status='approved', handled_at=datetime('now') WHERE id=?", (rid,))
        # Add wallet credits to user
        uid     = pr["user_id"]
        credits = pr["amount_credits"]
        execute("UPDATE users SET credits=credits+? WHERE user_id=?", (credits, uid))
        flash(f"Payment #{rid} approved. +{credits} credits added to user #{uid}.", "success")
    else:
        flash("Payment not found or already processed.", "error")
    return redirect(url_for("payments"))

@app.route("/admin/payments/<int:rid>/reject", methods=["POST"])
@login_required
def payment_reject(rid):
    execute("UPDATE payment_requests SET status='rejected', handled_at=datetime('now') WHERE id=?", (rid,))
    flash(f"Payment #{rid} rejected.", "success")
    return redirect(url_for("payments"))

@app.route("/admin/payment-methods")
@login_required
def payment_methods():
    methods = q("SELECT * FROM payment_methods ORDER BY active DESC, sort_order, id")
    return render_template("payment_methods.html", methods=methods)

@app.route("/admin/payment-methods/add", methods=["POST"])
@login_required
def payment_method_add():
    method_type = request.form.get("method_type", "upi").strip()
    display_name = request.form.get("display_name", "").strip()
    value = request.form.get("value", "").strip()
    extra_note = request.form.get("extra_note", "").strip()
    sort_order = int(request.form.get("sort_order", "0") or 0)
    if display_name and value:
        execute("""INSERT INTO payment_methods(method_type,display_name,value,extra_note,sort_order,active)
                   VALUES(?,?,?,?,?,1)""", (method_type, display_name, value, extra_note, sort_order))
        flash(f"Payment method '{display_name}' added.", "success")
    else:
        flash("Payment name and value are required.", "error")
    return redirect(url_for("payment_methods"))

@app.route("/admin/payment-methods/<int:mid>/update", methods=["POST"])
@login_required
def payment_method_update(mid):
    action = request.form.get("action", "save")
    if action == "delete":
        execute("DELETE FROM payment_methods WHERE id=?", (mid,))
        flash("Payment method deleted.", "success")
    elif action == "toggle":
        execute("UPDATE payment_methods SET active=1-active WHERE id=?", (mid,))
        flash("Payment method status changed.", "success")
    else:
        execute("""UPDATE payment_methods SET method_type=?, display_name=?, value=?,
                   extra_note=?, sort_order=? WHERE id=?""",
                (request.form.get("method_type", "upi").strip(),
                 request.form.get("display_name", "").strip(),
                 request.form.get("value", "").strip(),
                 request.form.get("extra_note", "").strip(),
                 int(request.form.get("sort_order", "0") or 0), mid))
        # Optional QR/image upload — saved under images/ (same convention the bot uses),
        # stored as a relative path so both the bot and the Mini App resolve it.
        f = request.files.get("qr")
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                ext = ".jpg"
            rel = "data/uploads/pm_%d_qr%s" % (mid, ext)
            os.makedirs(os.path.join(BASE_DIR, "data", "uploads"), exist_ok=True)
            f.save(os.path.join(BASE_DIR, rel))
            app_db.set_payment_method_qr(mid, rel)
            flash("QR image uploaded.", "success")
        else:
            flash("Payment method updated.", "success")
    return redirect(url_for("payment_methods"))

# ══════════════════════════════════════════════════
# BRANDING (Mini App theme + logo)
# ══════════════════════════════════════════════════
_BRAND_KEYS = ["brand_name", "brand_tagline", "brand_hero_title", "brand_hero_sub",
               "brand_accent", "brand_accent2", "brand_support"]
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".svg": "image/svg+xml"}

@app.route("/admin/branding", methods=["GET", "POST"])
@login_required
def branding():
    if request.method == "POST":
        for k in _BRAND_KEYS:
            app_db.set_setting(k, request.form.get(k, "").strip())
        f = request.files.get("logo")
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            data = f.read()
            if data:
                # Persist IN the DB (survives redeploys) — not the ephemeral filesystem.
                app_db.set_asset("brand_logo", _MIME.get(ext, "image/png"), data)
                app_db.set_setting("brand_logo", "db")
                try:
                    app_db.set_setting("brand_logo_v", str(int(app_db.get_setting("brand_logo_v", "1") or "1") + 1))
                except Exception:
                    app_db.set_setting("brand_logo_v", "2")
        # Website logo (public site header/footer + OG image). Separate from the Mini
        # App logo; the website falls back to the Mini App logo if this is unset.
        sf = request.files.get("site_logo")
        if sf and sf.filename:
            ext = os.path.splitext(sf.filename)[1].lower()
            data = sf.read()
            if data:
                app_db.set_asset("site_logo", _MIME.get(ext, "image/png"), data)
                app_db.set_setting("site_logo", "db")
                try:
                    app_db.set_setting("site_logo_v", str(int(app_db.get_setting("site_logo_v", "1") or "1") + 1))
                except Exception:
                    app_db.set_setting("site_logo_v", "2")
        flash("Branding saved. Reopen the Mini App / refresh the website to see changes.", "success")
        return redirect(url_for("branding"))
    v = {k: (app_db.get_setting(k, "") or "") for k in _BRAND_KEYS}
    v["has_logo"] = bool(app_db.get_setting("brand_logo"))
    v["logo_v"] = app_db.get_setting("brand_logo_v", "1")
    v["has_site_logo"] = bool(app_db.get_setting("site_logo"))
    v["site_logo_v"] = app_db.get_setting("site_logo_v", "1")
    return render_template("branding.html", v=v)

# ══════════════════════════════════════════════════
# USERS
# ══════════════════════════════════════════════════
@app.route("/admin/users")
@login_required
def users():
    search = request.args.get("q", "").strip()
    role = request.args.get("role", "all").strip()
    where = []
    args = []
    if search:
        where.append("(LOWER(u.first_name) LIKE ? OR LOWER(u.username) LIKE ? OR CAST(u.user_id AS TEXT)=?)")
        needle = f"%{search.lower()}%"
        args.extend([needle, needle, search])
    if role == "banned":
        where.append("u.banned=1")
    elif role == "reseller":
        where.append("r.approved=1")
    elif role == "moderator":
        where.append("m.user_id IS NOT NULL")
    sql = """SELECT u.*, r.approved AS reseller_approved, m.user_id AS moderator_id,
             (SELECT COUNT(*) FROM orders WHERE user_id=u.user_id) AS order_count,
             (SELECT COALESCE(SUM(credits_used),0) FROM orders WHERE user_id=u.user_id AND status='delivered') AS spent
             FROM users u
             LEFT JOIN resellers r ON r.user_id=u.user_id
             LEFT JOIN moderators m ON m.user_id=u.user_id"""
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY u.joined_at DESC LIMIT 250"
    user_list = q(sql, tuple(args))
    for u in user_list:
        if u.get("moderator_id"):
            u["role"] = "moderator"
        elif u.get("reseller_approved"):
            u["role"] = "reseller"
        else:
            u["role"] = "user"
    counts = {
        "all": qcount("SELECT COUNT(*) FROM users"),
        "reseller": qcount("SELECT COUNT(*) FROM resellers WHERE approved=1"),
        "moderator": qcount("SELECT COUNT(*) FROM moderators"),
        "banned": qcount("SELECT COUNT(*) FROM users WHERE banned=1"),
    }
    return render_template("users.html", users=user_list, search=search,
                           role=role, counts=counts)

@app.route("/admin/users/<int:uid>")
@login_required
def user_detail(uid):
    u = q1("SELECT * FROM users WHERE user_id=?", (uid,))
    if not u: return redirect(url_for("users"))
    user_orders   = q("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 20", (uid,))
    user_payments = q("SELECT * FROM payment_requests WHERE user_id=? ORDER BY created_at DESC LIMIT 10", (uid,))
    return render_template("user_detail.html", user=u, orders=user_orders, payments=user_payments)

@app.route("/admin/users/<int:uid>/credits", methods=["POST"])
@login_required
def user_credits(uid):
    action = request.form.get("action", "add")
    amount = int(request.form.get("amount", "0") or 0)
    reason = request.form.get("reason", "Web admin").strip()
    u      = q1("SELECT * FROM users WHERE user_id=?", (uid,))
    if u and amount > 0:
        if action == "add":
            execute("UPDATE users SET credits=credits+? WHERE user_id=?", (amount, uid))
            flash(f"+{amount} credits added to {u.get('first_name','User')}.", "success")
        else:
            execute("UPDATE users SET credits=MAX(0, credits-?) WHERE user_id=?", (amount, uid))
            flash(f"-{amount} credits deducted from {u.get('first_name','User')}.", "success")
    return redirect(url_for("user_detail", uid=uid))

@app.route("/admin/users/<int:uid>/ban", methods=["POST"])
@login_required
def user_ban(uid):
    action = request.form.get("action", "ban")
    val    = 1 if action == "ban" else 0
    execute("UPDATE users SET banned=? WHERE user_id=?", (val, uid))
    flash(f"User #{uid} {'banned' if val else 'unbanned'}.", "success")
    return redirect(url_for("user_detail", uid=uid))

@app.route("/admin/resellers")
@login_required
def resellers():
    rows = q("""SELECT r.*, u.first_name, u.username, u.credits
                FROM resellers r LEFT JOIN users u ON u.user_id=r.user_id
                ORDER BY r.approved ASC, r.applied_at DESC""")
    for row in rows:
        row["api"] = reseller_api.reseller_summary(row["user_id"]) if row.get("approved") else None
    return render_template("resellers.html", resellers=rows)

@app.route("/admin/resellers/<int:uid>/update", methods=["POST"])
@login_required
def reseller_update(uid):
    action = request.form.get("action", "approve")
    if action == "approve":
        discount = int(request.form.get("discount_pct", "20") or 20)
        execute("INSERT OR IGNORE INTO resellers(user_id,approved,discount_pct) VALUES(?,0,?)", (uid, discount))
        execute("""UPDATE resellers SET approved=1, approved_at=datetime('now'),
                   approved_by=?, discount_pct=? WHERE user_id=?""", (_admin_user_id(), discount, uid))
        flash(f"Reseller #{uid} approved.", "success")
    elif action in ("reject", "remove"):
        execute("DELETE FROM resellers WHERE user_id=?", (uid,))
        flash(f"Reseller #{uid} removed.", "success")
    else:
        execute("UPDATE resellers SET discount_pct=? WHERE user_id=?", (int(request.form.get("discount_pct", "20") or 20), uid))
        flash("Reseller discount updated.", "success")
    return redirect(url_for("resellers"))


@app.route("/admin/resellers/<int:uid>")
@login_required
def reseller_detail(uid):
    reseller_api.ensure_schema()
    reseller = q1("""SELECT r.*, u.first_name, u.username, u.credits, u.banned
                     FROM resellers r LEFT JOIN users u ON u.user_id=r.user_id
                     WHERE r.user_id=?""", (uid,))
    if not reseller:
        flash("Reseller not found.", "error")
        return redirect(url_for("resellers"))
    products = reseller_api.reseller_products(uid, include_hidden=True)
    summary = reseller_api.reseller_summary(uid)
    token = reseller_api.token_status(uid)
    orders = reseller_api.recent_orders(uid, request.args.get("filter", "30d"), 50)
    logs = q("SELECT * FROM audit_logs WHERE actor_type='reseller' AND actor_id=? ORDER BY created_at DESC LIMIT 50", (str(uid),))
    return render_template("reseller_detail.html", reseller=reseller, products=products,
                           summary=summary, token=token, orders=orders, logs=logs,
                           base_url=reseller_api.public_base_url())


@app.route("/admin/resellers/<int:uid>/balance", methods=["POST"])
@login_required
def reseller_balance_update(uid):
    amount = _parse_price(request.form.get("amount"))
    action = request.form.get("action", "add")
    if amount <= 0:
        flash("Enter a valid balance amount.", "error")
    elif action == "set":
        current = int(qval("SELECT credits FROM users WHERE user_id=?", (uid,)) or 0)
        execute("UPDATE users SET credits=? WHERE user_id=?", (amount, uid))
        execute("INSERT INTO reseller_balance_ledger(reseller_id,amount,reason) VALUES(?,?,?)", (uid, amount - current, "admin_set_balance"))
        flash("Reseller balance set.", "success")
    elif action == "deduct":
        execute("UPDATE users SET credits=MAX(0,credits-?) WHERE user_id=?", (amount, uid))
        execute("INSERT INTO reseller_balance_ledger(reseller_id,amount,reason) VALUES(?,?,?)", (uid, -amount, "admin_deduct_balance"))
        flash("Reseller balance deducted.", "success")
    else:
        execute("UPDATE users SET credits=credits+? WHERE user_id=?", (amount, uid))
        execute("INSERT INTO reseller_balance_ledger(reseller_id,amount,reason) VALUES(?,?,?)", (uid, amount, "admin_add_balance"))
        flash("Reseller balance added.", "success")
    return redirect(url_for("reseller_detail", uid=uid))


@app.route("/admin/resellers/<int:uid>/token", methods=["POST"])
@login_required
def reseller_token_action(uid):
    action = request.form.get("action", "rotate")
    if action == "disable":
        reseller_api.disable_token(uid)
        flash("Reseller API token disabled.", "success")
    else:
        token = reseller_api.rotate_token(uid, created_by=_admin_user_id())
        flash("New API token generated. Copy now: " + token, "success")
    return redirect(url_for("reseller_detail", uid=uid))


@app.route("/admin/resellers/<int:uid>/products/<int:pid>", methods=["POST"])
@login_required
def reseller_product_update(uid, pid):
    action = request.form.get("action", "save")
    if action == "toggle":
        visible = reseller_api.toggle_product(uid, pid)
        flash(("Visible" if visible else "Hidden") + " for reseller.", "success")
    else:
        price_raw = request.form.get("price_override", "").strip()
        reseller_api.set_product_setting(
            uid, pid,
            visible=1 if request.form.get("visible") == "1" else 0,
            price_override=_parse_price(price_raw) if price_raw else None,
            category_override=request.form.get("category_override", "").strip() or None,
            label_override=request.form.get("label_override", "").strip() or None,
            emoji_override=request.form.get("emoji_override", "").strip() or None,
            show_stock=1 if request.form.get("show_stock") == "1" else 0,
        )
        flash("Product reseller settings saved.", "success")
    return redirect(url_for("reseller_detail", uid=uid))


@app.route("/admin/resellers/<int:uid>/export.csv")
@login_required
def reseller_export(uid):
    rows = reseller_api.recent_orders(uid, request.args.get("filter", "30d"), 1000)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "order_id", "product", "qty", "amount", "status", "delivery_type", "created_at"])
    for r in rows:
        writer.writerow([r.get("id"), r.get("order_id"), r.get("product_name"), r.get("qty"), r.get("amount_charged"), r.get("status"), r.get("delivery_type"), r.get("created_at")])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=reseller-{uid}-orders.csv"})

@app.route("/admin/moderators")
@login_required
def moderators():
    rows = q("""SELECT m.*, u.first_name, u.username
                FROM moderators m LEFT JOIN users u ON u.user_id=m.user_id
                ORDER BY m.created_at DESC""")
    return render_template("moderators.html", moderators=rows)

@app.route("/admin/moderators/add", methods=["POST"])
@login_required
def moderator_add():
    uid = int(request.form.get("user_id", "0") or 0)
    perms = request.form.get("permissions", "products,approvals,orders,chat,payments").strip()
    if uid:
        execute("INSERT OR REPLACE INTO moderators(user_id,added_by,permissions) VALUES(?,?,?)", (uid, _admin_user_id(), perms))
        flash(f"Moderator #{uid} added.", "success")
    return redirect(url_for("moderators"))

@app.route("/admin/moderators/<int:uid>/delete", methods=["POST"])
@login_required
def moderator_delete(uid):
    execute("DELETE FROM moderators WHERE user_id=?", (uid,))
    flash(f"Moderator #{uid} removed.", "success")
    return redirect(url_for("moderators"))

# ══════════════════════════════════════════════════
# CATEGORIES
# ══════════════════════════════════════════════════
@app.route("/admin/categories")
@login_required
def categories():
    cats      = _get_cats()
    prods     = q("SELECT category FROM products")
    cat_counts = {}
    for p in prods:
        cid = p.get("category", "other")
        cat_counts[cid] = cat_counts.get(cid, 0) + 1
    return render_template("categories.html", categories=cats, cat_counts=cat_counts)

@app.route("/admin/categories/add", methods=["POST"])
@login_required
def category_add():
    key   = request.form.get("key", "").strip().lower().replace(" ", "_")
    name  = request.form.get("name", "").strip()
    emoji = request.form.get("emoji", "📦").strip()
    if key and name:
        execute("INSERT OR REPLACE INTO custom_categories(key,name,emoji) VALUES(?,?,?)", (key, name, emoji))
        flash(f"Category '{name}' created.", "success")
    return redirect(url_for("categories"))

@app.route("/admin/categories/<key>/rename", methods=["POST"])
@login_required
def category_rename(key):
    name  = request.form.get("name", "").strip()
    emoji = request.form.get("emoji", "📦").strip()
    if name:
        execute("INSERT OR REPLACE INTO custom_categories(key,name,emoji) VALUES(?,?,?)", (key, name, emoji))
        flash(f"Category renamed to '{name}'.", "success")
    return redirect(url_for("categories"))

@app.route("/admin/categories/<key>/delete", methods=["POST"])
@login_required
def category_delete(key):
    execute("UPDATE products SET category='other' WHERE category=?", (key,))
    execute("DELETE FROM custom_categories WHERE key=?", (key,))
    flash(f"Category '{key}' deleted. Products moved to Other.", "success")
    return redirect(url_for("categories"))

@app.route("/admin/vouchers", methods=["GET", "POST"])
@login_required
def vouchers():
    if request.method == "POST":
        credits = _parse_price(request.form.get("credits", "0"))
        code = request.form.get("code", "").strip().upper() or _generate_voucher_code(credits)
        if credits <= 0:
            flash("Coupon amount must be greater than 0.", "error")
        else:
            ok = execute("INSERT INTO vouchers(code,credits,created_by) VALUES(?,?,?)", (code, credits, _admin_user_id()))
            flash(f"Coupon created: {code}", "success" if ok else "error")
    rows = q("""SELECT v.*, u.first_name, u.username FROM vouchers v
                LEFT JOIN users u ON u.user_id=v.used_by
                ORDER BY v.created_at DESC LIMIT 200""")
    return render_template("vouchers.html", vouchers=rows)

@app.route("/admin/vouchers/<int:vid>/delete", methods=["POST"])
@login_required
def voucher_delete(vid):
    execute("DELETE FROM vouchers WHERE id=? AND used=0", (vid,))
    flash("Unused coupon deleted.", "success")
    return redirect(url_for("vouchers"))

@app.route("/admin/broadcast", methods=["GET", "POST"])
@login_required
def broadcast():
    recipients = _broadcast_recipients()
    result = None
    if request.method == "POST":
        message = request.form.get("message", "").strip()
        photo = request.files.get("photo")
        sent = failed = 0
        if not message and not (photo and photo.filename):
            flash("Write a message or choose an image.", "error")
        else:
            photo_content = None
            photo_name = None
            photo_type = None
            if photo and photo.filename:
                photo_content = photo.read()
                photo_name = photo.filename
                photo_type = photo.mimetype or mimetypes.guess_type(photo.filename)[0] or "application/octet-stream"
            for user in recipients:
                try:
                    if photo_content:
                        _telegram_api("sendPhoto",
                                      {"chat_id": user["user_id"], "caption": ("ANNOUNCEMENT\n" + message).strip()},
                                      {"photo": (photo_name, photo_content, photo_type)})
                    else:
                        _telegram_api("sendMessage", {"chat_id": user["user_id"], "text": "ANNOUNCEMENT\n----------------------\n\n" + message})
                    sent += 1
                except Exception:
                    failed += 1
            result = {"sent": sent, "failed": failed}
            flash(f"Broadcast sent to {sent} users. {failed} failed.", "success")
    return render_template("broadcast.html", recipients=recipients, result=result)

@app.route("/admin/requests")
@login_required
def product_requests():
    rows = q("""SELECT pr.*, u.first_name, u.username FROM product_requests pr
                LEFT JOIN users u ON u.user_id=pr.user_id
                ORDER BY pr.created_at DESC LIMIT 200""")
    chats = q("""SELECT cr.*, u.first_name, u.username FROM chat_requests cr
                 LEFT JOIN users u ON u.user_id=cr.user_id
                 ORDER BY cr.created_at DESC LIMIT 100""")
    return render_template("requests.html", requests=rows, chats=chats)

@app.route("/admin/requests/<int:rid>/update", methods=["POST"])
@login_required
def product_request_update(rid):
    reply = request.form.get("admin_reply", "").strip()
    status = request.form.get("status", "replied")
    execute("UPDATE product_requests SET status=?, admin_reply=? WHERE id=?", (status, reply, rid))
    flash("Product request updated.", "success")
    return redirect(url_for("product_requests"))

@app.route("/admin/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        # Multi-value checkbox pickers — saved only when their own form was submitted
        if request.form.get("offers_form"):
            update_posts.db.set_setting("offer_product_ids", ",".join(request.form.getlist("offer_product_ids")))
        if request.form.get("fake_purchase_form"):
            update_posts.db.set_setting("fake_purchase_product_ids", ",".join(request.form.getlist("fake_purchase_product_ids")))
        for key in request.form:
            if key.startswith("setting_"):
                update_posts.db.set_setting(key.replace("setting_", "", 1), request.form.get(key, ""))
            elif key.startswith("ref_"):
                execute("INSERT OR REPLACE INTO ref_settings(key,value) VALUES(?,?)", (key.replace("ref_", "", 1), request.form.get(key, "")))
        flash("Settings saved.", "success")
        return redirect(url_for("settings"))
    bot_rows = {r["key"]: r["value"] for r in q("SELECT key,value FROM bot_settings ORDER BY key")}
    ref_rows = {r["key"]: r["value"] for r in q("SELECT key,value FROM ref_settings ORDER BY key")}
    force_channels = q("SELECT * FROM force_channels ORDER BY active DESC, sort_order, id")
    offer_products = q("SELECT id,name FROM products WHERE active=1 ORDER BY name")
    pay_methods = q("SELECT id, display_name, method_type FROM payment_methods WHERE active=1 ORDER BY sort_order, id")
    return render_template("settings.html", bot_settings=bot_rows, ref_settings=ref_rows,
                           force_channels=force_channels, offer_products=offer_products, pay_methods=pay_methods)

@app.route("/admin/settings/test-channel", methods=["POST"])
@login_required
def settings_test_channel():
    res = update_posts.test_channel_post()
    if not res["targets"]:
        flash("No updates channel set. Enter an 'Updates channel ID' (e.g. -1001234567890) above, click Save, then test. Also make sure the bot is an ADMIN of that channel.", "error")
        return redirect(url_for("settings"))
    parts = [("OK " + r["target"]) if r["ok"] else ("FAILED " + r["target"] + " — " + (r["error"] or "failed")) for r in res["results"]]
    ok_all = all(r["ok"] for r in res["results"])
    if ok_all and not res["auto_stock_posts"]:
        parts.append("but 'Auto stock posts' is DISABLED — enable it above or stock adds won't post")
    if ok_all and not res["broadcast"]:
        parts.append("note: user DM broadcast is OFF — set 'DM all users…' to Enabled to also notify users")
    flash("Channel test → " + "  |  ".join(parts), "success" if ok_all else "error")
    return redirect(url_for("settings"))

# ══════════════════════════════════════════════════
# GMAIL API — one-click OAuth for payment auto-verification
# ══════════════════════════════════════════════════
def _gmail_redirect_uri():
    # Force https: we sit behind Railway's TLS-terminating proxy, so request.scheme
    # is http internally. Google requires an exact-match https redirect URI.
    return "https://%s/admin/gmail/callback" % request.host

def _gmail_ctx():
    import gmail_api_verify as gapi
    import imap_verify
    return {
        "connected":    gapi.connected(),
        "email":        gapi.account_email(),
        "client_id":    gapi.client_id(),
        "has_secret":   bool(gapi.client_secret()),
        "has_client":   gapi.has_client(),
        "redirect_uri": _gmail_redirect_uri(),
        "imap_email":   imap_verify.db_email(),
        "imap_count":   imap_verify.account_count(),
    }

@app.route("/admin/gmail")
@login_required
def gmail_setup():
    return render_template("gmail.html", g=_gmail_ctx())

@app.route("/admin/gmail/save", methods=["POST"])
@login_required
def gmail_save():
    app_db.set_setting("gmail_api_client_id", request.form.get("client_id", "").strip())
    secret = request.form.get("client_secret", "").strip()
    if secret:  # blank = keep the existing secret (form never echoes it back)
        app_db.set_setting("gmail_api_client_secret", secret)
    flash("Google OAuth client saved. Now click Connect Gmail.", "success")
    return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/connect")
@login_required
def gmail_connect():
    import gmail_api_verify as gapi
    redirect_uri = _gmail_redirect_uri()
    cfg = gapi.client_config(redirect_uri)
    if not cfg:
        flash("Enter your Google OAuth Client ID and Secret first.", "error")
        return redirect(url_for("gmail_setup"))
    try:
        from google_auth_oauthlib.flow import Flow
        flow = Flow.from_client_config(cfg, scopes=gapi.SCOPES, redirect_uri=redirect_uri)
        auth_url, state = flow.authorization_url(
            access_type="offline", include_granted_scopes="true", prompt="consent")
        session["gmail_oauth_state"] = state
        return redirect(auth_url)
    except Exception as e:
        flash("Could not start Google sign-in: %s" % e, "error")
        return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/callback")
@login_required
def gmail_callback():
    import gmail_api_verify as gapi
    if request.args.get("error"):
        flash("Google sign-in cancelled or denied: %s" % request.args.get("error"), "error")
        return redirect(url_for("gmail_setup"))
    state = session.get("gmail_oauth_state")
    if not state or request.args.get("state") != state:
        flash("Sign-in expired or state mismatch — please click Connect Gmail again.", "error")
        return redirect(url_for("gmail_setup"))
    redirect_uri = _gmail_redirect_uri()
    cfg = gapi.client_config(redirect_uri)
    if not cfg:
        flash("OAuth client is no longer configured.", "error")
        return redirect(url_for("gmail_setup"))
    # Rebuild the callback URL as https so oauthlib accepts it (proxy gives http).
    authresp = request.url
    if authresp.startswith("http://"):
        authresp = "https://" + authresp[len("http://"):]
    try:
        from google_auth_oauthlib.flow import Flow
        flow = Flow.from_client_config(cfg, scopes=gapi.SCOPES, redirect_uri=redirect_uri, state=state)
        flow.fetch_token(authorization_response=authresp)
        gapi.save_credentials(flow.credentials)
    except Exception as e:
        flash("Token exchange failed: %s" % e, "error")
        return redirect(url_for("gmail_setup"))
    session.pop("gmail_oauth_state", None)
    email = gapi.refresh_profile_email()
    flash("Gmail connected%s — payments will now auto-verify via the Gmail API."
          % ((": " + email) if email else ""), "success")
    return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/test", methods=["POST"])
@login_required
def gmail_test():
    import gmail_api_verify as gapi
    ok, msg = gapi.test_connection()
    flash(msg, "success" if ok else "error")
    return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/disconnect", methods=["POST"])
@login_required
def gmail_disconnect():
    import gmail_api_verify as gapi
    gapi.disconnect()
    flash("Gmail disconnected. Payment auto-verify via Gmail API is now off.", "success")
    return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/imap", methods=["POST"])
@login_required
def gmail_imap_save():
    """Save (or remove) the IMAP app-password fallback inbox in the DB."""
    if request.form.get("remove_imap"):
        app_db.delete_setting("imap_email")
        app_db.delete_setting("imap_app_password")
        flash("IMAP fallback inbox removed.", "success")
        return redirect(url_for("gmail_setup"))
    email = (request.form.get("imap_email") or "").strip()
    pw = (request.form.get("imap_app_password") or "").replace(" ", "").strip()
    if not email:
        flash("Enter the Gmail address of the fallback inbox.", "error")
        return redirect(url_for("gmail_setup"))
    app_db.set_setting("imap_email", email)
    if pw:  # blank = keep the existing app password (the form never echoes it back)
        app_db.set_setting("imap_app_password", pw)
    elif not (app_db.get_setting("imap_app_password", "") or "").strip():
        flash("Enter the 16-character App Password for this inbox.", "error")
        return redirect(url_for("gmail_setup"))
    flash("IMAP fallback saved — it verifies payments whenever the Gmail API finds nothing.", "success")
    return redirect(url_for("gmail_setup"))

@app.route("/admin/gmail/diagnostic", methods=["POST"])
@login_required
def gmail_diagnostic():
    """Scan the last hour of payment emails for a provider and show what the matcher sees."""
    import imap_verify
    provider = (request.form.get("provider") or "upi").strip()
    try:
        diag = imap_verify.diagnose(provider, 60)
    except Exception as e:
        diag = {"provider": provider, "sources": [], "emails": [], "errors": [str(e)]}
    return render_template("gmail.html", g=_gmail_ctx(), diag=diag)

@app.route("/admin/offers/test", methods=["POST"])
@login_required
def offers_test():
    try:
        n = update_posts.post_offer_now(force=True)
    except Exception as e:
        flash("Offer test error: %s" % e, "error")
        return redirect(url_for("settings"))
    if n:
        flash("Posted a sample offer to the channel (%d target(s)). Users are only DM'd on the scheduled hourly posts." % n, "success")
    else:
        flash("Couldn't post an offer — set the Updates channel ID (and make the bot a channel admin), and make sure you have active products.", "error")
    return redirect(url_for("settings"))

@app.route("/admin/fake/test-purchase", methods=["POST"])
@login_required
def fake_test_purchase():
    try:
        n = update_posts.post_fake_purchase_now(force=True)
    except Exception as e:
        flash("Fake-purchase test error: %s" % e, "error")
        return redirect(url_for("settings"))
    flash(("Posted a sample purchase notification to the channel (%d target(s))." % n) if n else
          "Couldn't post — set the Updates channel ID, make the bot a channel admin, and add active products.",
          "success" if n else "error")
    return redirect(url_for("settings"))

@app.route("/admin/fake/test-deposit", methods=["POST"])
@login_required
def fake_test_deposit():
    try:
        n = update_posts.post_fake_deposit_now(force=True)
    except Exception as e:
        flash("Fake-deposit test error: %s" % e, "error")
        return redirect(url_for("settings"))
    flash(("Posted a sample deposit notification to the channel (%d target(s))." % n) if n else
          "Couldn't post — set the Updates channel ID and make the bot a channel admin.",
          "success" if n else "error")
    return redirect(url_for("settings"))

@app.route("/admin/force-channels/add", methods=["POST"])
@login_required
def force_channel_add():
    chat_id = request.form.get("chat_id", "").strip()
    title = request.form.get("title", "").strip()
    invite_link = request.form.get("invite_link", "").strip()
    chat_id, invite_link = _normalize_force_channel(chat_id, invite_link)
    if chat_id:
        if re.fullmatch(r"-?\d+", chat_id) and not invite_link:
            flash("Private/numeric force-join channels need an invite link.", "error")
            return redirect(url_for("settings"))
        execute("INSERT OR REPLACE INTO force_channels(chat_id,title,invite_link,active) VALUES(?,?,?,1)", (chat_id, title, invite_link))
        force_join.invalidate()
        flash("Force-join channel saved.", "success")
    return redirect(url_for("settings"))

@app.route("/admin/force-channels/<int:cid>/update", methods=["POST"])
@login_required
def force_channel_update(cid):
    action = request.form.get("action", "toggle")
    if action == "delete":
        execute("DELETE FROM force_channels WHERE id=?", (cid,))
        force_join.invalidate()
        flash("Force-join channel deleted.", "success")
    else:
        execute("UPDATE force_channels SET active=1-active WHERE id=?", (cid,))
        force_join.invalidate()
        flash("Force-join channel status changed.", "success")
    return redirect(url_for("settings"))

# ══════════════════════════════════════════════════
# INLINE BUTTONS — customer-facing label + color control
# ══════════════════════════════════════════════════
BUTTON_REGISTRY = [
    ("goto_shop",      "🛍 Shop",          "Main menu — open shop"),
    ("pay_topup_menu", "💳 Deposit",        "Main menu — add funds"),
    ("user_account",   "👤 My Profile",     "Main menu — profile"),
    ("userchat_menu",  "🤝 Support",        "Main menu — support chat"),
    ("user_refer",     "🌟 Refer & Earn",   "Main menu — referral"),
    ("community_home", "👥 Community",       "Main menu — community / proofs"),
    ("user_home",      "🏠 Home",           "Back to home (used across the bot)"),
    ("user_orders",    "📋 My Orders",      "Orders list"),
    ("user_balance",   "💰 Balance",        "Wallet balance"),
    ("cancel_buy",     "❌ Cancel",         "Cancel during purchase"),
    ("notif_menu",     "🔔 Notifications",  "Profile — notifications"),
    ("withdraw_menu",  "💸 Withdraw",       "Profile — referral withdraw"),
    ("devapi_menu",    "🛠 Developer API",  "Profile — developer API"),
]

@app.route("/admin/buttons", methods=["GET", "POST"])
@login_required
def buttons():
    if request.method == "POST":
        for cb, _dflt, _desc in BUTTON_REGISTRY:
            label = request.form.get("label_" + cb, "").strip()
            style = request.form.get("style_" + cb, "").strip()
            app_db.set_button_override(cb, label or None, style or None)
        flash("Inline buttons saved. Reopen the bot to see the changes.", "success")
        return redirect(url_for("buttons"))
    overrides = app_db.get_button_overrides()
    rows = []
    for cb, dflt, desc in BUTTON_REGISTRY:
        ov = overrides.get(cb) or {}
        rows.append({"cb": cb, "default": dflt, "desc": desc,
                     "label": ov.get("label") or "", "style": ov.get("style") or ""})
    return render_template("buttons.html", rows=rows)

@app.route("/admin/buttons/reset", methods=["POST"])
@login_required
def buttons_reset():
    app_db.clear_button_overrides()
    flash("All inline-button overrides cleared — back to defaults.", "success")
    return redirect(url_for("buttons"))

# ══════════════════════════════════════════════════
# CUSTOM PAYMENT LINKS (public pay page + admin list)
# ══════════════════════════════════════════════════
_PAY_NOTFOUND = ("<!doctype html><meta charset=utf-8><title>Invalid link</title>"
    "<body style='font-family:system-ui;text-align:center;padding:60px;color:#334155'>"
    "<h2>⚠️ Payment link not found</h2>"
    "<p>This link is invalid or expired. Please ask the seller for a new one.</p></body>")

_PAY_HTML = r"""<!doctype html><html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Pay &#8377;{{ d.amount_inr }}</title><meta name="theme-color" content="#06070d">
<script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js"></script>
<style>
*{margin:0;padding:0;box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--line:rgba(91,145,255,.26);--blue2:#16d7ff;--white:#f5f9ff;--muted:#a9b6d3}
body{font-family:Inter,system-ui,"Segoe UI",sans-serif;color:var(--white);min-height:100vh;background:radial-gradient(circle at 15% 10%,rgba(86,166,255,.16),transparent 22%),radial-gradient(circle at 85% 12%,rgba(255,77,87,.14),transparent 22%),linear-gradient(180deg,#04050a,#08101e 45%,#04050a)}
.wrap{max-width:520px;margin:0 auto;padding:16px 14px 40px}
.hero{position:relative;overflow:hidden;padding:20px 18px;border-radius:26px;background:linear-gradient(180deg,rgba(8,12,24,.95),rgba(8,12,22,.82));border:1px solid var(--line);box-shadow:0 18px 44px rgba(0,0,0,.45)}
.hero-top{display:flex;gap:13px;align-items:center}
.logo{width:54px;height:54px;border-radius:16px;display:grid;place-items:center;font:800 22px sans-serif;color:#fff;background:linear-gradient(135deg,#1f2e63,#7122ff);box-shadow:0 0 22px rgba(86,166,255,.34)}
h1{font-size:22px;font-weight:800;letter-spacing:.02em;text-transform:uppercase}h1 .b{color:var(--blue2)}
.hero-sub{margin-top:5px;font-size:12.5px;color:var(--muted)}
.amount-box{margin-top:16px;text-align:center;padding:16px;border-radius:18px;background:rgba(86,166,255,.07);border:1px solid rgba(86,166,255,.2)}
.amount-box small{font-size:11px;color:var(--muted);letter-spacing:.16em}
.big-amt{font:900 42px sans-serif;color:#fff;line-height:1.1;margin-top:2px}
.usd{color:#ffcb47;font-size:13px;font-weight:700;margin-top:3px}
.note{color:#bcd0f5;font-size:13.5px;margin-top:6px}
.timer{margin-top:12px;text-align:center;font-size:13px;color:#ffd3a6;background:rgba(255,150,60,.08);border:1px solid rgba(255,150,60,.22);border-radius:12px;padding:9px}
.timer b{color:#ffb86b;font-variant-numeric:tabular-nums}
.section-title{margin:18px 4px 11px;color:#b8c7e6;font-weight:800;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase}
.method{position:relative;width:100%;border:1px solid rgba(255,255,255,.07);cursor:pointer;text-align:left;padding:15px;border-radius:20px;background:linear-gradient(180deg,rgba(11,16,29,.92),rgba(8,12,20,.94));color:var(--white);display:flex;align-items:center;gap:13px;margin-bottom:11px;transition:.2s}
.method:hover{transform:translateY(-2px);border-color:rgba(86,166,255,.4)}
.icon{width:50px;height:50px;border-radius:15px;display:grid;place-items:center;flex:0 0 auto;font:800 20px sans-serif;color:#fff}
.icon.upi{background:linear-gradient(135deg,#2c47a0,#0fc8ff)}.icon.binance{background:linear-gradient(135deg,#7a4a00,#ffcb47);color:#111}.icon.usdt{background:linear-gradient(135deg,#0d7d57,#4dffc1);color:#03120d}
.method-main{flex:1;min-width:0}.method-head{display:flex;align-items:center;gap:8px}.method-head h3{font-size:17px;font-weight:800}
.method p{margin-top:4px;font-size:12.5px;color:var(--muted)}
.pill{padding:3px 8px;border-radius:999px;font-size:9.5px;font-weight:800;letter-spacing:.06em;background:rgba(86,166,255,.16);color:#8ed7ff;border:1px solid rgba(86,166,255,.24)}
.arrow{font-size:22px;color:#95b8ff}
.btn{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;border:0;cursor:pointer;border-radius:15px;padding:15px;font-weight:800;font-size:15px;color:#fff;text-decoration:none;margin-top:8px;transition:.2s}
.btn-green{background:linear-gradient(135deg,#16a34a,#2ee58d);box-shadow:0 10px 24px rgba(46,229,141,.28)}
.btn-blue{background:linear-gradient(135deg,#2d67ff,#11d4ff)}.btn:hover{filter:brightness(1.06)}
.status{margin-top:12px;padding:12px;border-radius:12px;font-weight:700;text-align:center;display:none;font-size:13.5px}
.status.ok{display:block;background:rgba(46,229,141,.14);color:#9af5c6;border:1px solid rgba(46,229,141,.3)}
.status.wait{display:block;background:rgba(255,200,71,.12);color:#ffdd9e;border:1px solid rgba(255,200,71,.26)}
.status.err{display:block;background:rgba(255,77,87,.12);color:#ff9ea3;border:1px solid rgba(255,77,87,.26)}
.expired-box{margin-top:16px;padding:18px;text-align:center;border-radius:18px;background:rgba(255,77,87,.1);border:1px solid rgba(255,77,87,.28);color:#ff9ea3;font-weight:700}
.modal-overlay{display:none;position:fixed;inset:0;z-index:50;background:rgba(0,0,0,.78);backdrop-filter:blur(8px);align-items:flex-end;justify-content:center}
.modal-overlay.active{display:flex}
.modal{width:100%;max-width:520px;max-height:93vh;overflow-y:auto;border-radius:26px 26px 0 0;background:linear-gradient(180deg,rgba(8,12,24,.99),rgba(8,12,20,.99));border:1px solid rgba(86,166,255,.22);animation:up .3s}
@keyframes up{from{transform:translateY(40px);opacity:0}to{transform:translateY(0);opacity:1}}
.handle{width:56px;height:5px;border-radius:999px;background:#263a6f;margin:9px auto}
.modal-head{display:flex;gap:12px;align-items:center;padding:6px 18px 14px;border-bottom:1px solid rgba(255,255,255,.06)}
.modal-title{flex:1}.modal-title h2{font-size:20px}.modal-title p{color:var(--muted);font-size:13px;margin-top:2px}
.close{width:38px;height:38px;border-radius:13px;background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08);color:#fff;font-size:21px;cursor:pointer}
.mbody{padding:16px}
.qr-sec{display:flex;flex-direction:column;align-items:center;gap:14px;padding:18px;border-radius:20px;background:linear-gradient(160deg,rgba(44,71,160,.12),rgba(15,200,255,.06));border:1px solid rgba(86,166,255,.2)}
.qr-img{width:200px;height:200px;border-radius:16px;padding:8px;background:#fff;object-fit:contain}
.qr-amt{font:800 22px sans-serif;color:#fff}
.idb{text-align:center;width:100%}.idb small{font-size:10.5px;color:var(--muted);letter-spacing:.1em}.idb b{display:block;font-size:15px;margin:5px 0 11px;word-break:break-all}
.cpb{display:flex;align-items:center;justify-content:center;gap:7px;width:100%;max-width:300px;margin:0 auto 8px;padding:13px;border-radius:13px;border:1px solid rgba(86,166,255,.32);cursor:pointer;background:linear-gradient(135deg,rgba(86,166,255,.2),rgba(22,215,255,.12));color:#8ed7ff;font:700 14px Inter}
.cpb.done{background:rgba(46,229,141,.18);border-color:rgba(46,229,141,.32);color:#9af5c6}
.block{border-radius:18px;padding:15px;background:rgba(255,255,255,.03);border:1px solid rgba(255,255,255,.07);margin-top:13px}
.block h4{font-size:14px;margin-bottom:10px}
.steps{display:grid;gap:9px}.step{display:flex;gap:11px;font-size:13px;color:#cdd9f3}.num{width:25px;height:25px;border-radius:50%;flex:0 0 auto;display:grid;place-items:center;background:linear-gradient(135deg,#2d67ff,#11d4ff);font-size:12px;font-weight:800}
.warn{margin-top:11px;padding:11px;border-radius:12px;background:rgba(255,77,87,.1);border:1px solid rgba(255,77,87,.24);color:#ff9ea3;font-size:12.5px}
.proof-card{background:linear-gradient(180deg,#0a1326,#0a1020);border:1px solid rgba(46,229,141,.3);border-radius:22px;padding:26px 18px;text-align:center}
.paid-stamp{display:inline-block;color:#2ee58d;border:4px solid #2ee58d;border-radius:14px;padding:5px 20px;font:900 30px sans-serif;letter-spacing:.12em;transform:rotate(-9deg);box-shadow:0 0 22px rgba(46,229,141,.3);margin:8px 0 12px}
.tick{font-size:54px}.pmeta{color:#9af5c6;font-weight:700;margin-top:10px;font-size:14px}.ptime{color:var(--muted);font-size:12px;margin-top:5px}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px}
@media(max-width:480px){.big-amt{font-size:36px}.qr-img{width:170px;height:170px}.row2{grid-template-columns:1fr}}
</style></head><body>
<div class="wrap">
 <section class="hero">
  <div class="hero-top"><div class="logo">{{ brand[0]|upper }}</div><div><h1>{{ brand }} <span class="b">PAY</span></h1><div class="hero-sub">Secure checkout — pay &amp; we auto-confirm.</div></div></div>
  <div class="amount-box"><small>AMOUNT TO PAY</small><div class="big-amt">&#8377;{{ d.amount_inr }}</div>
   {% if d.amount_usd %}<div class="usd">&#8776; ${{ d.amount_usd }} for USDT / Binance</div>{% endif %}
   {% if d.note %}<div class="note">{{ d.note }}</div>{% endif %}</div>
  {% if not d.paid and not d.expired %}<div class="timer" id="timerBox">&#9203; Link expires in <b id="cd">--:--:--</b></div>{% endif %}
 </section>
 {% if d.expired %}
   <div class="expired-box">&#9888;&#65039; This payment link has expired.<br>Please ask the seller for a new one.</div>
 {% else %}
   <div id="payArea"{% if d.paid %} style="display:none"{% endif %}>
   <div class="section-title">Choose payment method</div>
   {% for m in d.methods %}
   <button class="method" onclick="openModal('{{ m.key }}')"><div class="icon {{ m.icon }}">{{ m.sym }}</div>
     <div class="method-main"><div class="method-head"><h3>{{ m.title }}</h3>{% if m.tag %}<span class="pill">{{ m.tag }}</span>{% endif %}</div><p>{{ m.desc }}</p></div><div class="arrow">&#8250;</div></button>
   {% endfor %}
   {% if not d.methods %}<div class="expired-box">No payment methods configured. Contact the seller.</div>{% endif %}
   <button class="btn btn-green" id="paidBtn" onclick="verify()">&#9989; I&#39;ve paid — Verify now</button>
   <div class="status" id="st"></div>
   </div>
   <div id="paidView"{% if not d.paid %} style="display:none"{% endif %}>
     <div class="proof-card" id="proofCard"><div class="tick">&#9989;</div><div class="paid-stamp">PAID</div>
       <div class="big-amt" style="font-size:34px">&#8377;{{ d.amount_inr }}</div>
       {% if d.note %}<div class="note">{{ d.note }}</div>{% endif %}
       <div class="pmeta">Payment verified &middot; {{ brand }}</div><div class="ptime" id="ptime"></div></div>
     <button class="btn btn-green" onclick="dlProof()">&#11015;&#65039; Download proof (full page)</button>
     <div class="row2">{% if tg %}<a class="btn btn-blue" href="https://t.me/{{ tg }}" target="_blank">&#9992; Tell Admin</a>{% endif %}{% if wa %}<a class="btn" style="background:linear-gradient(135deg,#19d66b,#01a84f)" href="https://wa.me/{{ wa }}" target="_blank">&#128172; WhatsApp</a>{% endif %}</div>
   </div>
 {% endif %}
</div>
{% for m in d.methods %}
<div class="modal-overlay" id="modal-{{ m.key }}"><div class="modal">
 <div class="handle" onclick="closeModal('{{ m.key }}')"></div>
 <div class="modal-head"><div class="icon {{ m.icon }}">{{ m.sym }}</div><div class="modal-title"><h2>{{ m.title }}</h2><p>Pay <b>{{ m.amount }}</b></p></div><button class="close" onclick="closeModal('{{ m.key }}')">&times;</button></div>
 <div class="mbody">
  <div class="qr-sec">{% if m.qr %}<img class="qr-img" src="{{ m.qr }}" alt="QR" onerror="this.style.display='none'">{% endif %}
   <div class="qr-amt">{{ m.amount }}</div>
   <div class="idb"><small>{% if m.is_upi %}UPI ID{% elif m.key=='binance' %}BINANCE PAY ID{% else %}WALLET ADDRESS{% endif %}</small><b>{{ m.value }}</b>
    <button class="cpb" onclick="cp('{{ m.value }}',this)">&#128203; Copy</button>
    {% if m.deeplink %}<a class="btn btn-blue" style="max-width:300px;margin:0 auto" href="{{ m.deeplink }}"{% if not m.is_upi %} target="_blank"{% endif %}>{% if m.is_upi %}&#128241; Pay with UPI app{% else %}&#128179; Open Binance to Pay{% endif %}</a>{% endif %}</div>
  </div>
  <div class="block"><h4>How to pay</h4><div class="steps">
   {% if m.is_upi %}<div class="step"><div class="num">1</div><div>Scan the QR or tap <b>Pay with UPI app</b></div></div>
   {% else %}<div class="step"><div class="num">1</div><div>Open your {{ 'Binance' if m.key=='binance' else 'wallet' }} app, scan the QR or paste the {{ 'Pay ID' if m.key=='binance' else 'address' }}</div></div>{% endif %}
   <div class="step"><div class="num">2</div><div>Send <b>exactly {{ m.amount }}</b></div></div>
   <div class="step"><div class="num">3</div><div>Tap <b>I&#39;ve paid</b> below</div></div></div>
   {% if m.net %}<div class="warn">&#9888;&#65039; Send only on the <b>{{ m.net }}</b> network — wrong network = permanent loss.</div>{% endif %}</div>
  <button class="btn btn-green" onclick="closeModal('{{ m.key }}');verify();">&#9989; I&#39;ve paid — Verify</button>
 </div></div></div>
{% endfor %}
<script>
var PAY=location.pathname.replace(/\/$/,'');
function openModal(i){document.getElementById('modal-'+i).classList.add('active');}
function closeModal(i){document.getElementById('modal-'+i).classList.remove('active');}
document.querySelectorAll('.modal-overlay').forEach(function(w){w.addEventListener('click',function(e){if(e.target===w)w.classList.remove('active');});});
function cp(t,b){if(navigator.clipboard)navigator.clipboard.writeText(t);var o=b.innerHTML;b.classList.add('done');b.innerHTML='&#9989; Copied';setTimeout(function(){b.innerHTML=o;b.classList.remove('done');},1600);}
function ss(c,m){var s=document.getElementById('st');if(!s)return;s.className='status '+c;s.textContent=m;}
function rb(){var b=document.getElementById('paidBtn');if(b){b.disabled=false;b.innerHTML="&#9989; I've paid — Verify now";}}
function verify(){var b=document.getElementById('paidBtn');if(b){b.disabled=true;b.textContent='Checking…';}ss('wait','Verifying your payment…');
 fetch(PAY+'/verify',{method:'POST'}).then(function(r){return r.json();}).then(function(d){
  if(d.status==='paid'){success();}else if(d.status==='expired'){ss('err','⚠️ This link has expired.');rb();}
  else{ss('wait','Not found yet. If you just paid, wait ~30s and tap again.');rb();}
 }).catch(function(){ss('err','Network error — please try again.');rb();});}
function success(){var t=document.getElementById('ptime');if(t)t.textContent=new Date().toLocaleString();
 document.querySelectorAll('.modal-overlay').forEach(function(w){w.classList.remove('active');});
 var pa=document.getElementById('payArea');if(pa)pa.style.display='none';
 var tb=document.getElementById('timerBox');if(tb)tb.style.display='none';
 var pv=document.getElementById('paidView');if(pv)pv.style.display='block';window.scrollTo(0,0);}
function dlProof(){var el=document.querySelector('.wrap');if(typeof html2canvas==='undefined'){alert('Please screenshot this page to send as proof.');return;}
 html2canvas(el,{backgroundColor:'#06070d',scale:2,useCORS:true}).then(function(c){var a=document.createElement('a');a.download='payment-proof.png';a.href=c.toDataURL('image/png');a.click();});}
{% if not d.paid and not d.expired %}var END={{ d.expires_ms }};
function tick(){var L=END-Date.now(),e=document.getElementById('cd');if(!e)return;if(L<=0){e.textContent='Expired';location.reload();return;}var h=Math.floor(L/3.6e6),m=Math.floor(L%3.6e6/6e4),s=Math.floor(L%6e4/1e3);e.textContent=(h<10?'0':'')+h+':'+(m<10?'0':'')+m+':'+(s<10?'0':'')+s;}
tick();setInterval(tick,1000);{% endif %}
{% if d.paid %}window.addEventListener('load',function(){var t=document.getElementById('ptime');if(t)t.textContent='Verified';});{% endif %}
</script></body></html>"""

_PAYLINKS_ADMIN_HTML = """{% extends "base.html" %}
{% block title %}Payment Links - {{ brand }} Admin{% endblock %}
{% block page_title %}Payment Links{% endblock %}
{% block content %}
<div class="page-head"><div><h2>Payment links</h2><p>Custom-amount links for external sales. Create new ones from the bot: <b>/admin &rarr; 💳 Payment Link</b>.</p></div></div>
<div class="card"><div class="table-wrap"><table>
<tr><th>Amount</th><th>Note</th><th>Status</th><th>Link</th><th>Created</th></tr>
{% for l in links %}
<tr>
 <td><strong>&#8377;{{ l.amount|int }}</strong></td>
 <td>{{ l.note or '—' }}</td>
 <td>{% if l.status=='paid' %}<span class="badge badge-green">Paid</span>{% else %}<span class="badge badge-yellow">Pending</span>{% endif %}</td>
 <td><a href="{{ base }}/pay/{{ l.token }}" target="_blank">/pay/{{ l.token }}</a></td>
 <td><span class="text-muted">{{ (l.created_at or '')[:16] }}</span></td>
</tr>
{% else %}
<tr><td colspan="5" class="text-muted">No payment links yet.</td></tr>
{% endfor %}
</table></div></div>
{% endblock %}"""

@app.route("/pay/<token>")
def pay_page(token):
    link = app_db.get_payment_link(token)
    if not link:
        return Response(_PAY_NOTFOUND, content_type="text/html; charset=utf-8", status=404)
    try:
        from config import ADMIN_CONTACT as tg
    except Exception:
        tg = ""
    wa = app_db.get_setting("admin_whatsapp") or ""
    return Response(render_template_string(_PAY_HTML, d=paylinks.page_data(link), tg=tg, wa=wa),
                    content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

@app.route("/pay/<token>/verify", methods=["POST"])
def pay_verify(token):
    try:
        status, link = paylinks.verify(token)
    except Exception:
        status, link = "pending", app_db.get_payment_link(token)
    return jsonify(status=status, amount=(int(link["amount"]) if link else 0))

@app.route("/admin/payment-links")
@login_required
def payment_links_page():
    return render_template_string(_PAYLINKS_ADMIN_HTML,
                                  links=app_db.get_payment_links(200), base=paylinks.public_base())

# ══════════════════════════════════════════════════
# REPORTS
# ══════════════════════════════════════════════════
@app.route("/admin/reports")
@login_required
def reports():
    days = int(request.args.get("days", 30))
    try:
        summary = {
            "orders":  qval("SELECT COUNT(*) FROM sales_log WHERE created_at >= datetime('now',?)", (f"-{days} days",)),
            "items":   qval("SELECT COALESCE(SUM(qty),0) FROM sales_log WHERE created_at >= datetime('now',?)", (f"-{days} days",)),
            "revenue": qval("SELECT COALESCE(SUM(revenue),0) FROM sales_log WHERE created_at >= datetime('now',?)", (f"-{days} days",)),
        }
        by_prod = q("""SELECT product_name, SUM(qty) as total_qty, SUM(revenue) as total_revenue,
                       COUNT(*) as order_count FROM sales_log
                       WHERE created_at >= datetime('now',?)
                       GROUP BY product_name ORDER BY total_revenue DESC""", (f"-{days} days",))
        by_day  = q("""SELECT date(created_at) as day, COUNT(*) as orders, SUM(revenue) as revenue
                       FROM sales_log WHERE created_at >= datetime('now',?)
                       GROUP BY day ORDER BY day DESC""", (f"-{days} days",))
    except Exception as e:
        summary = {"orders": 0, "items": 0, "revenue": 0}
        by_prod = []; by_day = []
    return render_template("reports.html", summary=summary, by_prod=by_prod,
                           by_day=by_day, days=days)

# ══════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════
def _get_cats():
    """Get built-in + custom categories."""
    from config import CATEGORIES
    cats = dict(CATEGORIES)
    try:
        custom = q("SELECT * FROM custom_categories ORDER BY sort_order, key")
        for row in custom:
            cats[row["key"]] = {"name": row["name"], "emoji": row.get("emoji","📦"), "custom": True}
    except: pass
    return cats

def fmt_inr(n):
    try: return f"₹{int(n):,}"
    except: return f"₹{n}"

app.jinja_env.globals["fmt_inr"] = fmt_inr
app.jinja_env.globals["now"]     = datetime.now

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"🌐 Web admin starting on port {port}")
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)
