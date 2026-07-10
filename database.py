"""
Database v7 — INR-first, reseller tables, bulk product support
"""
import sqlite3, os, threading, time
from config import DATABASE_FILE, DEFAULT_PRODUCTS, ADMIN_IDS, ADMIN_UNLIMITED_BALANCE

_local = threading.local()

def get_db():
    if not hasattr(_local,"conn") or _local.conn is None:
        os.makedirs(os.path.dirname(DATABASE_FILE), exist_ok=True)
        conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=20000")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA mmap_size=268435456")
        conn.execute("PRAGMA busy_timeout=5000")
        _local.conn = conn
    return _local.conn

_write_lock = threading.Lock()

def _exec(sql, params=()):
    with _write_lock:
        conn = get_db(); conn.execute(sql,params); conn.commit()

# ── Cache ──
class _Cache:
    def __init__(self, ttl=30):
        self._d={}; self._t={}; self._ttl=ttl; self._lk=threading.Lock()
    def get(self,k):
        with self._lk:
            if k in self._d and (time.time()-self._t.get(k,0))<self._ttl: return self._d[k]
            return None
    def set(self,k,v):
        with self._lk: self._d[k]=v; self._t[k]=time.time()
    def delete(self,k):
        with self._lk: self._d.pop(k,None); self._t.pop(k,None)
    def clear(self):
        with self._lk: self._d.clear(); self._t.clear()

_user_cache    = _Cache(ttl=120)
_product_cache = _Cache(ttl=60)
_stats_cache   = _Cache(ttl=45)
_order_cache   = _Cache(ttl=20)
_pm_cache      = _Cache(ttl=120)
_reseller_cache= _Cache(ttl=60)



# ══════════════════════════════════════════════════
# CUSTOM CATEGORIES
# ══════════════════════════════════════════════════
def get_custom_categories():
    c = get_db().cursor()
    c.execute("SELECT * FROM custom_categories ORDER BY sort_order, key")
    return {r["key"]: {"name": r["name"], "emoji": r["emoji"], "custom": True}
            for r in c.fetchall()}

def get_all_categories():
    """Returns built-in + custom categories merged."""
    from config import CATEGORIES
    cats = dict(CATEGORIES)
    cats.update(get_custom_categories())
    return cats

def add_custom_category(key, name, emoji="📦"):
    _exec("INSERT OR REPLACE INTO custom_categories(key,name,emoji) VALUES(?,?,?)",
          (key.lower().strip(), name.strip(), emoji))

def rename_category(key, new_name, new_emoji=None):
    """Rename built-in or custom category name."""
    if new_emoji:
        _exec("INSERT OR REPLACE INTO custom_categories(key,name,emoji) VALUES(?,?,?)",
              (key, new_name, new_emoji))
    else:
        _exec("INSERT OR REPLACE INTO custom_categories(key,name,emoji) VALUES(?,?,?)",
              (key, new_name, "📦"))
    _inv_prod()

def delete_custom_category(key, reassign_to="other"):
    """Delete custom category and move products to other."""
    _exec("UPDATE products SET category=? WHERE category=?", (reassign_to, key))
    _exec("DELETE FROM custom_categories WHERE key=?", (key,))
    _inv_prod()

# ===================================================
# FORCE-JOIN CHANNELS
# ===================================================
def get_force_channels(active_only=False):
    c = get_db().cursor()
    if active_only:
        c.execute("SELECT * FROM force_channels WHERE active=1 ORDER BY sort_order, id")
    else:
        c.execute("SELECT * FROM force_channels ORDER BY sort_order, id")
    return [dict(r) for r in c.fetchall()]

def get_force_channel(cid):
    c = get_db().cursor()
    c.execute("SELECT * FROM force_channels WHERE id=?", (cid,))
    r = c.fetchone()
    return dict(r) if r else None

def add_force_channel(chat_id, title, invite_link):
    _exec("INSERT OR REPLACE INTO force_channels(chat_id,title,invite_link,active) VALUES(?,?,?,1)",
          (str(chat_id).strip(), (title or "").strip(), (invite_link or "").strip()))

def delete_force_channel(cid):
    _exec("DELETE FROM force_channels WHERE id=?", (cid,))

def toggle_force_channel(cid):
    _exec("UPDATE force_channels SET active=1-active WHERE id=?", (cid,))

# Bot settings (key-value)
_settings_cache = None
_settings_loaded_at = 0.0
_SETTINGS_TTL = 20  # seconds — lets web-admin edits reach the bot process without a restart

def _load_settings():
    global _settings_cache, _settings_loaded_at
    c = get_db().cursor()
    c.execute("SELECT key, value FROM bot_settings")
    _settings_cache = {r["key"]: r["value"] for r in c.fetchall()}
    _settings_loaded_at = time.time()

def get_setting(key, default=None):
    global _settings_cache
    if _settings_cache is None or (time.time() - _settings_loaded_at) > _SETTINGS_TTL:
        try: _load_settings()
        except Exception:
            if _settings_cache is None: return default
    v = _settings_cache.get(key)
    return v if v is not None else default

def set_setting(key, value):
    _exec("INSERT OR REPLACE INTO bot_settings(key,value) VALUES(?,?)", (key, str(value)))
    if _settings_cache is not None:
        _settings_cache[key] = str(value)

def delete_setting(key):
    _exec("DELETE FROM bot_settings WHERE key=?", (key,))
    if _settings_cache is not None:
        _settings_cache.pop(key, None)

# ── Binary assets (logos) — persisted in the DB so they survive redeploys ──
def set_asset(name, mime, data):
    with _write_lock:
        conn = get_db()
        conn.execute("INSERT OR REPLACE INTO assets(name,mime,data,updated_at) VALUES(?,?,?,datetime('now'))",
                     (name, mime, sqlite3.Binary(data)))
        conn.commit()

def get_asset(name):
    """Return (mime, bytes) for a stored asset, or None if absent."""
    try:
        row = get_db().execute("SELECT mime, data FROM assets WHERE name=?", (name,)).fetchone()
    except Exception:
        return None
    if not row or row["data"] is None:
        return None
    return (row["mime"] or "application/octet-stream", bytes(row["data"]))

def delete_asset(name):
    _exec("DELETE FROM assets WHERE name=?", (name,))

# ── Supplier connection (this bot resells ANOTHER provider's catalog via their API) ──
def get_supplier_conn():
    """Stored upstream-provider connection {url,key,name,enabled} or None."""
    import json as _json
    raw = get_setting("supplier_conn", "")
    if not raw:
        return None
    try:
        d = _json.loads(raw)
        return d if d.get("url") and d.get("key") else None
    except Exception:
        return None

def set_supplier_conn(url, key, name=""):
    import json as _json
    set_setting("supplier_conn", _json.dumps({"url": url, "key": key, "name": name or "", "enabled": 1}))

def set_supplier_enabled(enabled):
    import json as _json
    d = get_supplier_conn()
    if d:
        d["enabled"] = 1 if enabled else 0
        set_setting("supplier_conn", _json.dumps(d))

def clear_supplier_conn():
    delete_setting("supplier_conn")

# ── Brand icons (custom-emoji logos + unicode-emoji overrides for shop buttons) ──
def set_brand_logo(brand_key, emoji_id, label=None, kind="custom"):
    _exec("INSERT OR REPLACE INTO brand_logos(brand_key,emoji_id,label,kind,updated_at) "
          "VALUES(?,?,?,?,datetime('now'))", (str(brand_key), str(emoji_id), label, kind))

def get_brand_logos():
    """{brand_key: emoji_id} for custom-emoji LOGOS only (for icon_custom_emoji_id)."""
    try:
        c = get_db().cursor()
        c.execute("SELECT brand_key, emoji_id FROM brand_logos WHERE kind='custom'")
        return {r["brand_key"]: r["emoji_id"] for r in c.fetchall()}
    except Exception:
        return {}

def get_brand_emojis():
    """{brand_key: emoji} for unicode-emoji OVERRIDES only (label prefix)."""
    try:
        c = get_db().cursor()
        c.execute("SELECT brand_key, emoji_id FROM brand_logos WHERE kind='unicode'")
        return {r["brand_key"]: r["emoji_id"] for r in c.fetchall()}
    except Exception:
        return {}

def get_brand_logo_rows():
    c = get_db().cursor()
    c.execute("SELECT brand_key, emoji_id, label, COALESCE(kind,'custom') AS kind FROM brand_logos ORDER BY brand_key")
    return [dict(r) for r in c.fetchall()]

def delete_brand_logo(brand_key):
    _exec("DELETE FROM brand_logos WHERE brand_key=?", (str(brand_key),))

def clear_brand_logos():
    with _write_lock:
        conn = get_db()
        n = conn.execute("SELECT COUNT(*) FROM brand_logos").fetchone()[0]
        conn.execute("DELETE FROM brand_logos"); conn.commit()
    return n

# ── Inline button overrides (admin-set label + style/color by callback_data) ──
_button_override_cache = None
_button_override_loaded_at = 0.0

def get_button_overrides():
    """{callback_data: {'label':..., 'style':...}} — short TTL so web-admin edits reach the bot."""
    global _button_override_cache, _button_override_loaded_at
    if _button_override_cache is None or (time.time() - _button_override_loaded_at) > 20:
        try:
            c = get_db().cursor()
            c.execute("SELECT callback_data, label, style FROM button_overrides")
            _button_override_cache = {r["callback_data"]: {"label": r["label"], "style": r["style"]} for r in c.fetchall()}
            _button_override_loaded_at = time.time()
        except Exception:
            if _button_override_cache is None: _button_override_cache = {}
    return _button_override_cache

def set_button_override(callback_data, label=None, style=None):
    global _button_override_cache
    if not label and not style:
        delete_button_override(callback_data); return
    _exec("INSERT OR REPLACE INTO button_overrides(callback_data,label,style,updated_at) VALUES(?,?,?,datetime('now'))",
          (str(callback_data), label or None, style or None))
    _button_override_cache = None

def delete_button_override(callback_data):
    global _button_override_cache
    _exec("DELETE FROM button_overrides WHERE callback_data=?", (str(callback_data),))
    _button_override_cache = None

def clear_button_overrides():
    global _button_override_cache
    with _write_lock:
        conn = get_db(); conn.execute("DELETE FROM button_overrides"); conn.commit()
    _button_override_cache = None

# ── Custom payment links (admin-generated, unique-amount, IMAP auto-verified) ──
def create_payment_link(token, base_amount, amount, provider="upi", note="", amount_usd=None):
    _exec("INSERT INTO payment_links(token,base_amount,amount,amount_usd,provider,note) VALUES(?,?,?,?,?,?)",
          (str(token), float(base_amount), float(amount),
           (float(amount_usd) if amount_usd else None), provider, note or None))

def get_payment_link(token):
    c = get_db().cursor()
    c.execute("SELECT * FROM payment_links WHERE token=?", (str(token),))
    r = c.fetchone(); return dict(r) if r else None

def mark_payment_link_paid(token, ref=None):
    _exec("UPDATE payment_links SET status='paid', ref=?, paid_at=datetime('now') WHERE token=?",
          (ref, str(token)))

def get_payment_links(limit=100):
    c = get_db().cursor()
    c.execute("SELECT * FROM payment_links ORDER BY created_at DESC LIMIT ?", (int(limit),))
    return [dict(r) for r in c.fetchall()]

def pending_link_amounts(provider="upi"):
    try:
        c = get_db().cursor()
        c.execute("SELECT amount FROM payment_links WHERE status='pending' AND provider=? "
                  "AND created_at > datetime('now','-1 day')", (provider,))
        return {round(float(r["amount"]), 2) for r in c.fetchall()}
    except Exception:
        return set()

# IMAP payment-email de-dup
def mark_email_used(ref):
    _exec("INSERT OR IGNORE INTO used_payment_emails(ref) VALUES(?)", (str(ref),))

def used_email_refs():
    c = get_db().cursor()
    c.execute("SELECT ref FROM used_payment_emails WHERE used_at > datetime('now','-2 days')")
    return {r["ref"] for r in c.fetchall()}

def claim_email_ref(ref):
    """Atomically claim a payment-email ref. Returns True only if THIS caller claimed
    it (newly inserted); False if it was already used. Prevents two verifiers (the
    'I Paid' tap and the background auto-verify job) from crediting the same email."""
    with _write_lock:
        conn = get_db()
        cur = conn.execute("INSERT OR IGNORE INTO used_payment_emails(ref) VALUES(?)", (str(ref),))
        conn.commit()
        return cur.rowcount == 1

# Unique pay-amount reservations — each in-flight payment gets a distinct amount
# so an incoming bank/exchange email can only match one customer.
def reserve_pay_amount(uid, provider, amount, method_id=None, credits=None,
                       display=None, purpose=None, product_id=None, product_qty=None):
    """Reserve a payable amount for this user. One reservation per user — starting a
    new payment replaces any previous one; rows older than a day are purged. The
    optional context (method/credits/purpose/product) lets the background auto-verify
    job credit + deliver exactly like the 'I Paid' path, even if the customer never
    taps confirm."""
    with _write_lock:
        conn = get_db()
        conn.execute("DELETE FROM pending_pay_amounts WHERE user_id=?", (uid,))
        conn.execute("DELETE FROM pending_pay_amounts WHERE created_at < datetime('now','-1 day')")
        conn.execute("""INSERT INTO pending_pay_amounts
                        (user_id,provider,amount,method_id,credits,display,purpose,product_id,product_qty)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                     (uid, provider, float(amount), method_id,
                      (float(credits) if credits is not None else None),
                      display, purpose, product_id,
                      (int(product_qty) if product_qty is not None else None)))
        conn.commit()

def active_pay_amounts(provider, window_min=30):
    """Amounts currently reserved for a provider within the matching window —
    used to pick a fresh, non-colliding amount for a new payment."""
    c = get_db().cursor()
    c.execute("SELECT amount FROM pending_pay_amounts WHERE provider=? AND created_at > datetime('now', ?)",
              (provider, "-%d minutes" % int(window_min)))
    return {round(float(r["amount"]), 2) for r in c.fetchall()}

def get_verifiable_payments(window_min=15):
    """In-flight reservations that carry full context, created within the poll window
    and not yet expired — fed to the background IMAP auto-verify job."""
    c = get_db().cursor()
    c.execute("""SELECT user_id, provider, amount, method_id, credits, display, purpose,
                        product_id, product_qty, created_at
                 FROM pending_pay_amounts
                 WHERE credits IS NOT NULL AND (expired IS NULL OR expired=0)
                   AND created_at > datetime('now', ?)
                 ORDER BY id ASC""", ("-%d minutes" % int(window_min),))
    return [dict(r) for r in c.fetchall()]

def get_expirable_payments(min_age_min=15):
    """Context-carrying reservations older than the window, still unpaid and not yet
    expiry-notified — the background job marks these expired + pings the customer."""
    c = get_db().cursor()
    c.execute("""SELECT user_id, provider, amount, method_id, credits, display, purpose,
                        product_id, product_qty, created_at
                 FROM pending_pay_amounts
                 WHERE credits IS NOT NULL AND (expired IS NULL OR expired=0)
                   AND created_at <= datetime('now', ?)
                 ORDER BY id ASC""", ("-%d minutes" % int(min_age_min),))
    return [dict(r) for r in c.fetchall()]

def get_reservation(uid):
    """The user's current pay reservation (with context), or None — used by the
    'verify now' button to re-match a late payment for up to a day."""
    c = get_db().cursor()
    c.execute("""SELECT user_id, provider, amount, method_id, credits, display, purpose,
                        product_id, product_qty, created_at, expired
                 FROM pending_pay_amounts WHERE user_id=? ORDER BY id DESC LIMIT 1""", (uid,))
    r = c.fetchone()
    return dict(r) if r else None

def mark_reservation_expired(uid):
    with _write_lock:
        conn = get_db()
        conn.execute("UPDATE pending_pay_amounts SET expired=1 WHERE user_id=?", (uid,))
        conn.commit()

def release_pay_amount(uid, provider=None):
    """Free a user's reservation(s) once the payment completes or is abandoned."""
    with _write_lock:
        conn = get_db()
        if provider:
            conn.execute("DELETE FROM pending_pay_amounts WHERE user_id=? AND provider=?", (uid, provider))
        else:
            conn.execute("DELETE FROM pending_pay_amounts WHERE user_id=?", (uid,))
        conn.commit()

# ══════════════════════════════════════════════════
# PRODUCT — DELETE & UPDATE
# ══════════════════════════════════════════════════
def delete_product(pid):
    """Soft-delete: move the product to Trash (recoverable for ~6 months). Hidden from
    the shop + admin list right away; hard-removed later by purge_old_trash()."""
    _exec("UPDATE products SET deleted_at=datetime('now'), active=0 WHERE id=?", (pid,))
    _product_cache.delete(f"p_{pid}")
    _inv_prod()

def restore_product(pid):
    """Recover a trashed product back into the catalog (active)."""
    _exec("UPDATE products SET deleted_at=NULL, active=1 WHERE id=?", (pid,))
    _product_cache.delete(f"p_{pid}")
    _inv_prod()

def purge_product(pid):
    """Permanently delete a product (from Trash). Irreversible."""
    _exec("DELETE FROM products WHERE id=?", (pid,))
    _product_cache.delete(f"p_{pid}")
    _inv_prod()

def get_trashed_products():
    """Trashed products, newest first, with the auto-purge date (deleted + 6 months)."""
    cur = get_db().cursor()
    cur.execute("""SELECT *, datetime(deleted_at, '+6 months') AS purge_on
                   FROM products WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC""")
    return [dict(x) for x in cur.fetchall()]

def purge_old_trash(months=6):
    """Hard-delete products trashed more than `months` ago. Returns the count purged."""
    cur = get_db().cursor()
    arg = ("-%d months" % int(months),)
    cur.execute("SELECT COUNT(*) FROM products WHERE deleted_at IS NOT NULL AND deleted_at < datetime('now', ?)", arg)
    n = cur.fetchone()[0]
    if n:
        _exec("DELETE FROM products WHERE deleted_at IS NOT NULL AND deleted_at < datetime('now', ?)", arg)
        _inv_prod()
    return n

def update_product_name(pid, name):
    _exec("UPDATE products SET name=? WHERE id=?", (name, pid))
    _product_cache.delete(f"p_{pid}"); _inv_prod()

def update_product_emoji(pid, emoji):
    _exec("UPDATE products SET emoji=? WHERE id=?", (emoji, pid))
    _product_cache.delete(f"p_{pid}"); _inv_prod()

def update_product_delivery_type(pid, dtype, stock_file=None):
    if dtype == "auto" and stock_file:
        _exec("UPDATE products SET delivery_type=?, stock_file=? WHERE id=?", (dtype, stock_file, pid))
    elif dtype == "manual":
        _exec("UPDATE products SET delivery_type='manual' WHERE id=?", (pid,))
    else:
        _exec("UPDATE products SET delivery_type=? WHERE id=?", (dtype, pid))
    _product_cache.delete(f"p_{pid}"); _inv_prod()

def toggle_product_active(pid):
    p = get_product(pid)
    if p:
        new = 0 if p.get("active", 1) else 1
        _exec("UPDATE products SET active=? WHERE id=?", (new, pid))
        _product_cache.delete(f"p_{pid}"); _inv_prod()
    return p

# ══════════════════════════════════════════════════
# BULK STOCK
# ══════════════════════════════════════════════════
def set_product_auto(pid):
    """Convert product to auto delivery with auto-generated stock file."""
    import re
    p = get_product(pid)
    if not p: return None
    sf = p.get("stock_file")
    if not sf:
        safe = re.sub(r"[^a-z0-9]+", "_", p["name"].lower())[:30].strip("_")
        sf   = f"data/stock/{safe}_{pid}.txt"
        _exec("UPDATE products SET stock_file=? WHERE id=?", (sf, pid))
    _exec("UPDATE products SET delivery_type='auto' WHERE id=?", (pid,))
    _product_cache.delete(f"p_{pid}"); _inv_prod()
    return sf

# ══════════════════════════════════════════════════
# SALES REPORT
# ══════════════════════════════════════════════════
def log_sale(product_id, product_name, user_id, qty, revenue, delivery="auto"):
    _exec("INSERT INTO sales_log(product_id,product_name,user_id,qty,revenue,delivery) VALUES(?,?,?,?,?,?)",
          (product_id, product_name, user_id, qty, revenue, delivery))

def get_sales_report(days=30):
    c = get_db().cursor()
    c.execute("""
        SELECT product_name, SUM(qty) as total_qty, SUM(revenue) as total_revenue,
               COUNT(*) as order_count, MAX(created_at) as last_sale
        FROM sales_log
        WHERE created_at >= datetime('now', ?)
        GROUP BY product_id, product_name
        ORDER BY total_revenue DESC
    """, (f"-{days} days",))
    return [dict(r) for r in c.fetchall()]

def get_sales_summary(days=30):
    c = get_db().cursor()
    c.execute("SELECT COUNT(*) as orders, COALESCE(SUM(qty),0) as items, COALESCE(SUM(revenue),0) as revenue FROM sales_log WHERE created_at >= datetime('now', ?)", (f"-{days} days",))
    return dict(c.fetchone())

def get_sales_by_day(days=7):
    c = get_db().cursor()
    c.execute("""SELECT date(created_at) as day, COUNT(*) as orders, SUM(revenue) as revenue
                 FROM sales_log WHERE created_at >= datetime('now', ?)
                 GROUP BY day ORDER BY day DESC""", (f"-{days} days",))
    return [dict(r) for r in c.fetchall()]


# ══════════════════════════════════════════════════
# STOCK BACKUP & RESTORE — triple protection
# ══════════════════════════════════════════════════

def backup_stock_key(product_id, key_value):
    """Save a stock key to DB backup table."""
    try:
        _exec(
            "INSERT OR IGNORE INTO stock_backup(product_id, key_value) VALUES(?,?)",
            (product_id, key_value))
    except: pass

def backup_stock_keys(product_id, keys):
    """Bulk save stock keys to DB backup table."""
    conn = get_db()
    try:
        conn.executemany(
            "INSERT OR IGNORE INTO stock_backup(product_id, key_value) VALUES(?,?)",
            [(product_id, k) for k in keys if k and k.strip()])
        conn.commit()
    except Exception as e:
        print(f"Stock backup error: {e}")

def remove_backup_key(product_id, key_value):
    """Remove a delivered/deleted key from backup."""
    try:
        _exec("DELETE FROM stock_backup WHERE product_id=? AND key_value=?",
              (product_id, key_value))
    except: pass

def remove_backup_keys(product_id, keys):
    """Bulk remove delivered keys from backup."""
    conn = get_db()
    try:
        conn.executemany(
            "DELETE FROM stock_backup WHERE product_id=? AND key_value=?",
            [(product_id, k) for k in keys])
        conn.commit()
    except: pass

def get_backup_stock(product_id):
    """Get all backed-up keys for a product."""
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT key_value FROM stock_backup WHERE product_id=? ORDER BY added_at",
                (product_id,))
    return [r[0] for r in cur.fetchall()]

def clear_backup_stock(product_id):
    """Clear all backup keys for a product."""
    try:
        _exec("DELETE FROM stock_backup WHERE product_id=?", (product_id,))
    except: pass

def restore_stock_from_backup():
    """
    On startup: check if any stock files are missing/empty but have DB backup.
    Restores them automatically. Call this in bot startup.
    """
    import os
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT id, name, stock_file FROM products WHERE delivery_type='auto' AND stock_file IS NOT NULL")
    prods = cur.fetchall()

    restored = 0
    for p in prods:
        pid  = p[0]
        name = p[1]
        sf   = p[2]
        if not sf: continue

        # Check if file is missing or empty
        file_count = 0
        if os.path.exists(sf):
            with open(sf, 'r', encoding='utf-8') as f:
                file_count = sum(1 for l in f if l.strip())

        # Get backup count
        cur2 = conn.cursor()
        cur2.execute("SELECT COUNT(*) FROM stock_backup WHERE product_id=?", (pid,))
        backup_count = cur2.fetchone()[0]

        if backup_count > file_count:
            # Restore from backup
            cur2.execute("SELECT key_value FROM stock_backup WHERE product_id=? ORDER BY added_at", (pid,))
            keys = [r[0] for r in cur2.fetchall()]
            os.makedirs(os.path.dirname(sf) if os.path.dirname(sf) else ".", exist_ok=True)
            with open(sf, 'w', encoding='utf-8') as f:
                f.write('\n'.join(keys) + ('\n' if keys else ''))
            restored += 1
            print(f"✅ Restored {len(keys)} keys for {name} from DB backup")

    if restored > 0:
        print(f"✅ Stock restore complete: {restored} products restored from DB backup")
    return restored


def warm_caches():
    try:
        get_products(force=True)
        get_payment_methods(True)
        get_stats()
    except: pass

# ══════════════════════════════════════════════════════════
def init_db():
    conn=get_db(); c=conn.cursor()

    c.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
        credits INTEGER DEFAULT 0, approved INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0, joined_at TEXT DEFAULT (datetime('now')),
        referred_by INTEGER DEFAULT NULL,
        ref_bonus_given INTEGER DEFAULT 0)""")

    # Referral tracking
    c.execute("""CREATE TABLE IF NOT EXISTS referrals (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id   INTEGER NOT NULL,
        referred_id   INTEGER NOT NULL UNIQUE,
        created_at    TEXT DEFAULT (datetime('now')))""")

    # Referral commission earnings
    c.execute("""CREATE TABLE IF NOT EXISTS ref_earnings (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id   INTEGER NOT NULL,
        referred_id   INTEGER NOT NULL,
        order_id      INTEGER NOT NULL,
        order_amount  REAL NOT NULL,
        commission    REAL NOT NULL,
        created_at    TEXT DEFAULT (datetime('now')))""")

    # Referral withdrawals
    c.execute("""CREATE TABLE IF NOT EXISTS ref_withdrawals (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id       INTEGER NOT NULL,
        amount        REAL NOT NULL,
        status        TEXT DEFAULT 'pending',
        upi_id        TEXT,
        note          TEXT,
        created_at    TEXT DEFAULT (datetime('now')),
        handled_at    TEXT)""")

    # Referral settings
    c.execute("""CREATE TABLE IF NOT EXISTS ref_settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL)""")

    # Default settings
    for k, v in [
        ("commission_pct",  "10"),    # 10% commission on every order
        ("min_unlock",      "500"),   # ₹500 to unlock referral link
        ("min_withdrawal",  "2000"),  # ₹2000 min to withdraw
        ("enabled",         "1"),
    ]:
        c.execute("INSERT OR IGNORE INTO ref_settings(key,value) VALUES(?,?)", (k, v))

    c.execute("""CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        emoji TEXT DEFAULT '📦', price INTEGER DEFAULT 0,
        delivery_type TEXT DEFAULT 'auto', stock_file TEXT,
        image_file TEXT, category TEXT DEFAULT 'other',
        description TEXT, activation_guide TEXT, active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
        product_id INTEGER, product_name TEXT, credits_used INTEGER,
        quantity INTEGER DEFAULT 1, delivered_qty INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending', delivery_data TEXT,
        delivery_time TEXT, admin_note TEXT,
        payment_request_id INTEGER DEFAULT NULL,
        is_reseller INTEGER DEFAULT 0,
        created_at TEXT DEFAULT (datetime('now')),
        updated_at TEXT DEFAULT (datetime('now')),
        FOREIGN KEY (user_id) REFERENCES users(user_id))""")

    c.execute("""CREATE TABLE IF NOT EXISTS credit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
        amount INTEGER, reason TEXT, admin_id INTEGER,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS vouchers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
        credits INTEGER NOT NULL, used INTEGER DEFAULT 0,
        used_by INTEGER, created_by INTEGER,
        created_at TEXT DEFAULT (datetime('now')), used_at TEXT)""")

    c.execute("""CREATE TABLE IF NOT EXISTS blogs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
        content TEXT, link TEXT, product_id INTEGER,
        published INTEGER DEFAULT 1,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS product_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
        request_text TEXT, status TEXT DEFAULT 'pending',
        admin_reply TEXT, created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS moderators (
        user_id INTEGER PRIMARY KEY, added_by INTEGER,
        permissions TEXT DEFAULT 'products,approvals,orders,chat,payments',
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS chat_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
        topic TEXT, status TEXT DEFAULT 'pending', handled_by INTEGER,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS payment_methods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        method_type TEXT NOT NULL, display_name TEXT NOT NULL,
        value TEXT NOT NULL, image_file TEXT, extra_note TEXT,
        active INTEGER DEFAULT 1, sort_order INTEGER DEFAULT 0,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS custom_categories (
        key        TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        emoji      TEXT DEFAULT '📦',
        sort_order INTEGER DEFAULT 99,
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS product_category_map (
        product_id INTEGER,
        category   TEXT,
        PRIMARY KEY (product_id))""")

    c.execute("""CREATE TABLE IF NOT EXISTS sales_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER,
        product_name TEXT,
        user_id    INTEGER,
        qty        INTEGER DEFAULT 1,
        revenue    INTEGER DEFAULT 0,
        delivery   TEXT DEFAULT 'auto',
        created_at TEXT DEFAULT (datetime('now')))""")

    c.execute("""CREATE TABLE IF NOT EXISTS payment_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL, method_id INTEGER NOT NULL,
        amount_credits INTEGER NOT NULL, amount_display TEXT NOT NULL,
        txn_id TEXT, screenshot_file_id TEXT,
        status TEXT DEFAULT 'pending',
        purpose TEXT DEFAULT 'wallet',
        product_id INTEGER DEFAULT NULL, product_qty INTEGER DEFAULT 1,
        order_id INTEGER DEFAULT NULL, admin_note TEXT, handled_by INTEGER,
        created_at TEXT DEFAULT (datetime('now')),
        updated_at TEXT DEFAULT (datetime('now')))""")

    # ── Unique pay-amount reservations — keeps each in-flight payment a distinct
    #    value so IMAP auto-verify can't cross-match two customers paying the same
    #    amount (see imap_verify.unique_amount / reserve_pay_amount). ──
    c.execute("""CREATE TABLE IF NOT EXISTS pending_pay_amounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        provider TEXT NOT NULL,
        amount REAL NOT NULL,
        created_at TEXT DEFAULT (datetime('now')))""")
    # Payment context for the background auto-verify job (added later; safe no-op if present)
    for _col, _ddl in (("method_id", "INTEGER"), ("credits", "REAL"), ("display", "TEXT"),
                       ("purpose", "TEXT"), ("product_id", "INTEGER"), ("product_qty", "INTEGER"),
                       ("expired", "INTEGER DEFAULT 0")):
        try: c.execute("ALTER TABLE pending_pay_amounts ADD COLUMN %s %s" % (_col, _ddl))
        except Exception: pass

    # ── NEW: Resellers table ──
    c.execute("""CREATE TABLE IF NOT EXISTS resellers (
        user_id INTEGER PRIMARY KEY,
        approved INTEGER DEFAULT 0,
        discount_pct INTEGER DEFAULT 20,
        applied_at TEXT DEFAULT (datetime('now')),
        approved_at TEXT,
        approved_by INTEGER,
        notes TEXT)""")

    # ── NEW: Reseller price overrides (per product) ──
    c.execute("""CREATE TABLE IF NOT EXISTS reseller_prices (
        product_id INTEGER PRIMARY KEY,
        price_inr INTEGER NOT NULL,
        updated_at TEXT DEFAULT (datetime('now')))""")

    # Indexes
    for idx in [
        "idx_users_approved ON users(approved)",
        "idx_orders_user ON orders(user_id)",
        "idx_orders_status ON orders(status)",
        "idx_vouchers_code ON vouchers(code)",
        "idx_products_active ON products(active)",
        "idx_products_cat ON products(category)",
        "idx_pay_req_user ON payment_requests(user_id)",
        "idx_pay_req_status ON payment_requests(status)",
        "idx_pay_methods_active ON payment_methods(active)",
        "idx_resellers_approved ON resellers(approved)",
    ]:
        c.execute(f"CREATE INDEX IF NOT EXISTS {idx}")

    # ── Stock Backup Table — survives all deployments ──
    c.execute("""CREATE TABLE IF NOT EXISTS stock_backup (
        product_id  INTEGER NOT NULL,
        key_value   TEXT    NOT NULL,
        added_at    TEXT    DEFAULT (datetime('now')),
        PRIMARY KEY (product_id, key_value))""")

    # Force-Join Channels
    c.execute("""CREATE TABLE IF NOT EXISTS force_channels (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id     TEXT    NOT NULL UNIQUE,
        title       TEXT,
        invite_link TEXT,
        active      INTEGER DEFAULT 1,
        sort_order  INTEGER DEFAULT 0,
        added_at    TEXT    DEFAULT (datetime('now')))""")

    # Bot settings (key-value: welcome text, button labels, etc.)
    c.execute("""CREATE TABLE IF NOT EXISTS bot_settings (
        key   TEXT PRIMARY KEY,
        value TEXT)""")

    # Persistent binary assets (brand / website logos). Stored IN the DB so they
    # survive Railway redeploys — the container filesystem is wiped on every deploy,
    # but the DB lives on the mounted volume.
    c.execute("""CREATE TABLE IF NOT EXISTS assets (
        name       TEXT PRIMARY KEY,
        mime       TEXT,
        data       BLOB,
        updated_at TEXT DEFAULT (datetime('now')))""")

    # De-dup store for IMAP-auto-verified payment emails (each email credits once)
    c.execute("""CREATE TABLE IF NOT EXISTS used_payment_emails (
        ref     TEXT PRIMARY KEY,
        used_at TEXT DEFAULT (datetime('now')))""")

    # Brand icons — custom-emoji logos OR unicode-emoji overrides for shop brand
    # buttons, keyed by brand slug. kind='custom' → emoji_id is a custom_emoji_id;
    # kind='unicode' → emoji_id holds a plain unicode emoji.
    c.execute("""CREATE TABLE IF NOT EXISTS brand_logos (
        brand_key  TEXT PRIMARY KEY,
        emoji_id   TEXT NOT NULL,
        label      TEXT,
        kind       TEXT DEFAULT 'custom',
        updated_at TEXT DEFAULT (datetime('now')))""")

    # Inline button overrides — admin-set label + style (color) keyed by callback_data
    c.execute("""CREATE TABLE IF NOT EXISTS button_overrides (
        callback_data TEXT PRIMARY KEY,
        label         TEXT,
        style         TEXT,
        updated_at    TEXT DEFAULT (datetime('now')))""")

    # Custom payment links — admin-generated unique-amount links for external sales
    c.execute("""CREATE TABLE IF NOT EXISTS payment_links (
        token       TEXT PRIMARY KEY,
        base_amount REAL NOT NULL,
        amount      REAL NOT NULL,
        amount_usd  REAL,
        provider    TEXT DEFAULT 'upi',
        note        TEXT,
        status      TEXT DEFAULT 'pending',
        ref         TEXT,
        created_at  TEXT DEFAULT (datetime('now')),
        paid_at     TEXT)""")

    conn.commit()

    # Migrate: add is_reseller column if missing
    try:
        c.execute("ALTER TABLE orders ADD COLUMN is_reseller INTEGER DEFAULT 0")
        conn.commit()
    except: pass

    # Migrate: add pay_link column (Binance uni-qr / payment link shown as a button)
    try:
        c.execute("ALTER TABLE payment_methods ADD COLUMN pay_link TEXT")
        conn.commit()
    except: pass

    # Migrate: add upi_link_on toggle (per-method "Pay via UPI App" tappable button)
    try:
        c.execute("ALTER TABLE payment_methods ADD COLUMN upi_link_on INTEGER DEFAULT 0")
        conn.commit()
    except: pass

    # Migrate: add kind column to brand_logos (custom-emoji logo vs unicode override)
    try:
        c.execute("ALTER TABLE brand_logos ADD COLUMN kind TEXT DEFAULT 'custom'")
        conn.commit()
    except: pass

    # Migrate: add amount_usd to payment_links (Binance/USDT verification amount)
    try:
        c.execute("ALTER TABLE payment_links ADD COLUMN amount_usd REAL")
        conn.commit()
    except: pass

    # Migrate: add deleted_at to products (soft-delete / Trash — recoverable ~6 months)
    try:
        c.execute("ALTER TABLE products ADD COLUMN deleted_at TEXT")
        conn.commit()
    except: pass

    # Seed default products (price in INR)
    c.execute("SELECT COUNT(*) FROM products"); 
    if c.fetchone()[0]==0:
        for p in DEFAULT_PRODUCTS:
            c.execute("INSERT INTO products(name,emoji,price,delivery_type,stock_file,category) VALUES(?,?,?,?,?,?)",
                      (p["name"],p["emoji"],p["price"],p["delivery_type"],p.get("stock_file"),p.get("category","other")))
        conn.commit()

# ══════════════════════════════════════════════════════════
# USERS
# ══════════════════════════════════════════════════════════
def get_or_create_user(uid,username=None,first_name=None):
    cached=_user_cache.get(uid)
    if cached:
        if (username and cached.get("username")!=username) or (first_name and cached.get("first_name")!=first_name):
            _exec("UPDATE users SET username=?,first_name=? WHERE user_id=?",
                  (username or cached["username"],first_name or cached["first_name"],uid))
            _user_cache.delete(uid); return get_user(uid)
        return cached
    conn=get_db(); c=conn.cursor()
    c.execute("SELECT * FROM users WHERE user_id=?",(uid,)); u=c.fetchone()
    if not u:
        with _write_lock:
            conn.execute("INSERT INTO users(user_id,username,first_name) VALUES(?,?,?)",(uid,username,first_name)); conn.commit()
        c.execute("SELECT * FROM users WHERE user_id=?",(uid,)); u=c.fetchone()
    elif (username and u["username"]!=username) or (first_name and u["first_name"]!=first_name):
        with _write_lock:
            conn.execute("UPDATE users SET username=?,first_name=? WHERE user_id=?",
                         (username or u["username"],first_name or u["first_name"],uid)); conn.commit()
        c.execute("SELECT * FROM users WHERE user_id=?",(uid,)); u=c.fetchone()
    r=dict(u); _user_cache.set(uid,r); return r

def get_user(uid):
    c=_user_cache.get(uid)
    if c: return c
    cur=get_db().cursor(); cur.execute("SELECT * FROM users WHERE user_id=?",(uid,)); r=cur.fetchone()
    if r: d=dict(r); _user_cache.set(uid,d); return d
    return None

def get_all_users():
    c=get_db().cursor(); c.execute("SELECT * FROM users ORDER BY joined_at DESC")
    return [dict(r) for r in c.fetchall()]

def get_pending_users():
    c=get_db().cursor()
    c.execute("SELECT * FROM users WHERE approved=0 AND banned=0 ORDER BY joined_at DESC")
    return [dict(r) for r in c.fetchall()]

def approve_user(uid): _exec("UPDATE users SET approved=1 WHERE user_id=?",(uid,)); _user_cache.delete(uid); _stats_cache.clear()
def ban_user(uid):     _exec("UPDATE users SET banned=1 WHERE user_id=?",(uid,));  _user_cache.delete(uid); _stats_cache.clear()
def unban_user(uid):   _exec("UPDATE users SET banned=0 WHERE user_id=?",(uid,));  _user_cache.delete(uid); _stats_cache.clear()

# ══════════════════════════════════════════════════════════
# CREDITS
# ══════════════════════════════════════════════════════════
def add_credits(uid,amount,admin_id,reason="Top-up"):
    with _write_lock:
        conn=get_db()
        conn.execute("UPDATE users SET credits=credits+? WHERE user_id=?",(amount,uid))
        conn.execute("INSERT INTO credit_logs(user_id,amount,reason,admin_id) VALUES(?,?,?,?)",(uid,amount,reason,admin_id))
        conn.commit()
    _user_cache.delete(uid)

def deduct_credits(uid,amount,reason="Purchase"):
    # Admins on ADMIN_UNLIMITED_BALANCE have an effectively-infinite wallet, so never
    # draw down their real balance — doing so is what silently pushed it negative.
    if ADMIN_UNLIMITED_BALANCE and uid in ADMIN_IDS:
        return
    with _write_lock:
        conn=get_db()
        conn.execute("UPDATE users SET credits=credits-? WHERE user_id=?",(amount,uid))
        conn.execute("INSERT INTO credit_logs(user_id,amount,reason,admin_id) VALUES(?,?,?,?)",(uid,-amount,reason,None))
        conn.commit()
    _user_cache.delete(uid)

def refund_credits(uid,amount,reason="Refund"):
    with _write_lock:
        conn=get_db()
        conn.execute("UPDATE users SET credits=credits+? WHERE user_id=?",(amount,uid))
        conn.execute("INSERT INTO credit_logs(user_id,amount,reason,admin_id) VALUES(?,?,?,?)",(uid,amount,reason,None))
        conn.commit()
    _user_cache.delete(uid)

# ══════════════════════════════════════════════════════════
# PRODUCTS
# ══════════════════════════════════════════════════════════
def _inv_prod(): _product_cache.clear(); _reseller_cache.clear()

def get_products(force=False):
    if not force:
        c=_product_cache.get("all_active")
        if c: return c
    cur=get_db().cursor(); cur.execute("SELECT * FROM products WHERE active=1 AND deleted_at IS NULL ORDER BY category,id")
    r=[dict(x) for x in cur.fetchall()]; _product_cache.set("all_active",r); return r

def get_products_by_category(cat): return [p for p in get_products() if p.get("category")==cat]

def get_all_products():
    c=_product_cache.get("all")
    if c: return c
    conn=get_db(); cur=conn.cursor(); cur.execute("SELECT * FROM products WHERE deleted_at IS NULL ORDER BY id")
    r=[dict(x) for x in cur.fetchall()]; _product_cache.set("all",r); return r

def get_product(pid):
    c=_product_cache.get(f"p_{pid}")
    if c: return c
    conn=get_db(); cur=conn.cursor(); cur.execute("SELECT * FROM products WHERE id=?",(pid,)); r=cur.fetchone()
    if r: d=dict(r); _product_cache.set(f"p_{pid}",d); return d
    return None

def add_product(name,emoji,price,delivery_type,stock_file=None,image_file=None,category="other",description=None):
    _exec("INSERT INTO products(name,emoji,price,delivery_type,stock_file,image_file,category,description) VALUES(?,?,?,?,?,?,?,?)",
          (name,emoji,price,delivery_type,stock_file,image_file,category,description))
    _inv_prod()

def bulk_add_products(products_list):
    """Insert multiple products at once. Each item: dict with name,emoji,price,delivery_type,stock_file,category,description"""
    with _write_lock:
        conn=get_db()
        for p in products_list:
            name  = p.get("name","")
            emoji = p.get("emoji","📦")
            price = p.get("price",0)
            dtype = p.get("delivery_type","manual")
            sf    = p.get("stock_file") or (f"data/stock/{name.lower().replace(' ','_')[:20]}.txt" if dtype=="auto" else None)
            cat   = p.get("category","other")
            desc  = p.get("description")
            if name and price:
                conn.execute("INSERT INTO products(name,emoji,price,delivery_type,stock_file,category,description) VALUES(?,?,?,?,?,?,?)",
                             (name,emoji,price,dtype,sf,cat,desc))
        conn.commit()
    _inv_prod()

def update_product_price(pid,price): _exec("UPDATE products SET price=? WHERE id=?",(price,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()
def toggle_product(pid,active): _exec("UPDATE products SET active=? WHERE id=?",(active,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()
def update_product_image(pid,img): _exec("UPDATE products SET image_file=? WHERE id=?",(img,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()
def update_product_category(pid,cat): _exec("UPDATE products SET category=? WHERE id=?",(cat,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()
def update_product_description(pid,desc): _exec("UPDATE products SET description=? WHERE id=?",(desc,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()
def update_product_stock_file(pid,sf): _exec("UPDATE products SET stock_file=? WHERE id=?",(sf,pid)); _product_cache.delete(f"p_{pid}"); _inv_prod()

def bulk_update_prices(multiplier=None, fixed_discount=None, product_ids=None):
    """Bulk price update for all (or specific) products.
    multiplier: e.g. 0.8 = 20% off, 1.1 = 10% up
    fixed_discount: subtract fixed INR amount from each
    product_ids: list of IDs to update, None = all active
    """
    prods = get_all_products()
    if product_ids: prods = [p for p in prods if p["id"] in product_ids]
    with _write_lock:
        conn=get_db()
        for p in prods:
            new_price = p["price"]
            if multiplier is not None:
                new_price = max(1, int(round(p["price"] * multiplier)))
            elif fixed_discount is not None:
                new_price = max(1, p["price"] - fixed_discount)
            conn.execute("UPDATE products SET price=? WHERE id=?",(new_price, p["id"]))
        conn.commit()
    _inv_prod()

# ══════════════════════════════════════════════════════════
# ORDERS
# ══════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════
# REFERRAL SYSTEM — 10% Lifetime Commission
# ══════════════════════════════════════════════════
def get_ref_setting(key, default=None):
    c = get_db().cursor()
    c.execute("SELECT value FROM ref_settings WHERE key=?", (key,))
    r = c.fetchone()
    return r[0] if r else default

def set_ref_setting(key, value):
    get_db().execute("INSERT OR REPLACE INTO ref_settings(key,value) VALUES(?,?)", (key, str(value)))
    get_db().commit()

def set_referrer(referred_id, referrer_id):
    """Link a new user to their referrer (only once)."""
    conn = get_db()
    conn.execute("UPDATE users SET referred_by=? WHERE user_id=? AND referred_by IS NULL",
                 (referrer_id, referred_id))
    try:
        conn.execute("INSERT OR IGNORE INTO referrals(referrer_id,referred_id) VALUES(?,?)",
                     (referrer_id, referred_id))
    except: pass
    conn.commit()

def is_ref_unlocked(uid):
    """Check if user has spent/recharged ₹500+ to unlock referral link."""
    min_unlock = int(get_ref_setting("min_unlock", "500"))
    c = get_db().cursor()
    # Check total credits spent on orders
    c.execute("SELECT COALESCE(SUM(credits_used),0) FROM orders WHERE user_id=? AND status='delivered'", (uid,))
    spent = c.fetchone()[0]
    if spent >= min_unlock: return True
    # Check total recharged (approved payments)
    c.execute("SELECT COALESCE(SUM(amount_credits),0) FROM payment_requests WHERE user_id=? AND status='approved'", (uid,))
    recharged = c.fetchone()[0]
    return recharged >= min_unlock

def get_ref_stats(referrer_id):
    """Get all referral stats for a user."""
    c = get_db().cursor()
    c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id=?", (referrer_id,))
    total_referred = c.fetchone()[0]
    c.execute("SELECT COALESCE(SUM(commission),0) FROM ref_earnings WHERE referrer_id=?", (referrer_id,))
    total_earned = c.fetchone()[0]
    c.execute("SELECT COALESCE(SUM(amount),0) FROM ref_withdrawals WHERE user_id=? AND status='approved'", (referrer_id,))
    total_withdrawn = c.fetchone()[0]
    ref_balance = total_earned - total_withdrawn
    return {
        "total_referred":  total_referred,
        "total_earned":    round(total_earned, 2),
        "total_withdrawn": round(total_withdrawn, 2),
        "ref_balance":     round(ref_balance, 2),
    }

def get_my_referrals(referrer_id):
    c = get_db().cursor()
    c.execute("""SELECT r.*, u.first_name, u.username
                 FROM referrals r JOIN users u ON u.user_id=r.referred_id
                 WHERE r.referrer_id=? ORDER BY r.created_at DESC""", (referrer_id,))
    return [dict(r) for r in c.fetchall()]

def add_referral_commission(referrer_id, referred_id, order_id, order_amount):
    """Add 10% commission to referrer when referred user places an order."""
    enabled = get_ref_setting("enabled","1") == "1"
    if not enabled: return 0
    pct        = float(get_ref_setting("commission_pct","10"))
    commission = round(order_amount * pct / 100, 2)
    if commission <= 0: return 0
    conn = get_db()
    conn.execute("INSERT INTO ref_earnings(referrer_id,referred_id,order_id,order_amount,commission) VALUES(?,?,?,?,?)",
                 (referrer_id, referred_id, order_id, order_amount, commission))
    conn.commit()
    return commission

def request_ref_withdrawal(uid, amount, upi_id):
    min_wd = float(get_ref_setting("min_withdrawal","2000"))
    stats  = get_ref_stats(uid)
    if stats["ref_balance"] < min_wd:
        return False, f"Minimum withdrawal is ₹{min_wd:,.0f}"
    if amount > stats["ref_balance"]:
        return False, f"Insufficient balance. Available: ₹{stats['ref_balance']:,.2f}"
    get_db().execute("INSERT INTO ref_withdrawals(user_id,amount,upi_id) VALUES(?,?,?)",
                     (uid, amount, upi_id))
    get_db().commit()
    return True, "Withdrawal request submitted!"

def get_pending_ref_withdrawals():
    c = get_db().cursor()
    c.execute("""SELECT w.*, u.first_name, u.username
                 FROM ref_withdrawals w JOIN users u ON u.user_id=w.user_id
                 WHERE w.status='pending' ORDER BY w.created_at""")
    return [dict(r) for r in c.fetchall()]

def approve_ref_withdrawal(wid, admin_id):
    conn = get_db()
    conn.execute("UPDATE ref_withdrawals SET status='approved', handled_at=datetime('now') WHERE id=?", (wid,))
    conn.commit()

def reject_ref_withdrawal(wid, note=""):
    conn = get_db()
    conn.execute("UPDATE ref_withdrawals SET status='rejected', note=?, handled_at=datetime('now') WHERE id=?",
                 (note, wid))
    conn.commit()

def get_all_ref_withdrawals():
    c = get_db().cursor()
    c.execute("""SELECT w.*, u.first_name, u.username
                 FROM ref_withdrawals w JOIN users u ON u.user_id=w.user_id
                 ORDER BY w.created_at DESC LIMIT 50""")
    return [dict(r) for r in c.fetchall()]
def try_reward_referral(referred_id):
    """Called on first payment approval. Gives welcome bonus to referred user only."""
    u = get_db().cursor()
    u.execute("SELECT referred_by, ref_bonus_given FROM users WHERE user_id=?", (referred_id,))
    row = u.fetchone()
    if not row or not row[0] or row[1]: return None  # no referrer or already rewarded
    referrer_id = row[0]
    enabled = get_ref_setting("enabled","1") == "1"
    if not enabled: return None
    conn = get_db()
    # Mark as rewarded so we don't double-reward
    conn.execute("UPDATE users SET ref_bonus_given=1 WHERE user_id=?", (referred_id,))
    conn.commit()
    return {"referrer_id": referrer_id, "joined_bonus": 0}




def create_order(uid,pid,pname,credits_used,quantity=1,delivered_qty=0,
                 delivery_data=None,status="pending",payment_request_id=None,is_reseller=0):
    with _write_lock:
        conn=get_db(); c=conn.cursor()
        c.execute("INSERT INTO orders(user_id,product_id,product_name,credits_used,quantity,delivered_qty,status,delivery_data,payment_request_id,is_reseller) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (uid,pid,pname,credits_used,quantity,delivered_qty,status,delivery_data,payment_request_id,is_reseller))
        conn.commit(); oid=c.lastrowid
    _stats_cache.clear()
    # Owner alert — fire-and-forget DM to ADMIN_IDS on every new order (any channel).
    try:
        import html, notifier
        u=None
        try: u=get_user(uid)
        except Exception: pass
        who=html.escape(str((u and (u.get("first_name") or u.get("username"))) or ("ID "+str(uid))))
        tag=" (reseller)" if is_reseller else ""
        notifier.notify_admins("🛒 <b>New order</b> #%s%s\n%s ×%s\n💰 ₹%s · %s\n👤 %s"
                               % (oid, tag, html.escape(str(pname)), quantity, credits_used,
                                  html.escape(str(status).title()), who))
    except Exception:
        pass
    return oid

def get_order(oid):
    c=_order_cache.get(f"o_{oid}")
    if c: return c
    cur=get_db().cursor(); cur.execute("SELECT * FROM orders WHERE id=?",(oid,)); r=cur.fetchone()
    if r: d=dict(r); _order_cache.set(f"o_{oid}",d); return d
    return None

def get_user_orders(uid,limit=20):
    c=get_db().cursor(); c.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT ?",(uid,limit))
    return [dict(r) for r in c.fetchall()]

def get_pending_orders():
    c=get_db().cursor(); c.execute("SELECT * FROM orders WHERE status IN ('pending','processing') ORDER BY created_at ASC")
    return [dict(r) for r in c.fetchall()]

def get_all_orders(limit=50):
    c=get_db().cursor(); c.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT ?",(limit,))
    return [dict(r) for r in c.fetchall()]

def update_order_status(oid,status,delivery_data=None,delivery_time=None,admin_note=None,delivered_qty=None):
    sets=["status=?","updated_at=datetime('now')"]; vals=[status]
    if delivery_data  is not None: sets.append("delivery_data=?");  vals.append(delivery_data)
    if delivery_time  is not None: sets.append("delivery_time=?");  vals.append(delivery_time)
    if admin_note     is not None: sets.append("admin_note=?");     vals.append(admin_note)
    if delivered_qty  is not None: sets.append("delivered_qty=?");  vals.append(delivered_qty)
    vals.append(oid)
    _exec(f"UPDATE orders SET {','.join(sets)} WHERE id=?",vals)
    _order_cache.delete(f"o_{oid}"); _stats_cache.clear()

def cancel_order(oid):
    o=get_order(oid)
    if not o: return None
    update_order_status(oid,"cancelled",admin_note="Cancelled")
    refund_credits(o["user_id"],o["credits_used"],f"Order #{oid} refund")
    _order_cache.delete(f"o_{oid}"); return o

# ══════════════════════════════════════════════════════════
# STATS
# ══════════════════════════════════════════════════════════
def get_stats():
    c=_stats_cache.get("stats")
    if c: return c
    cur=get_db().cursor(); r={}
    for q,k in [
        ("SELECT COUNT(*) FROM users","total_users"),
        ("SELECT COUNT(*) FROM users WHERE approved=1","approved"),
        ("SELECT COUNT(*) FROM users WHERE approved=0 AND banned=0","pending"),
        ("SELECT COUNT(*) FROM users WHERE banned=1","banned"),
        ("SELECT COUNT(*) FROM orders","total_orders"),
        ("SELECT COUNT(*) FROM orders WHERE status IN ('pending','processing')","pending_orders"),
        ("SELECT COALESCE(SUM(credits_used),0) FROM orders WHERE status='delivered'","total_credits_spent"),
        ("SELECT COUNT(*) FROM payment_requests WHERE status='pending'","pending_payments"),
        ("SELECT COUNT(*) FROM resellers WHERE approved=0","pending_resellers"),
        ("SELECT COUNT(*) FROM resellers WHERE approved=1","active_resellers"),
    ]:
        cur.execute(q); r[k]=cur.fetchone()[0]
    _stats_cache.set("stats",r); return r

# ══════════════════════════════════════════════════════════
# VOUCHERS
# ══════════════════════════════════════════════════════════
def create_voucher(code,credits,created_by):
    try: _exec("INSERT INTO vouchers(code,credits,created_by) VALUES(?,?,?)",(code,credits,created_by)); return True
    except: return False

def redeem_voucher(code,uid):
    with _write_lock:
        conn=get_db(); c=conn.cursor()
        c.execute("SELECT * FROM vouchers WHERE code=?",(code,)); v=c.fetchone()
        if not v: return False,"Invalid voucher code.",0
        v=dict(v)
        if v["used"]: return False,"Voucher already used.",0
        conn.execute("UPDATE vouchers SET used=1,used_by=?,used_at=datetime('now') WHERE code=?",(uid,code))
        conn.execute("UPDATE users SET credits=credits+? WHERE user_id=?",(v["credits"],uid))
        conn.execute("INSERT INTO credit_logs(user_id,amount,reason,admin_id) VALUES(?,?,?,?)",(uid,v["credits"],f"Voucher:{code}",None))
        conn.commit()
    _user_cache.delete(uid); return True,"Voucher redeemed!",v["credits"]

def get_all_vouchers(limit=30):
    c=get_db().cursor(); c.execute("SELECT * FROM vouchers ORDER BY created_at DESC LIMIT ?",(limit,))
    return [dict(r) for r in c.fetchall()]

# ══════════════════════════════════════════════════════════
# BLOGS
# ══════════════════════════════════════════════════════════
def add_blog(title,content=None,link=None,product_id=None):
    _exec("INSERT INTO blogs(title,content,link,product_id) VALUES(?,?,?,?)",(title,content,link,product_id))

def get_blogs(limit=20):
    c=get_db().cursor(); c.execute("SELECT * FROM blogs WHERE published=1 ORDER BY created_at DESC LIMIT ?",(limit,))
    return [dict(r) for r in c.fetchall()]

def get_all_blogs(limit=30):
    c=get_db().cursor(); c.execute("SELECT * FROM blogs ORDER BY created_at DESC LIMIT ?",(limit,))
    return [dict(r) for r in c.fetchall()]

# ══════════════════════════════════════════════════════════
# PRODUCT REQUESTS
# ══════════════════════════════════════════════════════════
def create_product_request(uid,text): _exec("INSERT INTO product_requests(user_id,request_text) VALUES(?,?)",(uid,text))
def get_pending_requests():
    c=get_db().cursor(); c.execute("SELECT * FROM product_requests WHERE status='pending' ORDER BY created_at DESC")
    return [dict(r) for r in c.fetchall()]
def reply_product_request(rid,reply): _exec("UPDATE product_requests SET status='replied',admin_reply=? WHERE id=?",(reply,rid))
def get_request(rid):
    c=get_db().cursor(); c.execute("SELECT * FROM product_requests WHERE id=?",(rid,)); r=c.fetchone(); return dict(r) if r else None

# ══════════════════════════════════════════════════════════
# MODERATORS
# ══════════════════════════════════════════════════════════
def add_moderator(uid,added_by,permissions="products,approvals,orders,chat,payments"):
    try: _exec("INSERT OR REPLACE INTO moderators(user_id,added_by,permissions) VALUES(?,?,?)",(uid,added_by,permissions)); return True
    except: return False
def remove_moderator(uid): _exec("DELETE FROM moderators WHERE user_id=?",(uid,))
def get_moderator(uid):
    c=get_db().cursor(); c.execute("SELECT * FROM moderators WHERE user_id=?",(uid,)); r=c.fetchone(); return dict(r) if r else None
def get_all_moderators():
    c=get_db().cursor(); c.execute("SELECT * FROM moderators"); return [dict(r) for r in c.fetchall()]
def mod_has_perm(uid,perm):
    m=get_moderator(uid)
    if not m: return False
    return perm in m.get("permissions","").split(",")

# ══════════════════════════════════════════════════════════
# CHAT REQUESTS
# ══════════════════════════════════════════════════════════
def create_chat_request(uid,topic):
    with _write_lock:
        conn=get_db(); conn.execute("INSERT INTO chat_requests(user_id,topic) VALUES(?,?)",(uid,topic)); conn.commit()
        c=conn.cursor(); c.execute("SELECT last_insert_rowid()"); return c.fetchone()[0]
def get_pending_chat_requests():
    c=get_db().cursor(); c.execute("SELECT * FROM chat_requests WHERE status='pending' ORDER BY created_at ASC")
    return [dict(r) for r in c.fetchall()]
def accept_chat_request(rid,handler_id): _exec("UPDATE chat_requests SET status='accepted',handled_by=? WHERE id=?",(handler_id,rid))
def get_chat_request(rid):
    c=get_db().cursor(); c.execute("SELECT * FROM chat_requests WHERE id=?",(rid,)); r=c.fetchone(); return dict(r) if r else None
def close_chat_request(rid): _exec("UPDATE chat_requests SET status='closed' WHERE id=?",(rid,))

# ══════════════════════════════════════════════════════════
# PAYMENT METHODS
# ══════════════════════════════════════════════════════════
def get_payment_methods(active_only=True):
    c=_pm_cache.get(f"pm_{'active' if active_only else 'all'}")
    if c: return c
    cur=get_db().cursor()
    if active_only: cur.execute("SELECT * FROM payment_methods WHERE active=1 ORDER BY sort_order,id")
    else: cur.execute("SELECT * FROM payment_methods ORDER BY sort_order,id")
    r=[dict(x) for x in cur.fetchall()]; _pm_cache.set(f"pm_{'active' if active_only else 'all'}",r); return r

def get_payment_method(mid):
    cur=get_db().cursor(); cur.execute("SELECT * FROM payment_methods WHERE id=?",(mid,))
    r=cur.fetchone(); return dict(r) if r else None

def add_payment_method(method_type,display_name,value,extra_note=None,sort_order=0):
    with _write_lock:
        conn=get_db(); c=conn.cursor()
        c.execute("INSERT INTO payment_methods(method_type,display_name,value,extra_note,sort_order) VALUES(?,?,?,?,?)",
                  (method_type,display_name,value,extra_note,sort_order))
        conn.commit(); mid=c.lastrowid
    _pm_cache.clear(); return mid

def update_payment_method(mid,**kwargs):
    sets=[]; vals=[]
    for k,v in kwargs.items():
        if k in ("display_name","value","extra_note","active","sort_order","image_file","pay_link","upi_link_on"):
            sets.append(f"{k}=?"); vals.append(v)
    if not sets: return
    vals.append(mid); _exec(f"UPDATE payment_methods SET {','.join(sets)} WHERE id=?",vals); _pm_cache.clear()

def toggle_payment_method(mid,active): _exec("UPDATE payment_methods SET active=? WHERE id=?",(active,mid)); _pm_cache.clear()
def delete_payment_method(mid): _exec("DELETE FROM payment_methods WHERE id=?",(mid,)); _pm_cache.clear()
def set_payment_method_qr(mid,image_file): _exec("UPDATE payment_methods SET image_file=? WHERE id=?",(image_file,mid)); _pm_cache.clear()

# ══════════════════════════════════════════════════════════
# PAYMENT REQUESTS
# ══════════════════════════════════════════════════════════
def create_payment_request(uid,method_id,amount_credits,amount_display,
                           purpose="wallet",product_id=None,product_qty=1):
    with _write_lock:
        conn=get_db(); c=conn.cursor()
        c.execute("INSERT INTO payment_requests(user_id,method_id,amount_credits,amount_display,purpose,product_id,product_qty) VALUES(?,?,?,?,?,?,?)",
                  (uid,method_id,amount_credits,amount_display,purpose,product_id,product_qty))
        conn.commit(); rid=c.lastrowid
    _stats_cache.clear(); return rid

def get_payment_request(rid):
    c=get_db().cursor(); c.execute("SELECT * FROM payment_requests WHERE id=?",(rid,))
    r=c.fetchone(); return dict(r) if r else None

def update_payment_request(rid,**kwargs):
    sets=["updated_at=datetime('now')"]; vals=[]
    for k,v in kwargs.items():
        if k in ("txn_id","screenshot_file_id","status","order_id","admin_note","handled_by"):
            sets.append(f"{k}=?"); vals.append(v)
    vals.append(rid); _exec(f"UPDATE payment_requests SET {','.join(sets)} WHERE id=?",vals); _stats_cache.clear()

def get_pending_payment_requests():
    c=get_db().cursor(); c.execute("SELECT * FROM payment_requests WHERE status='pending' ORDER BY created_at ASC")
    return [dict(r) for r in c.fetchall()]

def get_all_payment_requests(limit=50):
    c=get_db().cursor(); c.execute("SELECT * FROM payment_requests ORDER BY created_at DESC LIMIT ?",(limit,))
    return [dict(r) for r in c.fetchall()]

def get_user_payment_requests(uid,limit=10):
    c=get_db().cursor(); c.execute("SELECT * FROM payment_requests WHERE user_id=? ORDER BY created_at DESC LIMIT ?",(uid,limit))
    return [dict(r) for r in c.fetchall()]

# ══════════════════════════════════════════════════════════
# RESELLERS
# ══════════════════════════════════════════════════════════
def apply_reseller(uid):
    """User applies for reseller — starts as pending."""
    try:
        _exec("INSERT OR IGNORE INTO resellers(user_id,approved) VALUES(?,0)",(uid,))
        return True
    except: return False

def get_reseller(uid):
    c=get_db().cursor(); c.execute("SELECT * FROM resellers WHERE user_id=?",(uid,))
    r=c.fetchone(); return dict(r) if r else None

def approve_reseller(uid,admin_id,discount_pct=20):
    _exec("UPDATE resellers SET approved=1,approved_at=datetime('now'),approved_by=?,discount_pct=? WHERE user_id=?",
          (admin_id,discount_pct,uid))
    _reseller_cache.clear(); _stats_cache.clear()

def reject_reseller(uid):
    _exec("DELETE FROM resellers WHERE user_id=?",(uid,))
    _reseller_cache.clear(); _stats_cache.clear()

def set_reseller_discount(uid,discount_pct):
    _exec("UPDATE resellers SET discount_pct=? WHERE user_id=?",(discount_pct,uid))
    _reseller_cache.clear()

def get_all_resellers(approved_only=False):
    c=get_db().cursor()
    if approved_only:
        c.execute("SELECT * FROM resellers WHERE approved=1 ORDER BY approved_at DESC")
    else:
        c.execute("SELECT * FROM resellers ORDER BY applied_at DESC")
    return [dict(r) for r in c.fetchall()]

def get_pending_resellers():
    c=get_db().cursor(); c.execute("SELECT * FROM resellers WHERE approved=0 ORDER BY applied_at ASC")
    return [dict(r) for r in c.fetchall()]

def is_approved_reseller(uid):
    c=_reseller_cache.get(f"r_{uid}")
    if c is not None: return c
    r=get_reseller(uid)
    result = bool(r and r["approved"]==1)
    _reseller_cache.set(f"r_{uid}",result); return result

def remove_reseller(uid):
    _exec("DELETE FROM resellers WHERE user_id=?",(uid,))
    _reseller_cache.delete(f"r_{uid}"); _stats_cache.clear()

# ── Reseller price overrides ──
def get_reseller_price(product_id):
    """Get reseller-specific price for a product. Returns None if not overridden."""
    c=get_db().cursor(); c.execute("SELECT price_inr FROM reseller_prices WHERE product_id=?",(product_id,))
    r=c.fetchone(); return r["price_inr"] if r else None

def set_reseller_price(product_id, price_inr):
    """Set a specific reseller price for one product."""
    _exec("INSERT OR REPLACE INTO reseller_prices(product_id,price_inr,updated_at) VALUES(?,?,datetime('now'))",
          (product_id,price_inr))
    _reseller_cache.clear()

def bulk_set_reseller_prices(discount_pct):
    """Set reseller prices for ALL active products using a % discount off user price."""
    prods = get_products()
    with _write_lock:
        conn=get_db()
        for p in prods:
            res_price = max(1, int(round(p["price"] * (1 - discount_pct/100))))
            conn.execute("INSERT OR REPLACE INTO reseller_prices(product_id,price_inr,updated_at) VALUES(?,?,datetime('now'))",
                         (p["id"], res_price))
        conn.commit()
    _reseller_cache.clear()

def get_all_reseller_prices():
    c=get_db().cursor(); c.execute("SELECT * FROM reseller_prices")
    return {r["product_id"]: r["price_inr"] for r in c.fetchall()}

def get_effective_reseller_price(product_id, user_price, discount_pct=20):
    """Return reseller price — override if set, otherwise apply discount_pct."""
    override = get_reseller_price(product_id)
    if override is not None: return override
    return max(1, int(round(user_price * (1 - discount_pct/100))))
