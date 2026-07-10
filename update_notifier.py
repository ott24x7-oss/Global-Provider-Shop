"""Backend-controlled Telegram update channel notifications."""
from __future__ import annotations

import asyncio
import os
import random
import re
import html
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from telegram import InlineKeyboardMarkup

import database as db
import stock_manager as sm
from button_styles import styled_button, raw_button
from config import BOT_TOKEN
from helpers import fmt_price
from product_visuals import getProductEmoji, getBrandIcon

SETTING_DEFAULTS = {
    "updates_channel_id": "",
    "updates_channel_username": "",
    "updates_group_id": "",
    "enable_auto_stock_posts": "1",
    "enable_price_update_posts": "1",
    "enable_purchase_proof_posts": "1",
    "enable_deposit_posts": "1",
    "enable_referral_posts": "1",
    "enable_direct_update_broadcast": "1",
    "enable_auto_offers": "0",
    "enable_offer_broadcast": "1",
    "offer_markup_pct": "10",
    "offer_start_hour": "9",
    "offer_end_hour": "22",
    "enable_fake_purchase": "0",
    "fake_purchase_interval_hours": "3",
    "enable_fake_deposit": "0",
    "fake_deposit_interval_hours": "3",
    "fake_deposit_min": "200",
    "fake_deposit_max": "2000",
    "channel_burst_max": "6",
    "channel_burst_window_secs": "120",
}


def _visible_text(t) -> str:
    """The message text with HTML tags + whitespace removed. Used as an empty-post
    guard so the bot NEVER pushes a blank message to the channel (Telegram rejects an
    empty message, and a stray empty payload would otherwise show as a blank post)."""
    return re.sub(r"<[^>]+>", "", str(t or "")).strip()


def get_setting(name: str) -> str:
    env_name = name.upper()
    value = os.environ.get(env_name)
    if value is not None and str(value).strip() != "":
        return str(value).strip()
    try:
        return str(db.get_setting(name, SETTING_DEFAULTS.get(name, "")) or "").strip()
    except Exception:
        return SETTING_DEFAULTS.get(name, "")


def enabled(name: str) -> bool:
    return get_setting(name).lower() in {"1", "true", "yes", "on", "enabled"}


# Money / user-activity events are PRIVATE: admins are notified by direct DM
# (see payment.py and user_panel.py), and they must NEVER be posted to the public
# updates channel/group. Only product events (new stock, restock, price changes)
# are posted publicly. This is enforced regardless of the legacy per-type toggles.
ADMIN_ONLY_POST_TYPES = {"purchase", "deposit", "manual_balance", "referral"}


def _targets() -> list[str]:
    targets = []
    for key in ("updates_channel_id", "updates_channel_username", "updates_group_id"):
        value = get_setting(key)
        if value and value not in targets:
            targets.append(value)
    return targets


def _public_start_link(product_id: int) -> str | None:
    bot_user = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
    if not bot_user:
        return None
    return f"https://t.me/{bot_user}?start=buy_{product_id}"

def _bot_link() -> str | None:
    bot_user = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
    return f"https://t.me/{bot_user}" if bot_user else None


def _stock_message(product: dict[str, Any], event_type: str = "stock", old_stock: int | None = None, old_price: int | None = None) -> str:
    cid, uni = getBrandIcon(product)   # brand custom-emoji logo / unicode override
    icon = ('<tg-emoji emoji-id="%s">%s</tg-emoji>' % (cid, getProductEmoji(product) or "📦")) if cid else (uni or "📦")
    stock = sm.get_stock_count(product.get("stock_file") or "")
    name = html.escape(str(product.get("name") or "Product"))
    title = "🏷️ Price updated!" if event_type == "price" else "🆕 New stock available!"
    lines = [
        f"<b>{title}</b>",
        "",
        f"🛍 <b>Product:</b> {icon} {name}",
        f"➕ <b>Available Now:</b> {stock}",
        "",
        "<i>Hurry up and buy now from the store!</i> 🛒",
        "",
        f"💰 <b>Price:</b> {fmt_price(product.get('price', 0))}",
    ]
    if old_price is not None and event_type == "price":
        lines.append(f"🏷️ <b>Old Price:</b> {fmt_price(old_price)}")
    return "\n".join(lines)


def _stock_keyboard(product: dict[str, Any]) -> InlineKeyboardMarkup:
    cid, uni = getBrandIcon(product)
    name = str(product.get("name") or "Product")
    label = name if cid else ((uni + " " + name) if uni else name)   # product name as the button
    kw = {"icon_custom_emoji_id": cid} if cid else None               # brand logo as the icon
    url = _public_start_link(int(product["id"]))
    if url:
        buy = styled_button(label, url=url, action_type="success", api_kwargs=kw)
    else:
        buy = styled_button(label, callback_data="buy_" + str(product["id"]), action_type="success", api_kwargs=kw)
    rows = [[buy]]
    if product.get("activation_guide"):
        rows.append([styled_button("Reference", url=product["activation_guide"], action_type="open")])
    return InlineKeyboardMarkup(rows)


def _mask_user(value: Any) -> str:
    s = str(value or "").strip()
    if not s:
        return "**"
    if s.startswith("@"):
        return s[:3] + "***"
    return s[:2] + "***" + s[-2:] if len(s) > 4 else "**"


def _safe(value: Any) -> str:
    return html.escape(str(value or ""))


def _generic_message(post_type: str, payload: dict[str, Any]) -> str:
    if post_type == "purchase":
        product = payload.get("product") or {}
        return "\n".join([
            "<b>🛒 New Purchase!</b>",
            "",
            "👤 <b>User:</b> " + _safe(_mask_user(payload.get("username_masked") or payload.get("user_id"))),
            "📦 <b>Product:</b> " + getProductEmoji(product) + " " + _safe(product.get("name") or payload.get("product_name") or "Product"),
            "🔢 <b>QTY:</b> " + _safe(payload.get("qty", 1)),
            "💰 <b>Total:</b> " + fmt_price(payload.get("amount", 0)),
        ])
    if post_type == "deposit":
        return "\n".join([
            "<b>💳 New Deposit!</b>",
            "",
            "👤 <b>User:</b> " + _safe(_mask_user(payload.get("username_masked") or payload.get("user_id"))),
            "💰 <b>Amount:</b> " + fmt_price(payload.get("amount", 0)),
            "🟢 <b>Status:</b> " + _safe(str(payload.get("status", "approved")).title()),
        ])
    if post_type == "manual_balance":
        return "\n".join([
            "<b>🎁 Admin Balance Gift!</b>",
            "",
            "👤 <b>User:</b> " + _safe(_mask_user(payload.get("user_id"))),
            "💰 <b>Added:</b> " + fmt_price(payload.get("amount", 0)),
        ])
    if post_type == "referral":
        return "\n".join([
            "<b>🏆 Referral Reward Unlocked!</b>",
            "",
            "👤 <b>User:</b> " + _safe(_mask_user(payload.get("user_id"))),
            "💰 <b>Reward:</b> " + fmt_price(payload.get("amount", 0)),
        ])
    return _safe(payload.get("text") or "")


async def sendUpdatePost(bot, post_type: str, payload: dict[str, Any]) -> int:
    # Deposit / purchase / balance / referral are private — admins get a direct DM;
    # they are never posted to the public channel.
    if post_type in ADMIN_ONLY_POST_TYPES:
        return 0
    if post_type in {"new_stock", "restock"} and not enabled("enable_auto_stock_posts"):
        return 0
    if post_type == "price_update" and not enabled("enable_price_update_posts"):
        return 0
    product = payload.get("product") or {}
    if post_type in {"new_stock", "restock", "price_update"}:
        event = "price" if post_type == "price_update" else ("restock" if post_type == "restock" else "new")
        text = _stock_message(product, event, payload.get("old_stock"), payload.get("old_price"))
        markup = _stock_keyboard(product)
    else:
        text = _generic_message(post_type, payload)
        markup = None
    if not _visible_text(text):
        return 0   # never post a blank message
    if not _burst_allow(post_type):
        return 0   # over the burst cap — don't flood the channel
    sent = 0
    for target in _targets():
        try:
            await bot.send_message(chat_id=target, text=text, parse_mode="HTML", reply_markup=markup)
            sent += 1
        except Exception as e:
            print("⚠️ Channel post failed for %s: %s" % (target, e))
    # Also DM bot users (non-blocking + throttled) so users not in the channel see it.
    if enabled("enable_direct_update_broadcast") and post_type in {"new_stock", "restock", "price_update"}:
        asyncio.create_task(_broadcast_to_users(bot, text, markup))
    return sent


async def _broadcast_to_users(bot, text: str, markup) -> None:
    """DM an update to every user in the background, throttled to respect Telegram limits."""
    try:
        users = db.get_all_users()
    except Exception:
        return
    for i, user in enumerate(users):
        try:
            await bot.send_message(chat_id=user["user_id"], text=text, parse_mode="HTML", reply_markup=markup)
        except Exception:
            pass
        if (i + 1) % 20 == 0:
            await asyncio.sleep(1)


async def sendStockNotification(bot, product: dict[str, Any], eventType: str = "restock", old_stock: int | None = None) -> int:
    return await sendUpdatePost(bot, "restock" if eventType == "restock" else "new_stock", {"product": product, "old_stock": old_stock})


# ── Channel burst guard ──────────────────────────────────────────────────────
# A single admin action can fan out into many event posts — e.g. a BULK stock
# upload calls sendUpdatePost*("new_stock") once per product, which would otherwise
# spam the updates channel with 15-20 messages in seconds. This sliding-window cap
# lets the normal trickle through (a lone stock add, sporadic purchase proofs) but
# hard-stops a burst: at most `channel_burst_max` event-posts per
# `channel_burst_window_secs`; the excess is dropped (and logged). Scheduled offer /
# social-proof posts DON'T go through here (they self-gate to ~1/hour), so this only
# ever trims a genuine flood — never the schedule the admin set up.
_burst_lock = threading.Lock()
_burst_times: list[float] = []


def _burst_cfg(name: str, default: int, floor: int) -> int:
    try:
        return max(floor, int(get_setting(name) or default))
    except Exception:
        return default


def _burst_allow(post_type: str) -> bool:
    """Record + allow one channel post, unless we're already over the burst cap in
    the current sliding window (then drop it). Fails OPEN on any internal error so a
    guard bug can never silence the channel."""
    try:
        now = time.time()
        window = _burst_cfg("channel_burst_window_secs", 120, 10)
        cap = _burst_cfg("channel_burst_max", 6, 1)
        with _burst_lock:
            cutoff = now - window
            _burst_times[:] = [t for t in _burst_times if t >= cutoff]
            if len(_burst_times) >= cap:
                print("⚠️ Channel burst guard: dropped %s post (%d already sent within %ds; cap %d)"
                      % (post_type, len(_burst_times), window, cap))
                return False
            _burst_times.append(now)
            return True
    except Exception:
        return True


def _raw_send(chat_id: str, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
    if not BOT_TOKEN:
        return False
    if not _visible_text(text):
        return False   # never post a blank message
    fields = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        import json
        fields["reply_markup"] = json.dumps(reply_markup)
    try:
        body = urllib.parse.urlencode(fields).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", data=body, timeout=10)
        return True
    except Exception:
        return False


def _raw_send_verbose(chat_id, text, reply_markup=None):
    """Like _raw_send but returns (ok, error_description) for diagnostics + logging."""
    if not BOT_TOKEN:
        return False, "BOT_TOKEN not set"
    if not _visible_text(text):
        return False, "skipped: empty message"   # never post a blank message
    fields = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        fields["reply_markup"] = json.dumps(reply_markup)
    try:
        body = urllib.parse.urlencode(fields).encode()
        resp = urllib.request.urlopen(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", data=body, timeout=10)
        data = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
        return (bool(data.get("ok")), None if data.get("ok") else str(data.get("description") or "unknown error"))
    except urllib.error.HTTPError as e:
        try:
            return False, str(json.loads(e.read().decode("utf-8", "ignore")).get("description") or e)
        except Exception:
            return False, "HTTP error %s" % getattr(e, "code", "?")
    except Exception as e:
        return False, str(e)


def test_channel_post():
    """Send a test post to each configured target; return a diagnostic dict."""
    targets = _targets()
    results = []
    if targets:
        text = "✅ <b>Test post</b> — your updates channel is connected. Stock alerts will appear here."
        for t in targets:
            ok, err = _raw_send_verbose(t, text)
            results.append({"target": t, "ok": ok, "error": err})
    return {
        "targets": targets,
        "results": results,
        "auto_stock_posts": enabled("enable_auto_stock_posts"),
        "broadcast": enabled("enable_direct_update_broadcast"),
    }


def sendUpdatePostRaw(post_type: str, payload: dict[str, Any]) -> int:
    # Deposit / purchase / balance / referral are private — admins get a direct DM;
    # they are never posted to the public channel.
    if post_type in ADMIN_ONLY_POST_TYPES:
        return 0
    if post_type in {"new_stock", "restock"} and not enabled("enable_auto_stock_posts"):
        return 0
    if post_type == "price_update" and not enabled("enable_price_update_posts"):
        return 0
    product = payload.get("product") or {}
    if post_type in {"new_stock", "restock", "price_update"}:
        event = "price" if post_type == "price_update" else ("restock" if post_type == "restock" else "new")
        text = _stock_message(product, event, payload.get("old_stock"), payload.get("old_price"))
        url = _public_start_link(int(product["id"])) if product.get("id") else None
        _cid, _uni = getBrandIcon(product)
        _name = str(product.get("name") or "Product")
        _label = _name if _cid else ((_uni + " " + _name) if _uni else _name)
        button = raw_button(_label, action_type="success", url=url) if url else raw_button(_label, callback_data="buy_" + str(product.get("id")), action_type="success")
        if _cid:
            button["icon_custom_emoji_id"] = _cid
        markup = {"inline_keyboard": [[button]]}
    else:
        text = _generic_message(post_type, payload)
        markup = None
    if not _burst_allow(post_type):
        return 0   # over the burst cap — don't flood the channel (e.g. bulk stock upload)
    sent = 0
    for target in _targets():
        ok, err = _raw_send_verbose(target, text, markup)
        if ok:
            sent += 1
        else:
            print("⚠️ Channel post failed for %s: %s" % (target, err))
    if enabled("enable_direct_update_broadcast") and post_type in {"new_stock", "restock", "price_update"}:
        _broadcast_raw_bg(text, markup)
    return sent


def _broadcast_raw_bg(text: str, markup: dict[str, Any] | None) -> None:
    """DM all users via the raw HTTP API in a background thread, throttled — so the
    web 'Add stock' request returns instantly instead of blocking on every send."""
    def _run():
        try:
            users = db.get_all_users()
        except Exception:
            return
        for i, user in enumerate(users):
            _raw_send(str(user["user_id"]), text, markup)
            if (i + 1) % 20 == 0:
                time.sleep(1)
    try:
        threading.Thread(target=_run, daemon=True).start()
    except Exception:
        pass


def notify_stock_raw(product_id: int, old_stock: int = 0, event_type: str = "restock") -> int:
    product = db.get_product(product_id)
    if not product:
        return 0
    return sendUpdatePostRaw("restock" if event_type == "restock" else "new_stock", {"product": product, "old_stock": old_stock})


def notify_price_raw(product_id: int, old_price: int | None = None) -> int:
    product = db.get_product(product_id)
    if not product:
        return 0
    return sendUpdatePostRaw("price_update", {"product": product, "old_price": old_price})


# ── Auto-post offers (scheduled "Amazing Discount!" posts) ──
def auto_offers_enabled() -> bool:
    return enabled("enable_auto_offers")

def _ist_hour() -> int:
    from datetime import datetime, timezone, timedelta
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).hour

def _offer_markup_pct() -> float:
    try:
        return max(0.0, float(get_setting("offer_markup_pct") or "10"))
    except Exception:
        return 10.0

def _offer_hours():
    def _i(name, default):
        try:
            return int(get_setting(name) or default)
        except Exception:
            return default
    return _i("offer_start_hour", 9), _i("offer_end_hour", 22)

def _pick_offer_product():
    """Next product to feature, rotating. If the admin picked specific products
    (offer_product_ids in settings), rotate only those; otherwise rotate all active,
    preferring in-stock auto products."""
    prods = [p for p in db.get_products() if p.get("active", 1)]
    if not prods:
        return None
    sel = (get_setting("offer_product_ids") or "").strip()
    pool = []
    if sel:
        by_id = {str(p["id"]): p for p in prods}
        pool = [by_id[i.strip()] for i in sel.split(",") if i.strip() in by_id]
    if not pool:
        instock = [p for p in prods if str(p.get("delivery_type")) == "auto"
                   and sm.get_stock_count(p.get("stock_file") or "") > 0]
        pool = instock or prods
    if not pool:
        return None
    last = get_setting("offer_last_id")
    nxt = pool[0]
    if last:
        ids = [str(p["id"]) for p in pool]
        if str(last) in ids:
            nxt = pool[(ids.index(str(last)) + 1) % len(pool)]
    db.set_setting("offer_last_id", str(nxt["id"]))
    return nxt

def _offer_message(product: dict) -> str:
    cid, uni = getBrandIcon(product)   # brand custom-emoji logo / unicode override
    icon = ('<tg-emoji emoji-id="%s">%s</tg-emoji>' % (cid, getProductEmoji(product) or "📦")) if cid else (uni or "📦")
    name = html.escape(str(product.get("name") or "Product"))
    new_price = product.get("price", 0) or 0
    old_price = int(round(new_price * (1 + _offer_markup_pct() / 100.0)))
    if old_price <= new_price:
        old_price = new_price + 1
    return "\n".join([
        "<b>💸 Amazing Discount! 🔥</b>",
        "",
        f"🛍 <b>Product:</b> {icon} {name}",
        f"<b>Old price:</b> <s>{fmt_price(old_price)}</s>",
        f"<b>New price:</b> <b>{fmt_price(new_price)}</b> only!",
        "",
        "<i>Hurry up and buy now from the store!</i> 🛒",
    ])

def post_offer_now(force: bool = False) -> int:
    """Post one discount offer (raw HTTP). Scheduled hourly: only posts inside the
    IST window and when enabled (deduped ~50min). force=True bypasses the gates for
    the web 'Post one now' button and posts to the channel only (no user DMs)."""
    if not force:
        if not auto_offers_enabled():
            return 0
        start, end = _offer_hours()
        if not (start <= _ist_hour() <= end):
            return 0
        try:
            last_ts = float(get_setting("offer_last_ts") or 0)
        except Exception:
            last_ts = 0
        if time.time() - last_ts < 3000:      # ~50 min — dedupe across redeploys
            return 0
    product = _pick_offer_product()
    if not product:
        return 0
    text = _offer_message(product)
    url = _public_start_link(int(product["id"])) if product.get("id") else None
    _cid, _uni = getBrandIcon(product)
    _name = str(product.get("name") or "Product")
    _label = _name if _cid else ((_uni + " " + _name) if _uni else _name)
    button = raw_button(_label, action_type="success", url=url) if url else \
        raw_button(_label, callback_data="buy_" + str(product.get("id")), action_type="success")
    if _cid:
        button["icon_custom_emoji_id"] = _cid
    markup = {"inline_keyboard": [[button]]}
    sent = 0
    for target in _targets():
        ok, err = _raw_send_verbose(target, text, markup)
        if ok:
            sent += 1
        else:
            print("⚠️ Offer post failed for %s: %s" % (target, err))
    if not force and enabled("enable_offer_broadcast"):   # offers DM users by default (post in bot too)
        _broadcast_raw_bg(text, markup)
    if not force:
        db.set_setting("offer_last_ts", str(int(time.time())))
    return sent


# ── Fake "social proof" notifications (admin-configured purchases + deposits) ──
_FAKE_NAMES = ["Rahul", "Priya", "Amit", "Sneha", "Vikram", "Anjali", "Rohan", "Neha",
               "Arjun", "Pooja", "Karan", "Divya", "Sahil", "Ritu", "Manish", "Kavya",
               "Aditya", "Simran", "Vivek", "Megha", "Rajat", "Isha", "Nikhil", "Tanya",
               "Deepak", "Ananya", "Harsh", "Shreya", "Gaurav", "Pallavi"]
_FAKE_CITIES = ["Mumbai", "Delhi", "Bengaluru", "Pune", "Hyderabad", "Chennai", "Kolkata",
                "Jaipur", "Ahmedabad", "Lucknow", "Surat", "Indore", "Chandigarh", "Noida",
                "Bhopal", "Patna", "Nagpur", "Kochi", "Guwahati", "Dehradun"]

def _social_window_ok() -> bool:
    """Don't post fake social proof overnight (8am–11pm IST)."""
    return 8 <= _ist_hour() <= 23

def _fake_interval(key: str, default: int = 3) -> int:
    try:
        return max(1, int(get_setting(key) or default))
    except Exception:
        return default

def _fake_due(enable_key: str, interval_key: str, last_key: str) -> bool:
    if not enabled(enable_key) or not _social_window_ok():
        return False
    try:
        last = float(get_setting(last_key) or 0)
    except Exception:
        last = 0
    return (time.time() - last) >= (_fake_interval(interval_key) * 3600 - 120)

def _fake_when() -> str:
    return random.choice(["just now", "1 min ago", "2 min ago", "3 min ago", "5 min ago",
                          "8 min ago", "12 min ago", "15 min ago", "21 min ago"])

# ---- Fake purchase ----
def _fake_purchase_pool():
    prods = [p for p in db.get_products() if p.get("active", 1)]
    sel = (get_setting("fake_purchase_product_ids") or "").strip()
    if sel:
        by_id = {str(p["id"]): p for p in prods}
        pool = [by_id[i.strip()] for i in sel.split(",") if i.strip() in by_id]
        if pool:
            return pool
    return prods

def _fake_purchase_message(product: dict) -> str:
    cid, uni = getBrandIcon(product)
    icon = ('<tg-emoji emoji-id="%s">%s</tg-emoji>' % (cid, getProductEmoji(product) or "📦")) if cid else (uni or "📦")
    name = html.escape(str(product.get("name") or "Product"))
    return "\n".join([
        "🛒 <b>New Purchase!</b> ✅",
        "",
        f"{icon} <b>{name}</b>",
        f"👤 {random.choice(_FAKE_NAMES)} from {random.choice(_FAKE_CITIES)}",
        f"⚡ Delivered instantly · {_fake_when()}",
        "",
        "<i>Grab yours before it's gone!</i> 🔥",
    ])

def post_fake_purchase_now(force: bool = False) -> int:
    """Post one fake-purchase social-proof message. Scheduled hourly; self-gates by
    interval + IST window. force=True bypasses gates (web preview, channel only)."""
    # Policy: the public channel shows products only — no purchase content (real or
    # simulated). Remove this guard to re-enable social-proof posting.
    return 0
    if not force and not _fake_due("enable_fake_purchase", "fake_purchase_interval_hours", "fake_purchase_last_ts"):
        return 0
    pool = _fake_purchase_pool()
    if not pool:
        return 0
    product = random.choice(pool)
    text = _fake_purchase_message(product)
    url = _public_start_link(int(product["id"])) if product.get("id") else None
    cid, uni = getBrandIcon(product)
    name = str(product.get("name") or "Product")
    label = name if cid else ((uni + " " + name) if uni else name)
    button = raw_button("🛒 " + label, action_type="success", url=url) if url else \
        raw_button("🛒 " + label, callback_data="buy_" + str(product.get("id")), action_type="success")
    if cid:
        button["icon_custom_emoji_id"] = cid
    markup = {"inline_keyboard": [[button]]}
    sent = 0
    for target in _targets():
        ok, err = _raw_send_verbose(target, text, markup)
        if ok:
            sent += 1
        else:
            print("⚠️ Fake-purchase post failed for %s: %s" % (target, err))
    if not force:   # scheduled posts also DM all bot users (announcement), like offers
        _broadcast_raw_bg(text, markup)
    if not force:
        db.set_setting("fake_purchase_last_ts", str(int(time.time())))
    return sent

# ---- Fake deposit (mirrors the real "New Deposit!" channel template) ----
def _fake_deposit_amount() -> int:
    try:
        lo = int(float(get_setting("fake_deposit_min") or 200))
    except Exception:
        lo = 200
    try:
        hi = int(float(get_setting("fake_deposit_max") or 2000))
    except Exception:
        hi = 2000
    lo = max(1, lo)
    hi = max(lo, hi)
    step = 50 if (hi - lo) >= 400 else 10
    return max(lo, (random.randint(lo, hi) // step) * step)

def _fake_deposit_message() -> str:
    # Built by the SAME function as a real deposit post, so it's indistinguishable:
    #   💳 New Deposit! / 👤 User: 92***66 / 💰 Amount: ₹X (≈$Y) / 🟢 Status: Approved
    return _generic_message("deposit", {
        "user_id": random.randint(100000000, 9999999999),
        "amount": _fake_deposit_amount(),
        "status": "approved",
    })

def post_fake_deposit_now(force: bool = False) -> int:
    """Post one fake-deposit message that mirrors the real "New Deposit!" channel post
    (no inline button). Scheduled hourly; self-gates by interval + IST window.
    force=True bypasses the gates (web preview)."""
    # Policy: the public channel shows products only — no deposit content (real or
    # simulated). Remove this guard to re-enable social-proof posting.
    return 0
    if not force and not _fake_due("enable_fake_deposit", "fake_deposit_interval_hours", "fake_deposit_last_ts"):
        return 0
    text = _fake_deposit_message()
    sent = 0
    for target in _targets():
        ok, err = _raw_send_verbose(target, text)
        if ok:
            sent += 1
        else:
            print("⚠️ Fake-deposit post failed for %s: %s" % (target, err))
    if not force:   # scheduled posts also DM all bot users (announcement), like offers
        _broadcast_raw_bg(text, None)
    if not force:
        db.set_setting("fake_deposit_last_ts", str(int(time.time())))
    return sent

def post_social_proof() -> None:
    """Hourly entry point — each poster self-gates by its own interval + toggle."""
    try:
        post_fake_purchase_now()
    except Exception as e:
        print("fake-purchase error:", e)
    try:
        post_fake_deposit_now()
    except Exception as e:
        print("fake-deposit error:", e)
