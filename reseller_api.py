"""Secure reseller API credentials, catalog visibility, and purchase helpers."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

import database as db
import stock_manager as sm
import supplier_client
from config import CATEGORIES, ADMIN_IDS
from helpers import fmt_price
from product_visuals import getProductEmoji

MASTER_SECRET = os.environ.get("RESELLER_API_SECRET") or os.environ.get("WEB_SECRET_KEY") or os.environ.get("BOT_TOKEN") or "change-this-reseller-secret"
TOKEN_PREFIX = "rs_live"
_RATE_BUCKET: dict[str, list[float]] = {}

# Reseller IDs that are never balance-gated. The owner's own storefront buys from the
# owner's own bot, so there is no wholesale cost to charge against a prepaid balance.
# Defaults to the bot admins; extend with UNLIMITED_RESELLER_IDS (comma-separated IDs).
_UNLIMITED_RESELLERS = set(ADMIN_IDS) | {
    int(x) for x in os.environ.get("UNLIMITED_RESELLER_IDS", "").split(",") if x.strip().isdigit()
}


def is_unlimited_reseller(reseller_id) -> bool:
    """True for reseller accounts that bypass the prepaid-balance gate (owner store)."""
    return reseller_id in _UNLIMITED_RESELLERS


def _conn():
    return db.get_db()


def ensure_schema() -> None:
    conn = _conn()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_api_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reseller_id INTEGER NOT NULL,
        token_prefix TEXT NOT NULL UNIQUE,
        token_hash TEXT NOT NULL UNIQUE,
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT (datetime('now')),
        last_used_at TEXT,
        rotated_at TEXT,
        disabled_at TEXT,
        created_by INTEGER,
        note TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_product_settings (
        reseller_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        visible INTEGER DEFAULT 1,
        price_override INTEGER,
        category_override TEXT,
        label_override TEXT,
        emoji_override TEXT,
        show_stock INTEGER DEFAULT 1,
        updated_at TEXT DEFAULT (datetime('now')),
        PRIMARY KEY (reseller_id, product_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reseller_id INTEGER NOT NULL,
        order_id INTEGER,
        product_id INTEGER,
        product_name TEXT,
        qty INTEGER DEFAULT 1,
        amount_charged INTEGER DEFAULT 0,
        supplier_cost INTEGER DEFAULT 0,
        margin INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending',
        delivery_type TEXT,
        buyer_info TEXT,
        delivery_payload TEXT,
        created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_balance_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reseller_id INTEGER NOT NULL,
        amount INTEGER NOT NULL,
        reason TEXT,
        order_id INTEGER,
        created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_type TEXT,
        actor_id TEXT,
        action TEXT NOT NULL,
        result TEXT,
        ip TEXT,
        user_agent TEXT,
        details TEXT,
        created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reseller_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        title TEXT,
        body TEXT,
        read_at TEXT,
        created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_bot_connections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reseller_id INTEGER NOT NULL,
        bot_username TEXT,
        bot_token_hint TEXT,
        status TEXT DEFAULT 'active',
        last_seen_at TEXT,
        created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS supplier_products (
        product_id INTEGER PRIMARY KEY,
        synced_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS supplier_inventory (
        product_id INTEGER PRIMARY KEY,
        stock_count INTEGER DEFAULT 0,
        synced_at TEXT DEFAULT (datetime('now')))""")
    for idx in [
        "idx_reseller_tokens_reseller ON reseller_api_tokens(reseller_id)",
        "idx_reseller_tokens_hash ON reseller_api_tokens(token_hash)",
        "idx_reseller_settings_reseller ON reseller_product_settings(reseller_id)",
        "idx_reseller_orders_reseller ON reseller_orders(reseller_id)",
        "idx_audit_actor ON audit_logs(actor_type,actor_id)",
    ]:
        c.execute("CREATE INDEX IF NOT EXISTS " + idx)
    conn.commit()


def _hash_token(token: str) -> str:
    return hmac.new(MASTER_SECRET.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def _new_token() -> tuple[str, str]:
    token_id = secrets.token_urlsafe(8).replace("-", "").replace("_", "")[:10]
    secret = secrets.token_urlsafe(32).replace("-", "").replace("_", "")
    token = f"{TOKEN_PREFIX}_{token_id}_{secret}"
    return token, f"{TOKEN_PREFIX}_{token_id}"


def audit(action: str, result: str, reseller_id: int | str | None = None, details: Any = None, ip: str | None = None, user_agent: str | None = None) -> None:
    ensure_schema()
    payload = details if isinstance(details, str) else json.dumps(details or {}, ensure_ascii=False)
    _conn().execute(
        "INSERT INTO audit_logs(actor_type,actor_id,action,result,ip,user_agent,details) VALUES(?,?,?,?,?,?,?)",
        ("reseller" if reseller_id else "system", str(reseller_id or ""), action, result, ip, user_agent, payload[:4000]),
    )
    _conn().commit()


def get_reseller(uid: int) -> dict[str, Any] | None:
    r = db.get_reseller(uid)
    if not r or not r.get("approved"):
        return None
    return r


def get_active_token(uid: int) -> dict[str, Any] | None:
    ensure_schema()
    c = _conn().cursor()
    c.execute("SELECT * FROM reseller_api_tokens WHERE reseller_id=? ORDER BY id DESC", (uid,))
    for row in c.fetchall():
        d = dict(row)
        if d.get("status") == "active" and not d.get("disabled_at"):
            return d
    return None


def token_status(uid: int) -> dict[str, Any]:
    ensure_schema()
    c = _conn().cursor()
    c.execute("SELECT * FROM reseller_api_tokens WHERE reseller_id=? ORDER BY id DESC LIMIT 1", (uid,))
    row = c.fetchone()
    if not row:
        return {"exists": False, "status": "missing"}
    d = dict(row)
    return {"exists": True, **d}


def rotate_token(uid: int, created_by: int | None = None) -> str:
    ensure_schema()
    token, prefix = _new_token()
    token_hash = _hash_token(token)
    conn = _conn()
    conn.execute("UPDATE reseller_api_tokens SET status='rotated', rotated_at=datetime('now') WHERE reseller_id=? AND status='active'", (uid,))
    conn.execute(
        "INSERT INTO reseller_api_tokens(reseller_id,token_prefix,token_hash,status,created_by) VALUES(?,?,?,?,?)",
        (uid, prefix, token_hash, "active", created_by),
    )
    conn.commit()
    audit("token.rotate", "success", uid, {"prefix": prefix})
    return token


def disable_token(uid: int) -> bool:
    ensure_schema()
    conn = _conn()
    conn.execute("UPDATE reseller_api_tokens SET status='disabled', disabled_at=datetime('now') WHERE reseller_id=? AND status='active'", (uid,))
    conn.commit()
    audit("token.disable", "success", uid)
    return True


def authenticate(token: str | None, ip: str | None = None, user_agent: str | None = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    ensure_schema()
    if not token:
        audit("auth", "missing", details={"reason": "missing_token"}, ip=ip, user_agent=user_agent)
        return None, {"ok": False, "error": "missing_token", "message": "API token is required."}
    if not _allow_rate(token):
        audit("auth", "rate_limited", details={"prefix": token[:20]}, ip=ip, user_agent=user_agent)
        return None, {"ok": False, "error": "rate_limited", "message": "Too many requests."}
    token_hash = _hash_token(token)
    c = _conn().cursor()
    c.execute("""SELECT t.*, r.approved, u.credits, u.first_name, u.username
                 FROM reseller_api_tokens t
                 JOIN resellers r ON r.user_id=t.reseller_id
                 LEFT JOIN users u ON u.user_id=t.reseller_id
                 WHERE t.token_hash=?""", (token_hash,))
    row = c.fetchone()
    if not row:
        audit("auth", "invalid", details={"prefix": token[:20]}, ip=ip, user_agent=user_agent)
        return None, {"ok": False, "error": "invalid_token", "message": "Invalid reseller token."}
    d = dict(row)
    if d.get("status") != "active" or d.get("disabled_at"):
        audit("auth", "disabled", d["reseller_id"], {"status": d.get("status")}, ip, user_agent)
        return None, {"ok": False, "error": "token_disabled", "message": "Reseller API token is disabled."}
    if not d.get("approved"):
        audit("auth", "reseller_disabled", d["reseller_id"], ip=ip, user_agent=user_agent)
        return None, {"ok": False, "error": "reseller_disabled", "message": "Reseller account is not approved."}
    _conn().execute("UPDATE reseller_api_tokens SET last_used_at=datetime('now') WHERE id=?", (d["id"],))
    _conn().execute("""INSERT INTO reseller_bot_connections(reseller_id,status,last_seen_at)
                       VALUES(?,'active',datetime('now'))""", (d["reseller_id"],))
    _conn().commit()
    return d, {"ok": True}


def _allow_rate(token: str, limit: int = 120, window: int = 60) -> bool:
    now = time.time()
    key = hashlib.sha1(token.encode("utf-8")).hexdigest()
    bucket = [t for t in _RATE_BUCKET.get(key, []) if t > now - window]
    if len(bucket) >= limit:
        _RATE_BUCKET[key] = bucket
        return False
    bucket.append(now)
    _RATE_BUCKET[key] = bucket
    return True


def visible_setting(reseller_id: int, product_id: int) -> dict[str, Any]:
    ensure_schema()
    c = _conn().cursor()
    c.execute("SELECT * FROM reseller_product_settings WHERE reseller_id=? AND product_id=?", (reseller_id, product_id))
    row = c.fetchone()
    if row:
        return dict(row)
    return {"reseller_id": reseller_id, "product_id": product_id, "visible": 1, "price_override": None, "category_override": None, "label_override": None, "emoji_override": None, "show_stock": 1}


def set_product_setting(reseller_id: int, product_id: int, **updates: Any) -> None:
    ensure_schema()
    cur = visible_setting(reseller_id, product_id)
    cur.update({k: v for k, v in updates.items() if k in cur or k in {"visible", "price_override", "category_override", "label_override", "emoji_override", "show_stock"}})
    _conn().execute(
        """INSERT OR REPLACE INTO reseller_product_settings
           (reseller_id,product_id,visible,price_override,category_override,label_override,emoji_override,show_stock,updated_at)
           VALUES(?,?,?,?,?,?,?,?,datetime('now'))""",
        (reseller_id, product_id, int(cur.get("visible", 1)), cur.get("price_override"), cur.get("category_override"), cur.get("label_override"), cur.get("emoji_override"), int(cur.get("show_stock", 1))),
    )
    _conn().commit()


def toggle_product(reseller_id: int, product_id: int) -> bool:
    cur = visible_setting(reseller_id, product_id)
    new_value = 0 if int(cur.get("visible", 1)) else 1
    set_product_setting(reseller_id, product_id, visible=new_value)
    audit("product.visibility", "success", reseller_id, {"product_id": product_id, "visible": new_value})
    return bool(new_value)


def effective_reseller_price(product: dict[str, Any], reseller: dict[str, Any] | None, setting: dict[str, Any] | None = None) -> int:
    if setting and setting.get("price_override") not in (None, ""):
        return int(setting["price_override"])
    disc = int((reseller or {}).get("discount_pct", 20))
    return db.get_effective_reseller_price(product["id"], product["price"], disc)


def product_payload(product: dict[str, Any], reseller: dict[str, Any], include_hidden: bool = False) -> dict[str, Any] | None:
    setting = visible_setting(reseller["user_id"], product["id"])
    if not include_hidden and not int(setting.get("visible", 1)):
        return None
    stock = sm.get_stock_count(product.get("stock_file") or "") if product.get("delivery_type") == "auto" else None
    show_stock = int(setting.get("show_stock", 1))
    label = setting.get("label_override") or product.get("name")
    emoji = setting.get("emoji_override") or getProductEmoji(product)
    return {
        "id": product["id"],
        "name": label,
        "supplier_name": product.get("name"),
        "emoji": emoji,
        "category": setting.get("category_override") or product.get("category", "other"),
        "description": product.get("description") or "",
        "delivery_type": product.get("delivery_type"),
        "price": effective_reseller_price(product, reseller, setting),
        "retail_price": product.get("price", 0),
        "visible": bool(int(setting.get("visible", 1))),
        "stock": stock if show_stock else None,
        "stock_visible": bool(show_stock),
        "in_stock": True if stock is None else stock > 0,
        "activation_guide": product.get("activation_guide") or "",
    }


def reseller_products(reseller_id: int, include_hidden: bool = False) -> list[dict[str, Any]]:
    reseller = db.get_reseller(reseller_id)
    if not reseller:
        return []
    items = []
    for p in db.get_products(force=True):
        payload = product_payload(p, reseller, include_hidden=include_hidden)
        if payload:
            items.append(payload)
    return items


def reseller_summary(reseller_id: int) -> dict[str, Any]:
    reseller = db.get_reseller(reseller_id) or {"user_id": reseller_id, "discount_pct": 20}
    user = db.get_user(reseller_id) or {}
    products = reseller_products(reseller_id, include_hidden=True)
    visible = [p for p in products if p["visible"]]
    c = _conn().cursor()
    c.execute("SELECT COUNT(*), COALESCE(SUM(amount_charged),0) FROM reseller_orders WHERE reseller_id=?", (reseller_id,))
    row = c.fetchone()
    token = token_status(reseller_id)
    return {
        "reseller_id": reseller_id,
        "name": user.get("first_name") or str(reseller_id),
        "username": user.get("username"),
        "balance": int(user.get("credits") or 0),
        "discount_pct": int(reseller.get("discount_pct") or 20),
        "active_products": len(visible),
        "total_products": len(products),
        "total_orders": int(row[0] or 0),
        "total_spent": int(row[1] or 0),
        "token_status": token.get("status"),
        "token_prefix": token.get("token_prefix", ""),
        "token_last_used_at": token.get("last_used_at"),
    }


def recent_orders(reseller_id: int, filter_name: str = "30d", limit: int = 30) -> list[dict[str, Any]]:
    where = "WHERE reseller_id=?"
    args: list[Any] = [reseller_id]
    if filter_name == "today":
        where += " AND date(created_at)=date('now')"
    elif filter_name == "7d":
        where += " AND created_at >= datetime('now','-7 days')"
    elif filter_name == "30d":
        where += " AND created_at >= datetime('now','-30 days')"
    elif filter_name in {"failed", "refunded", "delivered"}:
        where += " AND status=?"
        args.append(filter_name)
    c = _conn().cursor()
    c.execute(f"SELECT * FROM reseller_orders {where} ORDER BY created_at DESC LIMIT ?", (*args, limit))
    return [dict(r) for r in c.fetchall()]


def categories_payload() -> list[dict[str, Any]]:
    return [{"key": k, "name": v.get("name", k), "emoji": v.get("emoji", "")} for k, v in CATEGORIES.items()]


def purchase(reseller_id: int, product_id: int, qty: int, buyer_info: Any = None) -> tuple[int, dict[str, Any]]:
    ensure_schema()
    qty = max(1, min(int(qty or 1), 100))
    reseller = db.get_reseller(reseller_id)
    product = db.get_product(product_id)
    if not reseller or not reseller.get("approved"):
        audit("purchase", "reseller_disabled", reseller_id)
        return 403, {"ok": False, "error": "reseller_disabled", "message": "Reseller is not active."}
    if not product or not product.get("active", 1):
        audit("purchase", "product_not_found", reseller_id, {"product_id": product_id})
        return 404, {"ok": False, "error": "product_not_found", "message": "Product is not available."}
    setting = visible_setting(reseller_id, product_id)
    if not int(setting.get("visible", 1)):
        audit("purchase", "product_hidden", reseller_id, {"product_id": product_id})
        return 403, {"ok": False, "error": "product_hidden", "message": "Product is hidden for this reseller."}
    price = effective_reseller_price(product, reseller, setting)
    total = price * qty
    user = db.get_user(reseller_id) or {}
    unlimited = is_unlimited_reseller(reseller_id)
    if not unlimited and int(user.get("credits") or 0) < total:
        audit("purchase", "insufficient_balance", reseller_id, {"product_id": product_id, "amount": total})
        return 402, {"ok": False, "error": "insufficient_balance", "message": "Reseller balance is insufficient.", "required": total, "balance": int(user.get("credits") or 0)}
    stock = sm.get_stock_count(product.get("stock_file") or "") if product.get("delivery_type") == "auto" else None
    if stock is not None and stock < qty:
        audit("purchase", "out_of_stock", reseller_id, {"product_id": product_id, "requested": qty, "stock": stock})
        return 409, {"ok": False, "error": "out_of_stock", "message": "Not enough stock.", "stock": stock}

    if not unlimited:
        db.deduct_credits(reseller_id, total, f"Reseller API Order:{product['name']} x{qty}")
    delivered_items: list[str] = []
    if str(product.get("stock_file") or "").startswith("supplier:"):
        delivered_items = supplier_client.fulfill(product.get("stock_file"), qty)
    elif product.get("delivery_type") == "auto":
        delivered_items = sm.pop_stock_multi(product.get("stock_file") or "", qty)
    delivered = len(delivered_items)
    status = "delivered" if product.get("delivery_type") == "auto" and delivered == qty else "pending"
    delivery_payload = "\n".join(delivered_items) if delivered_items else None
    order_id = db.create_order(reseller_id, product_id, product["name"], total, qty, delivered, delivery_payload, status, is_reseller=1)
    margin = max(0, (product.get("price", 0) * qty) - total)
    _conn().execute(
        """INSERT INTO reseller_orders(reseller_id,order_id,product_id,product_name,qty,amount_charged,supplier_cost,margin,status,delivery_type,buyer_info,delivery_payload)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (reseller_id, order_id, product_id, product["name"], qty, total, product.get("price", 0) * qty, margin, status, product.get("delivery_type"), json.dumps(buyer_info or {}, ensure_ascii=False), delivery_payload),
    )
    if not unlimited:
        _conn().execute("INSERT INTO reseller_balance_ledger(reseller_id,amount,reason,order_id) VALUES(?,?,?,?)", (reseller_id, -total, "api_purchase", order_id))
    _conn().commit()
    audit("purchase", "success", reseller_id, {"order_id": order_id, "product_id": product_id, "qty": qty, "amount": total})
    return 200, {
        "ok": True,
        "order_id": order_id,
        "status": status,
        "product_id": product_id,
        "product_name": product["name"],
        "quantity": qty,
        "amount_charged": total,
        "formatted_amount": fmt_price(total),
        "delivery_type": product.get("delivery_type"),
        "delivered_qty": delivered,
        "delivery_payload": delivered_items,
        "balance": int((db.get_user(reseller_id) or {}).get("credits") or 0),
    }


def public_base_url() -> str:
    return os.environ.get("PUBLIC_BASE_URL") or os.environ.get("WEBAPP_URL", "").replace("/webapp", "") or "https://your-domain.example"
