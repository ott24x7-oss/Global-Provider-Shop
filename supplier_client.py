"""supplier_client.py — connect THIS bot, as a reseller, to ANOTHER provider's API.

A provider shares a connection code:
    conn_<base64({"k": <api_key>, "u": <base_url>})>
We decode it and call <base_url>/<endpoint> with `Authorization: Bearer <key>`:
    GET  /products   -> {"success": true, "products": [{id, name_en, your_price(USD), stock, is_manual, ...}]}
    GET  /balance    -> {"success": true, "balance": <usd>}
    POST /purchase   -> {"success": true, "codes": [...], "new_balance": <usd>}  |  {"error": "..."}
    GET  /orders
A local product links to a remote one via its stock_file marker:
    "supplier:<remote_id>:<count>"
"""
import base64
import json
import re
import urllib.request
import urllib.error

TIMEOUT = 20

# Provider price can arrive under many field names and as a string with a currency
# symbol/commas. Try these in order and parse robustly so a missing/oddly-named field
# doesn't silently become 0 (which floored every imported price to the ₹1 minimum).
_PRICE_FIELDS = ("your_price", "your_cost", "cost", "price_usd", "usd_price", "usd",
                 "sale_price", "wholesale_price", "reseller_price", "price",
                 "retail_price", "retail", "amount")


def _to_float(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.\-]", "", str(v).replace(",", "").strip())   # strip $, ₹, USD, etc.
    if s in ("", "-", ".", "-.", ".-"):
        return None
    try:
        return float(s)
    except Exception:
        return None


def cost_of(product):
    """(amount, field_name) for a provider product's per-unit cost — trying common
    field names and parsing string/currency values. (None, None) if nothing usable."""
    if not isinstance(product, dict):
        return None, None
    for f in _PRICE_FIELDS:
        if f in product:
            val = _to_float(product.get(f))
            if val is not None and val > 0:
                return val, f
    return None, None


def is_usd_provider(url):
    """True when the provider quotes prices in USD (an external panel), False when in INR
    (this bot's own reseller API). Decided by the auto-detected endpoint prefix:
    '/reseller/…' → INR; plain '/…' or '/api/…' → USD."""
    base = (url or "").rstrip("/")
    return _PREFIX_CACHE.get(base, "") != "reseller/"


def decode_conn(code):
    """conn_<base64 json {k,u}> -> (url, key) or (None, None)."""
    raw = (code or "").strip()
    if raw.lower().startswith("conn_"):
        raw = raw[5:]
    raw = raw.strip()
    for dec in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            padded = raw + "=" * (-len(raw) % 4)
            data = json.loads(dec(padded).decode("utf-8"))
            url = str(data.get("u") or "").strip().rstrip("/")
            key = str(data.get("k") or "").strip()
            if url and key:
                return url, key
        except Exception:
            continue
    return None, None


def _norm(res):
    """Normalize provider responses so callers can rely on res['ok']."""
    if isinstance(res, dict) and "ok" not in res:
        res["ok"] = bool(res["success"]) if "success" in res else ("error" not in res)
    return res


_PREFIX_CACHE = {}   # base_url -> working endpoint prefix:
                     #   "reseller/"  this bot's OWN reseller API  (/reseller/<ep>, {ok}, prices in INR)
                     #   ""           external providers           (/<ep>,          {success}, prices in USD)


def _http(full, key, method, payload):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(full, data=body, method=method)
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            txt = resp.read().decode("utf-8", "ignore")
            status = getattr(resp, "status", 200) or 200
        res = _norm(json.loads(txt) if txt.strip() else {"ok": True})
        res["_status"] = status
        return res
    except urllib.error.HTTPError as e:
        try:
            res = _norm(json.loads(e.read().decode("utf-8", "ignore")))   # provider may send JSON errors
        except Exception:
            res = {"ok": False, "error": "http_%d" % e.code, "message": "Provider returned HTTP %d" % e.code}
        res["ok"] = False
        res["_status"] = e.code      # keep the REAL status so _call can detect a wrong route
        return res
    except Exception as e:
        return {"ok": False, "error": "network", "message": str(e), "_status": 0}


def _call(url, key, method, endpoint, payload=None):
    """Call the provider, auto-detecting the endpoint style: /reseller/<ep> (this bot's
    own reseller API), plain /<ep>, or /api/<ep>. A 404/405 means the route doesn't
    exist in that style (even when the provider returns the 404 as a JSON body), so we
    try the next style. The working style is cached per base URL. Always returns a
    dict with res['ok'] set."""
    base = url.rstrip("/")
    endpoint = endpoint.lstrip("/")
    prefixes = [_PREFIX_CACHE[base]] if base in _PREFIX_CACHE else ["reseller/", "", "api/"]
    res = {"ok": False, "error": "no_response", "message": "No response from provider."}
    for pfx in prefixes:
        res = _http(base + "/" + pfx + endpoint, key, method, payload)
        if isinstance(res, dict) and res.get("_status") in (404, 405):
            continue   # route not found in this style — try the next
        _PREFIX_CACHE[base] = pfx
        return res
    return res


def check(url, key):
    """Validate the connection (this API has no check endpoint — use /balance)."""
    return _call(url, key, "GET", "balance")


def balance(url, key):
    """GET /balance -> {success, balance} (USD)."""
    return _call(url, key, "GET", "balance")


def products(url, key):
    """GET /products -> (list_of_products, raw_response)."""
    r = _call(url, key, "GET", "products")
    if isinstance(r, dict) and isinstance(r.get("products"), list):
        return r["products"], r
    return [], (r if isinstance(r, dict) else {"ok": False, "error": "bad_response"})


def purchase(url, key, product_id, qty=1, buyer_info=""):
    """POST purchase. Sends both `qty` and `quantity` so it works whether the provider
    reads `qty` (external) or `quantity` (this bot's reseller API). Returns
    {ok/success, codes|delivery_payload, ...} | {error}."""
    return _call(url, key, "POST", "purchase",
                 {"product_id": str(product_id), "qty": int(qty), "quantity": int(qty),
                  "buyer_info": buyer_info or ""})


# ── Imported-product helpers (a local product links to a remote one via its
#    stock_file marker "supplier:<remote_id>:<count>") ──
def markup_price(cost, pct):
    """Sell price = cost + markup %, rounded, min 1."""
    try:
        return max(1, int(round(float(cost) * (1.0 + float(pct) / 100.0))))
    except Exception:
        try:
            return max(1, int(cost))
        except Exception:
            return 1


def parse_ref(stock_file):
    """'supplier:<remote_id>:<count>' -> remote_id (str) or None."""
    s = str(stock_file or "")
    if not s.startswith("supplier:"):
        return None
    parts = s.split(":")
    return parts[1] if len(parts) > 1 and parts[1] else None


def fulfill(stock_file, qty=1, buyer_info=""):
    """Deliver a supplier-backed product: order it from the provider and return the
    codes. Returns [] on ANY failure (the caller then leaves the order pending — it
    never delivers a placeholder). Blocking — call via run_in_executor from async code."""
    import database as db
    rid = parse_ref(stock_file)
    if rid is None:
        return []
    conn = db.get_supplier_conn()
    if not conn or not conn.get("enabled"):
        return []
    res = purchase(conn["url"], conn["key"], rid, qty, buyer_info)
    if not isinstance(res, dict) or not res.get("ok"):
        return []
    codes = res.get("codes") or res.get("delivery_payload") or res.get("keys") or []
    if isinstance(codes, str):
        codes = [c for c in codes.splitlines() if c.strip()]
    if not isinstance(codes, list):
        return []
    return [str(c) for c in codes if str(c).strip()][:qty]
