"""
public_site.py — Public, SEO-optimized marketing website.

Server-rendered (fast TTFB, crawlable) storefront that lives on the SAME Flask app
as the admin panel and Mini App. Routes:

    /                     Home (hero, categories, featured products)
    /products             Full catalog (server-rendered, category filter)
    /product/<id>         Product detail page (per-product SEO + Product schema)
    /about /faq /contact  Info pages (E-E-A-T / trust signals)
    /terms /privacy       Legal pages
    /robots.txt           Crawl directives -> points to the sitemap
    /sitemap.xml          Dynamic sitemap (static pages + every product)

Mounted by web_admin.py:  from public_site import bp ; app.register_blueprint(bp)

Domains (both point to this one Railway service):
    https://your-domain.com          -> this website (SITE_URL, canonical)
    https://app.your-domain.com      -> Mini App (set MINIAPP_HOST=app.your-domain.com
                                        so its "/" 302s to /webapp)
Set SITE_URL in Railway env to your primary domain so canonical/OG/sitemap URLs are
stable regardless of which host serves the request.
"""
import os, re, time, json, html, urllib.request
from flask import Blueprint, request, render_template, redirect, Response, abort, url_for, send_file

import database as db
import config
from config import CATEGORIES, ADMIN_CONTACT, WEBAPP_BRAND
from helpers import current_usd_to_inr
from product_visuals import brand_of

bp = Blueprint("public", __name__, template_folder="web/templates")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── cached bot handle (avoid a getMe network call on every page render) ──────────
_BOT = {"user": None, "ts": 0.0}


def _bot_username():
    env = (os.environ.get("BOT_USERNAME") or "").strip().lstrip("@")
    if env:
        return env
    if _BOT["user"] and (time.time() - _BOT["ts"] < 3600):
        return _BOT["user"]
    try:
        tok = config.BOT_TOKEN
        if tok:
            r = urllib.request.urlopen(
                "https://api.telegram.org/bot%s/getMe" % tok, timeout=5)
            u = json.loads(r.read()).get("result", {}).get("username")
            if u:
                _BOT["user"], _BOT["ts"] = u, time.time()
                return u
    except Exception:
        pass
    return _BOT["user"]


def _bot_url():
    u = _bot_username()
    return ("https://t.me/%s" % u) if u else None


# ── site-wide context (brand, colours, canonical base) ───────────────────────────
def _site_url_base():
    """Canonical origin for OG/canonical/sitemap. SITE_URL env wins; else request host."""
    s = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    if s:
        return s if s.startswith(("http://", "https://")) else "https://" + s
    # Fall back to the incoming request's origin (works before a custom domain is added)
    return (request.host_url or "/").rstrip("/")


def _brand_name():
    return (db.get_setting("brand_name") or WEBAPP_BRAND or "Shop").strip()


def _logo_url():
    """Website logo. Uses the dedicated `site_logo` if set, else the Mini App
    `brand_logo` as a fallback, so one upload can serve both."""
    site = (db.get_setting("site_logo") or "").strip()
    if site:
        v = db.get_setting("site_logo_v") or "1"
        return _site_url_base() + "/assets/logo?v=" + str(v)
    fn = (db.get_setting("brand_logo") or "").strip()
    if fn:
        v = db.get_setting("brand_logo_v") or "1"
        return _site_url_base() + "/webapp/api/brand/logo?v=" + str(v)
    return ""


def _ctx(**extra):
    g = db.get_setting
    accent  = g("brand_accent") or "#FBBF24"
    accent2 = g("brand_accent2") or accent or "#F97316"
    base = {
        "brand":      _brand_name(),
        "tagline":    g("brand_tagline") or "Premium OTT & Software Subscriptions",
        "hero_title": g("brand_hero_title") or "Premium Subscriptions at Unbeatable Prices",
        "hero_sub":   g("brand_hero_sub") or "Instant delivery · Genuine accounts · 24×7 support",
        "accent":     accent,
        "accent2":    accent2,
        "support":    (g("brand_support") or ADMIN_CONTACT or "").lstrip("@"),
        "bot_url":    _bot_url(),
        "logo":       _logo_url(),
        "site_base":  _site_url_base(),
        "canonical":  _site_url_base() + request.path,
        "year":       time.strftime("%Y"),
        "nav_cats":   _categories_with_counts(),
    }
    base.update(extra)
    return base


# ── product helpers ──────────────────────────────────────────────────────────────
def _cat_name(key):
    meta = CATEGORIES.get(key)
    return meta.get("name") if meta else (key or "Other").title()


def _logo_domain(name):
    try:
        from web_admin import product_logo_domain
        return product_logo_domain(name) or ""
    except Exception:
        return ""


def _pub_products():
    """Active, in-stock-or-manual products for public display."""
    import stock_manager as sm
    ver = db.get_setting("prod_img_ver", "1") or "1"
    base = _site_url_base()
    out = []
    for p in db.get_products():
        if not p.get("active", 1):
            continue
        auto = p.get("delivery_type") == "auto"
        if auto:
            stock = sm.get_stock_count(p.get("stock_file") or "")
            if (stock or 0) <= 0:
                continue  # hide sold-out auto items
        # Prefer an admin-uploaded product image; else fall back to the auto logo.
        if (p.get("image_file") or "").strip():
            logo = "%s/assets/product/%d?v=%s" % (base, p["id"], ver)
        else:
            dom = _logo_domain(p["name"])
            logo = ("https://unavatar.io/%s" % dom) if dom else ""
        out.append({
            "id": p["id"],
            "name": p["name"],
            "slug": _slug(p["name"]),
            "price": int(p.get("price") or 0),
            "category": p.get("category") or "other",
            "category_name": _cat_name(p.get("category") or "other"),
            "emoji": p.get("emoji") or CATEGORIES.get(p.get("category") or "other", {}).get("emoji", "🛍"),
            "logo": logo,
            "desc": (p.get("short_description") or p.get("description") or "").strip(),
            "delivery": "Instant" if auto else "Manual (fast)",
        })
    return out


def _slug(name):
    s = "".join(c.lower() if c.isalnum() else "-" for c in str(name or ""))
    while "--" in s:
        s = s.replace("--", "-")
    return s.strip("-") or "item"


# Strip leading bullet chars / dashes / a few common leading emoji from a line.
_LEAD_JUNK = re.compile(r'^[\s•\-–—*·▪●◦‣>»›✅✔☑📦🔹🔸▶►🟢🎯👉]+')


def _desc_lines(desc):
    """Split a product description into individual bullet lines. Admins separate
    points with '•' (or newlines); we render each as its own list item so a long
    description reads as a clean list instead of a wall of text."""
    if not desc:
        return []
    out = []
    for chunk in str(desc).replace("\r", "").split("\n"):
        for seg in chunk.split("•"):
            seg = _LEAD_JUNK.sub("", seg).strip()
            if seg:
                out.append(seg)
    return out


def _categories_with_counts():
    prods = _pub_products()
    counts = {}
    for p in prods:
        counts[p["category"]] = counts.get(p["category"], 0) + 1
    cats = []
    for key, meta in CATEGORIES.items():
        if counts.get(key):
            cats.append({"key": key, "name": meta.get("name", key.title()),
                         "emoji": meta.get("emoji", "🛍"), "count": counts[key]})
    return cats


def _inr(n):
    try:
        return "₹{:,}".format(int(n))
    except Exception:
        return "₹%s" % n


def _usd(n):
    try:
        rate = current_usd_to_inr() or config.INR_TO_USD
        return "${:,.2f}".format(float(n) / rate)
    except Exception:
        return ""


# expose formatters to templates
@bp.app_template_filter("inr")
def _f_inr(n):
    return _inr(n)


@bp.app_template_filter("usd")
def _f_usd(n):
    return _usd(n)


# ── routes ───────────────────────────────────────────────────────────────────────
@bp.route("/")
def home():
    # If this host is the Mini App subdomain, hand off to the WebApp.
    mh = (os.environ.get("MINIAPP_HOST") or "").strip().lower()
    if mh and request.host.split(":")[0].lower() == mh:
        return redirect("/webapp", code=302)

    prods = _pub_products()
    featured = prods[:8]
    ld = _jsonld_org() + _jsonld_website()
    return render_template("public/home.html",
                           featured=featured, total=len(prods),
                           meta_desc=("Buy premium OTT & software subscriptions at %s — instant "
                                      "delivery, genuine accounts and 24×7 support. Netflix, "
                                      "Spotify, YouTube Premium, Microsoft 365 and more." % _brand_name()),
                           page_title=None, jsonld=ld, **_ctx())


@bp.route("/products")
def products():
    cat = (request.args.get("cat") or "").strip()
    prods = _pub_products()
    if cat:
        prods = [p for p in prods if p["category"] == cat]
    title = "%s Products" % (_cat_name(cat) if cat else "All")
    ld = _jsonld_itemlist(prods)
    return render_template("public/products.html",
                           products=prods, active_cat=cat,
                           page_title=title,
                           meta_desc=("Browse %d premium subscriptions at %s. Instant delivery, "
                                      "best prices, 24×7 support." % (len(prods), _brand_name())),
                           jsonld=ld, **_ctx())


@bp.route("/product/<int:pid>")
@bp.route("/product/<int:pid>/<slug>")
def product(pid, slug=None):
    p = next((x for x in _pub_products() if x["id"] == pid), None)
    if not p:
        abort(404)
    desc = p["desc"] or ("Buy %s at %s — instant delivery, genuine account, 24×7 support." %
                         (p["name"], _brand_name()))
    ld = _jsonld_product(p, desc)
    related = [x for x in _pub_products() if x["category"] == p["category"] and x["id"] != pid][:4]
    return render_template("public/product.html",
                           p=p, related=related, page_title=p["name"],
                           desc_lines=_desc_lines(p["desc"]),
                           meta_desc=desc[:300], jsonld=ld, **_ctx())


@bp.route("/about")
def about():
    return render_template("public/about.html", page_title="About Us",
                           meta_desc=("About %s — a trusted store for premium OTT and software "
                                      "subscriptions with instant delivery and 24×7 support." % _brand_name()),
                           jsonld="", **_ctx())


@bp.route("/faq")
def faq():
    faqs = _faq_items()
    return render_template("public/faq.html", faqs=faqs, page_title="FAQ",
                           meta_desc=("Frequently asked questions about buying subscriptions at %s — "
                                      "delivery time, payments, warranty and support." % _brand_name()),
                           jsonld=_jsonld_faq(faqs), **_ctx())


@bp.route("/contact")
def contact():
    return render_template("public/contact.html", page_title="Contact",
                           meta_desc=("Contact %s support on Telegram — we reply 24×7 and help with "
                                      "orders, payments and warranty." % _brand_name()),
                           jsonld="", **_ctx())


@bp.route("/terms")
def terms():
    return render_template("public/legal.html", page_title="Terms of Service",
                           body_key="terms",
                           meta_desc="Terms of Service for %s." % _brand_name(),
                           jsonld="", **_ctx())


@bp.route("/privacy")
def privacy():
    return render_template("public/legal.html", page_title="Privacy Policy",
                           body_key="privacy",
                           meta_desc="Privacy Policy for %s." % _brand_name(),
                           jsonld="", **_ctx())


@bp.route("/assets/logo")
def asset_logo():
    """Serve the website logo (public). Uses site_logo, else the Mini App brand_logo."""
    a = db.get_asset("site_logo") or db.get_asset("brand_logo")
    if a:
        resp = Response(a[1], mimetype=a[0])
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp
    fn = (db.get_setting("site_logo") or db.get_setting("brand_logo") or "").strip()
    if fn and fn != "db":
        for p in (fn, os.path.join(BASE_DIR, fn)):
            if os.path.exists(p):
                resp = send_file(p)
                resp.headers["Cache-Control"] = "public, max-age=300"
                return resp
    return Response(status=404)


@bp.route("/assets/product/<int:pid>")
def asset_product(pid):
    """Serve an admin-uploaded product image (public). Stored in the DB so it
    survives redeploys; also used by the website + Mini App product cards."""
    a = db.get_asset("prod_img_%d" % pid)
    if a:
        resp = Response(a[1], mimetype=a[0])
        resp.headers["Cache-Control"] = "public, max-age=300"
        return resp
    # Fallback: a file written on the volume (bot photo path)
    row = db.get_product(pid) if hasattr(db, "get_product") else None
    fn = (row.get("image_file") if row else "") or ""
    if fn:
        for p in (fn, os.path.join(BASE_DIR, fn)):
            if os.path.exists(p):
                resp = send_file(p)
                resp.headers["Cache-Control"] = "public, max-age=300"
                return resp
    return Response(status=404)


@bp.route("/robots.txt")
def robots():
    base = _site_url_base()
    txt = ("User-agent: *\n"
           "Allow: /\n"
           "Disallow: /admin\n"
           "Disallow: /webapp\n"
           "Disallow: /upi\n"
           "Disallow: /reseller\n"
           "\n"
           "Sitemap: %s/sitemap.xml\n" % base)
    return Response(txt, mimetype="text/plain")


@bp.route("/sitemap.xml")
def sitemap():
    base = _site_url_base()
    today = time.strftime("%Y-%m-%d")
    urls = [("/", "1.0", "daily"), ("/products", "0.9", "daily"),
            ("/about", "0.5", "monthly"), ("/faq", "0.6", "monthly"),
            ("/contact", "0.5", "monthly"), ("/terms", "0.3", "yearly"),
            ("/privacy", "0.3", "yearly")]
    rows = []
    for loc, pri, freq in urls:
        rows.append("<url><loc>%s%s</loc><changefreq>%s</changefreq>"
                    "<priority>%s</priority><lastmod>%s</lastmod></url>"
                    % (base, loc, freq, pri, today))
    for p in _pub_products():
        rows.append("<url><loc>%s/product/%d/%s</loc><changefreq>weekly</changefreq>"
                    "<priority>0.7</priority><lastmod>%s</lastmod></url>"
                    % (base, p["id"], p["slug"], today))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n%s\n</urlset>'
           % "\n".join(rows))
    return Response(xml, mimetype="application/xml")


# ── JSON-LD structured data (rich results) ───────────────────────────────────────
def _j(obj):
    # Escape the three characters that could break out of the <script> element
    # (a product name/description containing "</script>" or "<!--"). Keeps valid
    # JSON while preventing stored-XSS via product data injected into JSON-LD.
    payload = (json.dumps(obj, ensure_ascii=False)
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return '<script type="application/ld+json">%s</script>' % payload


def _jsonld_org():
    base = _site_url_base()
    o = {"@context": "https://schema.org", "@type": "Organization",
         "name": _brand_name(), "url": base}
    if _logo_url():
        o["logo"] = _logo_url()
    if _bot_url():
        o["sameAs"] = [_bot_url()]
    return _j(o)


def _jsonld_website():
    base = _site_url_base()
    return _j({"@context": "https://schema.org", "@type": "WebSite",
               "name": _brand_name(), "url": base,
               "potentialAction": {"@type": "SearchAction",
                                   "target": base + "/products?cat={search_term_string}",
                                   "query-input": "required name=search_term_string"}})


def _jsonld_product(p, desc):
    base = _site_url_base()
    offer = {"@type": "Offer", "priceCurrency": "INR", "price": str(p["price"]),
             "availability": "https://schema.org/InStock",
             "url": "%s/product/%d/%s" % (base, p["id"], p["slug"])}
    o = {"@context": "https://schema.org", "@type": "Product",
         "name": p["name"], "description": desc,
         "category": p["category_name"], "brand": {"@type": "Brand", "name": _brand_name()},
         "offers": offer}
    if p["logo"]:
        o["image"] = p["logo"]
    return _j(o)


def _jsonld_itemlist(prods):
    base = _site_url_base()
    items = [{"@type": "ListItem", "position": i + 1,
              "url": "%s/product/%d/%s" % (base, p["id"], p["slug"]),
              "name": p["name"]} for i, p in enumerate(prods[:50])]
    return _j({"@context": "https://schema.org", "@type": "ItemList",
               "itemListElement": items})


def _jsonld_faq(faqs):
    return _j({"@context": "https://schema.org", "@type": "FAQPage",
               "mainEntity": [{"@type": "Question", "name": q,
                               "acceptedAnswer": {"@type": "Answer", "text": a}}
                              for q, a in faqs]})


def _faq_items():
    b = _brand_name()
    sup = "@" + ((db.get_setting("brand_support") or ADMIN_CONTACT or "support").lstrip("@"))
    return [
        ("How fast is delivery?",
         "Most products are delivered instantly after payment. Manual items are delivered "
         "within minutes by our team, 24×7."),
        ("Are the accounts genuine?",
         "Yes. %s provides genuine subscriptions and licenses. Every order includes support "
         "and warranty for the stated duration." % b),
        ("What payment methods do you accept?",
         "We accept UPI (GPay, PhonePe, Paytm), Binance/USDT and PayPal. Payments are "
         "auto-verified for instant delivery."),
        ("What if I face an issue with my order?",
         "Contact us on Telegram at %s. We reply 24×7 and resolve issues quickly, including "
         "replacements within the warranty period." % sup),
        ("How do I place an order?",
         "Browse products here, then tap “Buy on Telegram” to complete checkout securely "
         "inside our Telegram bot."),
    ]
