"""\nAdmin Panel v5 — Full: orders, payments, chat, products, payment methods\n"""
from telegram import Update, InlineKeyboardButton, MessageEntity
from telegram.ext import ContextTypes
import html
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import (ADMIN_IDS, ADMIN_CONTACT, CATEGORIES,
                    PERM_PRODUCTS, PERM_APPROVALS, PERM_ORDERS, PERM_CHAT,
                    AUTO_DELETE_COMMAND_MSG, PAYMENT_METHOD_TYPES)
import database as db
import stock_manager as sm
from helpers import delete_msg, delete_after, fmt_price, fmt_bal, fmt_inr, inr_to_usd, current_usd_to_inr
import payment as pay_mod
import update_notifier as update_posts
import reseller_api
import product_visuals as pv
import payment_links as paylinks
import ai_client
import random, string, os, asyncio, re

# ── Role checks ──
def is_admin(uid): return uid in ADMIN_IDS
def is_mod(uid):   return db.get_moderator(uid) is not None
def is_staff(uid): return is_admin(uid) or is_mod(uid)
def can_do(uid, perm):
    if is_admin(uid): return True
    return db.mod_has_perm(uid, perm)

# ── State keys ──
_SKEYS = ["cr_uid","cr_mode","stock_pid","deliver_oid","edit_price_pid","bulk_edit_pid","bulk_edit_queue","bulk_edit_done",
          "adding_product","waiting_broadcast","waiting_promo","set_image_pid",
          "chat_with_uid","adding_blog","replying_request","adding_mod",
          "custom_chat_msg_uid","custom_voucher",
          # Payment method states
          "pm_adding_type","pm_adding_name","pm_adding_value","pm_adding_note",
          "pm_editing_mid","pm_editing_field",
          "rejecting_payment_rid","reject_custom_reason",
          "awaiting_brand_logos","editing_cmd","awaiting_paylink","awaiting_buylinks_search",
          "pk_search_k","bulk_adding_products",
          ]

def _cs(ctx):
    for k in _SKEYS: ctx.user_data.pop(k, None)
    pay_mod._clear_pay_state(ctx)

# ── Admin panel text ──
def _at():
    s = db.get_stats()
    pr = len(db.get_pending_requests())
    pp = s.get("pending_payments", 0)
    pr_res = s.get("pending_resellers", 0)
    ar_res = s.get("active_resellers", 0)
    return (
        "━━━━━━━━━━━━━━━━━━━━━━\n🛡  ADMIN PANEL\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 Users: {s['total_users']} (✅{s['approved']} 🚫{s['banned']})\n"
        f"🔌 API Users: {ar_res} active" + (f" | ⏳{pr_res} pending" if pr_res else "") + "\n"
        f"📦 Orders: {s['total_orders']} (⏳{s['pending_orders']} pending)\n"
        f"💰 Revenue: {fmt_price(s['total_credits_spent'])}\n"
        f"💳 Payments: ⏳{pp} pending\n"
        f"📝 Product Requests: {pr}\n"
        "━━━━━━━━━━━━━━━━━━━━━━"
    )

def _ak():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("━━━━ 📦 ORDERS ━━━━",     callback_data="noop")],
        [InlineKeyboardButton("⏳ Pending Orders",         callback_data="admin_pending_orders"),
         InlineKeyboardButton("📋 All Orders",            callback_data="admin_orders")],
        [InlineKeyboardButton("━━━━ 💳 PAYMENTS ━━━━",   callback_data="noop")],
        [InlineKeyboardButton("💳 Payments",              callback_data="admin_payments"),
         InlineKeyboardButton("💳 Pay Methods",           callback_data="admin_paymethods")],
        [InlineKeyboardButton("📋 All Payments",          callback_data="admin_payments_all")],
        [InlineKeyboardButton("━━━━ 🏪 PRODUCTS ━━━━",   callback_data="noop")],
        [InlineKeyboardButton("🏪 Products",              callback_data="admin_products"),
         InlineKeyboardButton("📥 Add Stock",             callback_data="admin_addstock")],
        [InlineKeyboardButton("📊 Check Stock Levels",    callback_data="admin_stock_check"),
         InlineKeyboardButton("🗂️ View/Delete Stock",     callback_data="admin_view_stock")],
        [InlineKeyboardButton("🔄 Bulk Change Delivery",  callback_data="admin_bulk_delivery")],
        [InlineKeyboardButton("━━━━ 👥 USERS ━━━━",       callback_data="noop")],
        [InlineKeyboardButton("👥 Users",                 callback_data="admin_users"),
         InlineKeyboardButton("🤝 Resellers",             callback_data="admin_resellers")],
        [InlineKeyboardButton("💰 Add Credits",           callback_data="admin_topup"),
         InlineKeyboardButton("➖ Deduct Credits",         callback_data="admin_deduct")],
        [InlineKeyboardButton("━━━━ 🎁 TOOLS ━━━━",       callback_data="noop")],
        [InlineKeyboardButton("🎟️ Create Voucher",       callback_data="admin_voucher"),
         InlineKeyboardButton("📃 Vouchers List",         callback_data="admin_vouchers_list")],
        [InlineKeyboardButton("📢 Broadcast",             callback_data="admin_broadcast"),
         InlineKeyboardButton("📸 Promo Photo",           callback_data="admin_promo")],
        [InlineKeyboardButton("━━━━ 💬 SUPPORT ━━━━",    callback_data="noop")],
        [InlineKeyboardButton("💬 Chat User",             callback_data="admin_chat"),
         InlineKeyboardButton("📩 Chat Requests",         callback_data="admin_chat_requests")],
        [InlineKeyboardButton("📝 Product Requests",      callback_data="admin_requests")],
        [InlineKeyboardButton("━━━━ ⚙️ SETTINGS ━━━━",   callback_data="noop")],
        [InlineKeyboardButton("📚 Blogs/Guides",          callback_data="admin_blogs"),
         InlineKeyboardButton("👮 Moderators",            callback_data="admin_moderators")],
        [InlineKeyboardButton("📦 Bulk Add Products",     callback_data="admin_bulk_add"),
         InlineKeyboardButton("💲 Reseller Prices",       callback_data="admin_reseller_prices")],
        [InlineKeyboardButton("💲 Bulk Edit Prices",      callback_data="admin_bulk_edit_prices")],
        [InlineKeyboardButton("━━━━ 🎁 REFERRAL ━━━━",   callback_data="noop")],
        [InlineKeyboardButton("🎁 Refer & Earn Settings", callback_data="admin_ref_settings")],
        [InlineKeyboardButton("💱 USDT Rate",             callback_data="admin_usdt_rate")],
        [InlineKeyboardButton("📊 All Referrals",         callback_data="admin_ref_list")],
        [InlineKeyboardButton("━━━━ 📊 REPORTS ━━━━",    callback_data="noop")],
        [InlineKeyboardButton("📊 Sales Report",          callback_data="admin_sales_report"),
         InlineKeyboardButton("📦 Bulk Stock Add",        callback_data="admin_bulk_stock")],
        [InlineKeyboardButton("━━━━ 📂 CATEGORIES ━━━━", callback_data="noop")],
        [InlineKeyboardButton("➕ New Category",           callback_data="admin_new_category"),
         InlineKeyboardButton("✏️ Rename Category",       callback_data="admin_rename_cat_menu")],
        [InlineKeyboardButton("━━━━ 📢 ACCESS ━━━━",     callback_data="noop")],
        [InlineKeyboardButton("📢 Force-Join Channels",    callback_data="fja_menu")],
        [InlineKeyboardButton("🎨 Appearance",            callback_data="appr_menu")],
    ])

def _mod_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Orders",     callback_data="admin_pending_orders"),
         InlineKeyboardButton("📝 Requests",   callback_data="admin_requests")],
        [InlineKeyboardButton("💳 Payments",   callback_data="admin_payments"),
         InlineKeyboardButton("🏪 Products",   callback_data="admin_products")],
        [InlineKeyboardButton("💬 Chat",       callback_data="admin_chat"),
         InlineKeyboardButton("📩 Chat Req.",  callback_data="admin_chat_requests")],
    ])

# Clean admin navigation. This intentionally shadows the older large _ak()
# above so admins see a focused menu instead of a long list of duplicate buttons.
def _ak():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Pending Orders", callback_data="admin_pending_orders"),
         InlineKeyboardButton("Pending Payments", callback_data="admin_payments")],
        [InlineKeyboardButton("Orders", callback_data="admin_menu_orders"),
         InlineKeyboardButton("Catalog", callback_data="admin_menu_catalog")],
        [InlineKeyboardButton("Users", callback_data="admin_menu_users"),
         InlineKeyboardButton("Support", callback_data="admin_menu_support")],
        [InlineKeyboardButton("API Management", callback_data="admin_api"),
         InlineKeyboardButton("💳 Payment Link", callback_data="admin_paylink")],
        [InlineKeyboardButton("Reports", callback_data="admin_sales_report"),
         InlineKeyboardButton("Growth", callback_data="admin_menu_growth")],
        [InlineKeyboardButton("Settings", callback_data="admin_menu_settings")],
    ])

def _admin_menu_payload(menu):
    menus = {
        "orders": (
            "Orders\n\nManage pending work, review all orders, and check sales performance.",
            [
                [InlineKeyboardButton("Pending Orders", callback_data="admin_pending_orders"),
                 InlineKeyboardButton("All Orders", callback_data="admin_orders")],
                [InlineKeyboardButton("Sales Report", callback_data="admin_sales_report")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "catalog": (
            "Catalog\n\nProducts, categories, delivery type, stock, and reseller pricing.",
            [
                [InlineKeyboardButton("Products", callback_data="admin_products"),
                 InlineKeyboardButton("Add Product", callback_data="admin_add_product")],
                [InlineKeyboardButton("Add Stock", callback_data="admin_addstock"),
                 InlineKeyboardButton("Stock Levels", callback_data="admin_stock_check")],
                [InlineKeyboardButton("View/Delete Stock", callback_data="admin_view_stock"),
                 InlineKeyboardButton("Bulk Stock Add", callback_data="admin_bulk_stock")],
                [InlineKeyboardButton("Delivery Type", callback_data="admin_bulk_delivery"),
                 InlineKeyboardButton("Bulk Add Products", callback_data="admin_bulk_add")],
                [InlineKeyboardButton("Reseller Prices", callback_data="admin_reseller_prices"),
                 InlineKeyboardButton("Bulk Edit Prices", callback_data="admin_bulk_edit_prices")],
                [InlineKeyboardButton("🔗 Buy Links (share)", callback_data="admin_buylinks")],
                [InlineKeyboardButton("Categories", callback_data="admin_menu_categories")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "categories": (
            "Categories\n\nCreate and rename product categories.",
            [
                [InlineKeyboardButton("New Category", callback_data="admin_new_category"),
                 InlineKeyboardButton("Rename Category", callback_data="admin_rename_cat_menu")],
                [InlineKeyboardButton("Catalog", callback_data="admin_menu_catalog"),
                 InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "users": (
            "Users\n\nCustomers, API users, wallet credits, and staff access.",
            [
                [InlineKeyboardButton("All Users", callback_data="admin_users"),
                 InlineKeyboardButton("API Users", callback_data="admin_api_users")],
                [InlineKeyboardButton("Add Credits", callback_data="admin_topup"),
                 InlineKeyboardButton("Deduct Credits", callback_data="admin_deduct")],
                [InlineKeyboardButton("Moderators", callback_data="admin_moderators")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "support": (
            "Support\n\nCustomer chat, product requests, content, and announcements.",
            [
                [InlineKeyboardButton("Chat User", callback_data="admin_chat"),
                 InlineKeyboardButton("Chat Requests", callback_data="admin_chat_requests")],
                [InlineKeyboardButton("Product Requests", callback_data="admin_requests"),
                 InlineKeyboardButton("Blogs/Guides", callback_data="admin_blogs")],
                [InlineKeyboardButton("Broadcast", callback_data="admin_broadcast"),
                 InlineKeyboardButton("Promo Photo", callback_data="admin_promo")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "growth": (
            "Growth\n\nVouchers, referrals, and reward tools.",
            [
                [InlineKeyboardButton("Create Voucher", callback_data="admin_voucher"),
                 InlineKeyboardButton("Vouchers", callback_data="admin_vouchers_list")],
                [InlineKeyboardButton("Referral Settings", callback_data="admin_ref_settings"),
                 InlineKeyboardButton("All Referrals", callback_data="admin_ref_list")],
                [InlineKeyboardButton("Ref Withdrawals", callback_data="admin_ref_withdrawals")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
        "settings": (
            "Settings\n\nPayment methods, API access, conversion rate, access rules, and shop appearance.",
            [
                [InlineKeyboardButton("Payment Methods", callback_data="admin_paymethods"),
                 InlineKeyboardButton("All Payments", callback_data="admin_payments_all")],
                [InlineKeyboardButton("API Management", callback_data="admin_api")],
                [InlineKeyboardButton("USDT Rate", callback_data="admin_usdt_rate"),
                 InlineKeyboardButton("Force-Join", callback_data="fja_menu")],
                [InlineKeyboardButton("Appearance", callback_data="appr_menu"),
                 InlineKeyboardButton("Brand Icons", callback_data="admin_brandlogos")],
                [InlineKeyboardButton("Bot Commands", callback_data="admin_botcmds")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")],
            ],
        ),
    }
    return menus.get(menu)

async def _show_admin_menu(q, menu):
    payload = _admin_menu_payload(menu)
    if not payload:
        await q.answer("Menu not found", show_alert=True)
        return
    text, rows = payload
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))

async def _usdt_rate_settings(q, context):
    rate = current_usd_to_inr()
    await q.edit_message_text(
        f"💱 USDT / USD Conversion Rate\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Current rate: *1 USDT = ₹{rate}*\n\n"
        f"✏️ Tap Set Rate to enter a new value.\n"
        f"Send `reset` to restore the default rate.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ Set Rate", callback_data="admin_set_usdt_rate")],
            [InlineKeyboardButton("◀ Admin", callback_data="admin_back")],
        ]))

# ══════════════════════════════════════════════════════════
# BRAND LOGOS — custom-emoji icons on shop brand buttons
# ══════════════════════════════════════════════════════════
def _brand_key(label):
    """Slug a brand label the SAME way the shop grid keys brands."""
    try:
        return pv.brand_of(label)[0]
    except Exception:
        return "".join(c for c in str(label).lower() if c.isalnum()) or "other"

def _shop_brand_labels():
    """Brand labels exactly as they appear in the shop grid (for admin guidance)."""
    try:
        seen = {}
        for p in db.get_products():
            if not p.get("active", 1):
                continue
            k, lbl = pv.brand_of(p["name"])
            seen.setdefault(k, lbl)
        return sorted(seen.values(), key=str.lower)
    except Exception:
        return []

# Trailing run of unicode emoji (emoticons, symbols, dingbats, arrows, flags, VS/ZWJ)
_EMOJI_RE = re.compile(
    "([\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
    "\U00002190-\U000021FF\U0001F1E6-\U0001F1FF\U0000FE00-\U0000FE0F"
    "\U0000200D\U000024C2\U00002139\U00002122\U000000A9\U000000AE]+)\\s*$"
)

def _parse_brand_logos(msg):
    """[(brand_label, value, kind), …] from a message — one brand per line.

    A line is "<brand name> <icon>" where <icon> is either a custom emoji
    (kind='custom', value=custom_emoji_id) or a plain unicode emoji
    (kind='unicode', value=the emoji). Telegram entity offsets are UTF-16 code
    units, so a line is mapped to its custom-emoji entities by UTF-16 position.
    """
    if msg is None:
        return []
    text = msg.text or msg.caption or ""
    entities = list(msg.entities or ()) or list(msg.caption_entities or ())
    ce = [e for e in entities if getattr(e, "type", None) == MessageEntity.CUSTOM_EMOJI]
    results, u16pos = [], 0
    for line in text.split("\n"):
        line_u16 = line.encode("utf-16-le")
        start, end = u16pos, u16pos + len(line_u16) // 2
        u16pos = end + 1  # +1 for the stripped "\n"
        line_ce = sorted([e for e in ce if start <= e.offset < end], key=lambda e: e.offset)
        if line_ce:
            first = line_ce[0]
            emoji_id = getattr(first, "custom_emoji_id", None)
            label = line_u16[:(first.offset - start) * 2].decode("utf-16-le", "ignore")
            label = label.strip().strip("=:|-").strip()
            if label and emoji_id:
                results.append((label, str(emoji_id), "custom"))
            continue
        m = _EMOJI_RE.search(line)
        if m:
            emoji = m.group(1).strip()
            label = line[:m.start()].strip().strip("=:|-").strip()
            if label and emoji:
                results.append((label, emoji, "unicode"))
    return results

async def _show_brand_logos(q):
    rows = db.get_brand_logo_rows()
    if rows:
        def _row(r):
            kind = r.get("kind") or "custom"
            icon = (r["emoji_id"] if kind == "unicode" else "🏷 logo")
            return "• <code>%s</code> — %s %s" % (r["brand_key"], icon, html.escape(r.get("label") or ""))
        listing = "\n".join(_row(r) for r in rows[:60])
        body = ("🎨 <b>Brand Icons</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "%d icon(s) set — shown on the shop's brand &amp; plan buttons:\n%s" % (len(rows), listing))
    else:
        body = ("🎨 <b>Brand Icons</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "No brand icons set yet.\n\n"
                "Tap <b>Set Icons</b> and send each brand with either a <b>custom-emoji logo</b> "
                "(from your pack) or a plain <b>emoji</b> to change how brands look in the shop.")
    kb = [[InlineKeyboardButton("➕ Set Icons (bulk)", callback_data="admin_brandlogos_add")]]
    if rows:
        kb.append([InlineKeyboardButton("🗑 Clear All", callback_data="admin_brandlogos_clear")])
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text(body, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))

async def _prompt_brand_logos(q, context):
    context.user_data["awaiting_brand_logos"] = True
    brands = _shop_brand_labels()
    sample = ", ".join(brands[:40]) if brands else "ChatGPT, Canva, Office…"
    await q.edit_message_text(
        "🎨 <b>Set Brand Icons</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send <b>one message</b>, one brand per line — the brand name, a space, then its icon. "
        "The icon can be a <b>custom-emoji logo</b> (from your pack) <i>or</i> a plain emoji:\n\n"
        "<code>ChatGPT</code> 🤖\n<code>Canva</code> 🎨\n<code>Office</code> 📊\n\n"
        "⚠️ Use the brand names exactly as they appear in your shop:\n<i>%s</i>\n\n"
        "💡 For a logo, type the name then tap the custom emoji so it appears <i>inline</i> "
        "(not sent as a separate sticker)." % html.escape(sample),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Cancel", callback_data="admin_brandlogos")]]))


# ══════════════════════════════════════════════════════════
# BOT COMMANDS — edit the /command menu (text/emoji + show-hide)
# ══════════════════════════════════════════════════════════
def _command_defaults():
    try:
        from user_panel import COMMAND_DEFAULTS
        return COMMAND_DEFAULTS
    except Exception:
        return []

def _default_cmd_desc(cmd):
    for c, d in _command_defaults():
        if c == cmd:
            return d
    return ""

async def _apply_bot_commands(context):
    try:
        from user_panel import build_command_list
        await context.bot.set_my_commands(build_command_list())
    except Exception:
        pass

async def _show_botcmds(q):
    body = ["🤖 <b>Bot Commands</b>\n━━━━━━━━━━━━━━━━━━━━━━\n",
            "Edit the text &amp; emoji shown in Telegram's command menu, or hide a command. "
            "The /command trigger itself stays the same.\n"]
    kb = []
    for cmd, default_desc in _command_defaults():
        desc = db.get_setting("cmd_desc_" + cmd) or default_desc
        hidden = str(db.get_setting("cmd_hidden_" + cmd) or "") == "1"
        body.append("%s/<b>%s</b> — %s" % ("🙈 " if hidden else "", cmd, html.escape(str(desc))))
        kb.append([
            InlineKeyboardButton("✏️ /" + cmd, callback_data="admin_botcmd_edit_" + cmd),
            InlineKeyboardButton("👁 Show" if hidden else "🙈 Hide", callback_data="admin_botcmd_toggle_" + cmd),
        ])
    kb.append([InlineKeyboardButton("♻️ Reset All", callback_data="admin_botcmds_reset")])
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text("\n".join(body), parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))


# ── /admin ──
async def admin_panel(update, context):
    uid = update.effective_user.id
    if not is_staff(uid): await update.message.reply_text("⛔"); return
    _cs(context)
    await _del(update.message)
    if is_admin(uid):
        await update.message.reply_text(_at(), reply_markup=_ak())
    else:
        await update.message.reply_text("🛡 MODERATOR PANEL", reply_markup=_mod_kb())

# ══════════════════════════════════════════════════════════
# MAIN CALLBACK ROUTER
# ══════════════════════════════════════════════════════════
async def admin_callback(update, context):
    q = update.callback_query; uid = q.from_user.id
    if not is_staff(uid): await q.answer("⛔",show_alert=True); return
    d = q.data; await q.answer()

    # ── Back ──
    if d == "admin_back":
        _cs(context)
        txt = _at() if is_admin(uid) else "🛡 MODERATOR PANEL"
        kb  = _ak() if is_admin(uid) else _mod_kb()
        await q.edit_message_text(txt, reply_markup=kb)

    elif d.startswith("admin_menu_"):
        await _show_admin_menu(q, d.replace("admin_menu_", "", 1))

    # ── Custom Payment Link ──
    elif d == "admin_paylink":
        context.user_data["awaiting_paylink"] = True
        await q.edit_message_text(
            "💳 <b>Generate Payment Link</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Send the <b>amount</b> (₹) + an optional note, e.g.\n"
            "<code>1500 Netflix 1yr - WhatsApp</code>\n\n"
            "I'll make a unique-amount UPI link to share. When it's paid, you're auto-notified here.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Cancel", callback_data="admin_back")]]))

    # ── Brand Logos (custom-emoji icons) ──
    elif d == "admin_brandlogos":        await _show_brand_logos(q)
    elif d == "admin_brandlogos_add":    await _prompt_brand_logos(q, context)
    elif d == "admin_brandlogos_clear":
        await q.edit_message_text(
            "🗑 Clear ALL brand logos? Shop buttons fall back to emoji icons.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Yes, clear all", callback_data="admin_brandlogos_clearyes")],
                [InlineKeyboardButton("◀ Cancel", callback_data="admin_brandlogos")]]))
    elif d == "admin_brandlogos_clearyes":
        n = db.clear_brand_logos()
        await q.edit_message_text(
            "🗑 Cleared %d brand icon(s)." % n,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀ Brand Icons", callback_data="admin_brandlogos")],
                [InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))

    # ── Bot Commands (edit /command menu) ──
    elif d == "admin_botcmds":           await _show_botcmds(q)
    elif d == "admin_botcmds_reset":
        for cmd, _ in _command_defaults():
            db.delete_setting("cmd_desc_" + cmd)
            db.delete_setting("cmd_hidden_" + cmd)
        await _apply_bot_commands(context)
        await _show_botcmds(q)
    elif d.startswith("admin_botcmd_edit_"):
        cmd = d[len("admin_botcmd_edit_"):]
        context.user_data["editing_cmd"] = cmd
        cur = db.get_setting("cmd_desc_" + cmd) or _default_cmd_desc(cmd)
        await q.edit_message_text(
            "✏️ Send the new menu text for /%s\n\nCurrent: %s\n\n"
            "Include an emoji if you want (e.g. <code>🛍 Store — Browse</code>). "
            "Send <code>reset</code> to restore the default." % (cmd, html.escape(str(cur))),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Cancel", callback_data="admin_botcmds")]]))
    elif d.startswith("admin_botcmd_toggle_"):
        cmd = d[len("admin_botcmd_toggle_"):]
        hidden = str(db.get_setting("cmd_hidden_" + cmd) or "") == "1"
        db.set_setting("cmd_hidden_" + cmd, "0" if hidden else "1")
        await _apply_bot_commands(context)
        await _show_botcmds(q)

    # ── Orders ──
    elif d == "admin_pending_orders":    await _pending_orders(q)
    elif d == "admin_orders":            await _all_orders(q)
    elif d.startswith("vieworder_"):     await _view_order(q, context, int(d[10:]))
    elif d.startswith("orderprocess_"):  await _process_order(q, context, int(d[13:]))
    elif d.startswith("ordertime_"):
        p = d.split("_"); await _set_time(q, context, int(p[1]), "_".join(p[2:]))
    elif d.startswith("orderdeliver_"):
        context.user_data["deliver_oid"] = int(d[13:])
        await q.edit_message_text(
            "📤 DELIVER ORDER\n\nPaste delivery details (keys, credentials, etc.):\n\n/cancel to abort",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"vieworder_{d[13:]}")]]))
    elif d.startswith("ordercancel_"):   await _cancel_order(q, context, int(d[12:]))

    # ── Payment Requests (admin approve/reject) ──
    elif d == "admin_payments":          await pay_mod.show_admin_payments(q)
    elif d == "admin_payments_all":      await pay_mod.show_all_payments_admin(q)
    elif d.startswith("viewpayment_"):   await pay_mod.show_payment_detail_admin(q, context, int(d[12:]))
    elif d.startswith("payapprove_"):    await pay_mod.approve_payment(q, context, int(d[11:]))
    elif d.startswith("payreject_"):
        parts = d.split("_")
        if len(parts) == 2:
            # First click → show reason options
            await pay_mod.prompt_reject_reason(q, context, int(parts[1]))
        elif len(parts) >= 4:
            rid    = int(parts[2])
            reason_key = parts[3]
            reasons = {
                "txn":        "Transaction ID not found or invalid.",
                "amount":     "Payment amount doesn't match the requested amount.",
                "screenshot": "Screenshot is unclear or invalid.",
            }
            if reason_key == "custom":
                context.user_data["rejecting_payment_rid"] = rid
                context.user_data["reject_custom_reason"]  = True
                await pay_mod.edit_admin_alert(q,
                    f"✏️ Enter custom rejection reason for Payment #{rid}:")
            else:
                reason = reasons.get(reason_key, "Payment rejected.")
                await pay_mod.reject_payment(q, context, rid, reason)
    elif d.startswith("viewscreenshot_"):
        rid = int(d[15:]); pr = db.get_payment_request(rid)
        if pr and pr.get("screenshot_file_id"):
            try:
                await context.bot.send_photo(uid, pr["screenshot_file_id"],
                    caption=f"📸 Screenshot for Payment #{rid}")
            except: pass

    # ── Payment Methods Management ──
    elif d == "admin_paymethods":        await pay_mod.show_payment_methods_admin(q)
    elif d.startswith("pm_view_"):       await pay_mod.show_method_detail_admin(q, int(d[8:]))
    elif d.startswith("pm_toggle_"):
        mid = int(d[10:]); m = db.get_payment_method(mid)
        db.toggle_payment_method(mid, 0 if m["active"] else 1)
        await pay_mod.show_method_detail_admin(q, mid)
    elif d.startswith("pm_delete_"):
        mid = int(d[10:]); db.delete_payment_method(mid)
        await pay_mod.show_payment_methods_admin(q)
    elif d.startswith("pm_setqr_"):
        context.user_data["pm_editing_mid"]   = int(d[9:])
        context.user_data["pm_editing_field"] = "qr"
        await q.edit_message_text(
            "🖼 Send the QR code image for this payment method:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"pm_view_{d[9:]}")]]))
    elif d.startswith("pm_editval_"):
        context.user_data["pm_editing_mid"]   = int(d[11:])
        context.user_data["pm_editing_field"] = "value"
        m = db.get_payment_method(int(d[11:]))
        await q.edit_message_text(
            f"✏️ Edit value for {m['display_name']}\n\nCurrent: `{m['value']}`\n\nSend new value:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"pm_view_{d[11:]}")]]))
    elif d.startswith("pm_editnote_"):
        context.user_data["pm_editing_mid"]   = int(d[12:])
        context.user_data["pm_editing_field"] = "note"
        await q.edit_message_text(
            "✏️ Enter extra note (shown to users when paying):\n\nSend 'none' to clear:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"pm_view_{d[12:]}")]]))
    elif d.startswith("pm_editlink_"):
        context.user_data["pm_editing_mid"]   = int(d[12:])
        context.user_data["pm_editing_field"] = "paylink"
        m = db.get_payment_method(int(d[12:]))
        await q.edit_message_text(
            f"🔗 Payment link for {m['display_name']}\n\n"
            f"Current: {m.get('pay_link') or '—'}\n\n"
            f"Send the link — e.g. your Binance uni-qr link\n"
            f"(https://app.binance.com/uni-qr/XXXX).\n"
            f"Customers see an 'Open App' button + a scan-to-pay QR.\n\n"
            f"Send 'none' to remove it:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"pm_view_{d[12:]}")]]))
    elif d.startswith("pm_upilink_"):
        mid = int(d[11:]); m = db.get_payment_method(mid)
        db.update_payment_method(mid, upi_link_on=0 if (m and m.get("upi_link_on")) else 1)
        await pay_mod.show_method_detail_admin(q, mid)
    elif d == "pm_add_start":
        await _pm_add_step1(q, context)
    elif d.startswith("pm_add_type_"):
        context.user_data["pm_adding_type"] = d[12:]
        await _pm_add_step2(q, context)

    # ── Users ──
    elif d == "admin_users":             await _users(q)
    elif d == "admin_api":               await _api_management(q)
    elif d == "admin_api_users":         await _api_users(q)
    elif d == "admin_api_low":           await _api_low_balance(q)
    elif d.startswith("admin_api_user_"): await _api_user_detail(q, int(d[15:]))
    elif d.startswith("admin_api_disable_"):
        uid2 = int(d[18:])
        reseller_api.disable_token(uid2)
        await _api_user_detail(q, uid2, notice="API token disabled.")
    elif d == "admin_api_remind_low":
        sent = await _send_low_balance_reminders(context)
        await _api_low_balance(q, notice=f"Topup reminders sent to {sent} API user(s).")
    elif d.startswith("admin_api_remind_"):
        uid2 = int(d[17:])
        ok = await _send_api_topup_reminder(context, uid2)
        await _api_user_detail(q, uid2, notice="Topup reminder sent." if ok else "Could not send reminder.")
    elif d.startswith("ban_"):
        db.ban_user(int(d[4:]))
        await q.edit_message_text("🚫 Banned.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀", callback_data="admin_back")]]))
    elif d.startswith("unban_"):
        db.unban_user(int(d[6:]))
        await q.edit_message_text("✅ Unbanned.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀", callback_data="admin_back")]]))

    # ── Credits ──
    elif d == "admin_topup":             await _ucl(q, "add")
    elif d == "admin_deduct":            await _ucl(q, "deduct")
    elif d.startswith("credit_add_"):    await _prompt_cr(q, context, int(d[11:]), "add")
    elif d.startswith("credit_deduct_"): await _prompt_cr(q, context, int(d[14:]), "deduct")
    elif d.startswith("addcr_"):
        p = d.split("_"); await _exec_cr(q, context, int(p[1]), int(p[2]), "add")
    elif d.startswith("deductcr_"):
        p = d.split("_"); await _exec_cr(q, context, int(p[1]), int(p[2]), "deduct")
    elif d.startswith("customcr_add_"):
        context.user_data["cr_uid"] = int(d[13:]); context.user_data["cr_mode"] = "add"
        await q.edit_message_text("✏️ Amount to ADD (credits):\n\n/cancel to abort.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))
    elif d.startswith("customcr_deduct_"):
        context.user_data["cr_uid"] = int(d[16:]); context.user_data["cr_mode"] = "deduct"
        await q.edit_message_text("✏️ Amount to DEDUCT (credits):\n\n/cancel to abort.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))

    # ── Products ──
    elif d == "admin_products":
        context.user_data.pop("pkq_pr", None); await _product_picker(q, context, "pr")
    elif d.startswith("admin_products_p_"):
        try: await _product_picker(q, context, "pr", "a", int(d.rsplit("_", 1)[1]))
        except Exception: await _product_picker(q, context, "pr")
    elif d.startswith("viewprod_"):      await _product_detail_admin(q, context, int(d[9:]))
    elif d.startswith("aipromo_"):
        p = db.get_product(int(d[8:]))
        if not p: await q.edit_message_text("Product not found."); return
        await q.edit_message_text("🤖 Writing promos…")
        wa = await ai_client.promo_text(p, "WhatsApp")
        tg = await ai_client.promo_text(p, "Telegram")
        await q.edit_message_text(
            "🤖 AI PROMO — %s %s\n━━━━━━━━━━━━━━━━━━━━━━\n\n📱 WhatsApp:\n%s\n\n✈️ Telegram:\n%s\n\n(copy & paste anywhere)" % (
                str(p.get("emoji","")), p["name"], (wa or "—"), (tg or "—")),
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Product", callback_data="viewprod_" + str(p["id"]))]]))
    elif d == "admin_buylinks":          await _buylinks(q)
    elif d.startswith("buylinks_p_"):
        try: await _buylinks(q, int(d.rsplit("_", 1)[1]))
        except Exception: await _buylinks(q)
    elif d.startswith("getlink_"):       await _buylink_show(q, context, int(d[8:]))
    elif d == "buylinks_search":
        context.user_data["awaiting_buylinks_search"] = True
        await q.edit_message_text(
            "🔍 SEARCH BUY LINKS\n━━━━━━━━━━━━━━━━━━━━━━\n\nType a product name (or part of it) below to get its share link.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Back to list", callback_data="admin_buylinks")]]))
    elif d.startswith("editresprice_"):
        pid=int(d[14:]); p=db.get_product(pid)
        context.user_data["edit_res_price_pid"]=pid
        rp=db.get_reseller_price(pid)
        await q.edit_message_text(
            f"🤝 Edit RESELLER price for {p['emoji']} {p['name']}\n"
            f"User price: {fmt_price(p['price'])}\n"
            f"Current reseller price: {fmt_price(rp) if rp else 'uses discount %'}\n\n"
            f"Enter new reseller price in INR (e.g. 199):\n"
            f"Or type 'reset' to remove override and use discount %.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel",callback_data=f"viewprod_{pid}")]]))
    elif d.startswith("editdesc_"):
        pid=int(d[9:]); p=db.get_product(pid)
        context.user_data["edit_desc_pid"]=pid
        await q.edit_message_text(
            f"📝 Edit description for {p['emoji']} {p['name']}\n"
            f"Current: {p.get('description') or '—'}\n\nSend new description:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel",callback_data=f"viewprod_{pid}")]]))
    elif d.startswith("editcat_"):
        pid  = int(d[8:])
        cats = db.get_all_categories()
        kb   = [[InlineKeyboardButton(f"{v['emoji']} {v['name']}", callback_data=f"setcat_{pid}_{k}")]
                for k, v in cats.items()]
        kb.append([InlineKeyboardButton("❌ Cancel", callback_data=f"viewprod_{pid}")])
        await q.edit_message_text("Select new category:", reply_markup=InlineKeyboardMarkup(kb))
    elif d.startswith("setcat_"):
        parts=d.split("_",2); pid=int(parts[1]); cat=parts[2]
        db.update_product_category(pid,cat)
        await _product_detail_admin(q,context,pid)
    elif d == "admin_add_product":
        context.user_data["adding_product"] = True
        await q.edit_message_text(
            "➕ ADD PRODUCT\n\nSend Name + Price (everything else optional, any order).\n\n✅ One line:\nNetflix 1M | 299 | auto\n\n✅ Or one per line:\nNetflix 1M\n299\nauto\nstreaming\n1 month plan\n\nOptional: emoji · type (auto/manual) · category (ai/design/streaming/music/cloud/business/dev/learning/other) · description\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_products")]]))
    elif d.startswith("edittype_"):
        pid = int(d[9:]); p = db.get_product(pid)
        curr = p["delivery_type"]
        other = "manual" if curr == "auto" else "auto"
        await q.edit_message_text(
            f"🔄 Change Delivery Type\n\n"
            f"{p['emoji']} {p['name']}\n"
            f"Current: {curr.upper()}\n\n"
            f"Select new type:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"✅ Keep {curr.upper()}", callback_data=f"viewprod_{pid}"),
                 InlineKeyboardButton(f"🔄 Switch to {other.upper()}", callback_data=f"settype_{pid}_{other}")],
            ]))

    elif d.startswith("settype_"):
        parts = d.split("_"); pid = int(parts[1]); new_type = parts[2]
        conn_st = db.get_db(); conn_st.execute("UPDATE products SET delivery_type=? WHERE id=?", (new_type, pid)); conn_st.commit()
        if new_type == "manual":
            db.get_db().execute("UPDATE products SET stock_file=NULL WHERE id=?", (pid,)); db.get_db().commit()
        await q.answer(f"✅ Changed to {new_type.upper()}")
        await _product_detail_admin(q, context, pid)

    elif d.startswith("editprice_"):
        pid = int(d[10:]); p = db.get_product(pid)
        context.user_data["edit_price_pid"] = pid
        await q.edit_message_text(f"✏️ New price for {p['emoji']} {p['name']} (current: {p['price']} credits):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_products")]]))
    elif d.startswith("toggleprod_"):
        pid = int(d[11:]); p = db.get_product(pid)
        db.toggle_product(pid, 0 if p["active"] else 1)
        await _product_detail_admin(q, context, pid)
    elif d.startswith("setimage_"):
        context.user_data["set_image_pid"] = int(d[9:])
        await q.edit_message_text("📸 Send product image:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_products")]]))
    elif d == "admin_addstock":
        context.user_data.pop("pkq_st", None); await _product_picker(q, context, "st")
    elif d == "admin_stock_check":       await _stock_check_only(q)
    elif d == "admin_view_stock":
        context.user_data.pop("pkq_vs", None); await _product_picker(q, context, "vs")
    # ── Product picker controls (pagination / Microsoft filter / search) ──
    elif d.startswith("pks_"):
        k = d[4:]; context.user_data["pk_search_k"] = k
        await q.edit_message_text(
            "🔍 Type part of a product name to search (e.g. office, win, netflix):\n\n/cancel to stop.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Back", callback_data="pk_%s_a_0" % k)]]))
    elif d.startswith("pkc_"):
        k = d[4:]; context.user_data.pop("pkq_%s" % k, None)
        await _product_picker(q, context, k, "a", 0)
    elif d.startswith("pk_"):
        try:
            _, k, flt, pg = d.split("_", 3); await _product_picker(q, context, k, flt, int(pg))
        except Exception:
            await _product_picker(q, context, "pr")

    elif d.startswith("vstk_prod_"):
        # vstk_prod_<pid>_<page>
        parts = d.split("_"); pid = int(parts[2]); page = int(parts[3]) if len(parts) > 3 else 0
        await _view_stock_product(q, pid, page)

    elif d.startswith("vstk_del_"):
        # vstk_del_<pid>_<idx>_<page>
        parts  = d.split("_"); pid = int(parts[2]); idx = int(parts[3]); page = int(parts[4]) if len(parts) > 4 else 0
        p      = db.get_product(pid)
        sf     = p.get("stock_file") if p else None
        removed = sm.delete_stock_by_index(sf, idx) if sf else None
        if removed:
            short = removed[:30] + "..." if len(removed) > 30 else removed
            await q.answer("Deleted: " + short, show_alert=False)
        else:
            await q.answer("Item not found.", show_alert=True)
        await _view_stock_product(q, pid, page)

    elif d.startswith("vstk_clear_"):
        # vstk_clear_<pid>  — ask confirmation
        pid = int(d[11:])
        p   = db.get_product(pid)
        if p:
            await q.edit_message_text(
                "CLEAR ALL STOCK?\n\n" + p["emoji"] + " " + p["name"] + "\n\nThis deletes ALL keys! Cannot be undone.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("YES, CLEAR ALL", callback_data="vstk_confirmclear_" + str(pid)),
                     InlineKeyboardButton("Cancel",         callback_data="vstk_prod_" + str(pid) + "_0")]]))

    elif d.startswith("vstk_confirmclear_"):
        pid   = int(d[18:])
        p     = db.get_product(pid)
        sf    = p.get("stock_file") if p else None
        count = sm.clear_all_stock(sf) if sf else 0
        await q.edit_message_text(
            "Cleared " + str(count) + " items from " + (p["emoji"] + " " + p["name"] if p else "product"),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Back to Stock Menu", callback_data="admin_view_stock")],
                [InlineKeyboardButton("Admin", callback_data="admin_back")]]))
    elif d.startswith("stockadd_"):
        pid = int(d[9:]); context.user_data["stock_pid"] = pid
        p   = db.get_product(pid)
        cnt = sm.get_stock_count(p.get("stock_file")) if p.get("stock_file") else 0
        is_manual = p["delivery_type"] == "manual"
        note = "\n\n⚠️ This is a MANUAL product. Adding stock will convert it to AUTO-DELIVERY." if is_manual else ""
        await q.edit_message_text(
            f"📥 {p['emoji']} {p['name']}\n📊 Current stock: {cnt} items{note}\n\nPaste your keys/codes (one per line):\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_addstock")]]))

    # ── Vouchers ──
    elif d == "admin_voucher":           await _voucher_amounts(q)
    elif d == "admin_vouchers_list":     await _vouchers_list(q)
    elif d.startswith("genvoucher_"):    await _gen_voucher(q, int(d[11:]))
    elif d == "admin_custom_voucher_usd":
        context.user_data["custom_voucher"] = "usd"
        await q.edit_message_text("✏️ Enter USD amount:\n\n/cancel to abort.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_voucher")]]))
    elif d == "admin_custom_voucher_inr":
        context.user_data["custom_voucher"] = "inr"
        await q.edit_message_text(f"✏️ Enter INR amount (1 USD = ₹{current_usd_to_inr()}):\n\n/cancel to abort.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_voucher")]]))

    # ── Broadcast ──
    elif d == "admin_usdt_rate":      await _usdt_rate_settings(q, context)
    elif d == "admin_set_usdt_rate":
        context.user_data["set_usdt_rate"] = True
        await q.edit_message_text(
            "✏️ Enter a new USDT → INR rate.\n"
            "Example: 92.5\n"
            "Send reset to restore the default rate.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))
    elif d == "admin_ref_settings":  await _ref_settings(q, context)
    elif d == "admin_ref_list":       await _ref_list(q)
    elif d == "admin_ref_withdrawals": await _ref_withdrawals_admin(q)
    elif d.startswith("admin_ref_wd_approve_"):
        _wid = int(d.rsplit("_", 1)[-1])
        _wd = next((w for w in db.get_pending_ref_withdrawals() if w["id"] == _wid), None)
        db.approve_ref_withdrawal(_wid, q.from_user.id)
        if _wd:
            try: await context.bot.send_message(_wd["user_id"], f"✅ Referral withdrawal of ₹{_wd['amount']:,.0f} approved & paid!")
            except Exception: pass
        await q.answer("✅ Approved")
        await _ref_withdrawals_admin(q)
    elif d.startswith("admin_ref_wd_reject_"):
        _wid = int(d.rsplit("_", 1)[-1])
        _wd = next((w for w in db.get_pending_ref_withdrawals() if w["id"] == _wid), None)
        db.reject_ref_withdrawal(_wid)
        if _wd:
            try: await context.bot.send_message(_wd["user_id"], f"❌ Referral withdrawal of ₹{_wd['amount']:,.0f} was rejected. Contact @{ADMIN_CONTACT}")
            except Exception: pass
        await q.answer("❌ Rejected")
        await _ref_withdrawals_admin(q)
    elif d.startswith("admin_ref_toggle"):  
        curr = db.get_ref_setting("enabled")
        db.set_ref_setting("enabled", "0" if curr=="1" else "1")
        await _ref_settings(q, context)
    elif d.startswith("admin_ref_set_"):
        field = d[14:]
        context.user_data["admin_ref_edit_field"] = field
        labels = {"referrer_bonus":"Referrer Bonus (₹)","referred_bonus":"Referred Bonus (₹)","min_recharge":"Min Recharge (₹)"}
        await q.edit_message_text(
            f"✏️ *Set {labels.get(field, field)}*\n\nEnter new value in ₹:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_ref_settings")]]))
    # ── BULK STOCK ADD ──
    elif d == "admin_bulk_stock":
        context.user_data.pop("pkq_bs", None); await _product_picker(q, context, "bs")

    elif d.startswith("admin_bstock_"):
        pid = int(d[13:])
        p   = db.get_product(pid)
        sf  = db.set_product_auto(pid)
        cnt = sm.get_stock_count(sf) if sf else 0
        context.user_data["bulk_stock_pid"] = pid
        msg = (p["emoji"] + " " + p["name"] + "\n"
               "Current stock: " + str(cnt) + "\n\n"
               "Add stock by:\n"
               "1. Paste keys (one per line)\n"
               "2. Send a .txt file\n\n"
               "Duplicates are removed automatically!")
        await q.edit_message_text(
            msg,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("View Current Stock", callback_data="vstk_prod_" + str(pid) + "_0")],
                [InlineKeyboardButton("Cancel",             callback_data="admin_bulk_stock")]]))

    # ── DELETE PRODUCT ──
    elif d.startswith("admin_del_"):
        pid = int(d[10:])
        p   = db.get_product(pid)
        if p:
            dmsg = "DELETE PERMANENTLY?\n\n" + p["emoji"] + " " + p["name"] + "\n\nThis CANNOT be undone!"
            await q.edit_message_text(
                dmsg,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("YES DELETE", callback_data="admin_delconfirm_" + str(pid)),
                     InlineKeyboardButton("Cancel",     callback_data="viewprod_" + str(pid))]]))

    elif d.startswith("admin_delconfirm_"):
        pid  = int(d[17:])
        p    = db.get_product(pid)
        name = p["name"] if p else str(pid)
        db.delete_product(pid)
        await q.edit_message_text(
            "Deleted: " + name,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Products", callback_data="admin_products")]]))

    # ── SALES REPORT ──
    elif d == "admin_sales_report":
        await _show_sales_report(q, 30)

    elif d.startswith("admin_sales_"):
        days = int(d[12:])
        await _show_sales_report(q, days)

    # ── NEW CATEGORY ──
    elif d == "admin_new_category":
        context.user_data["admin_cat_step"] = "key"
        await q.edit_message_text(
            "New Category\n\nSend a short key (letters/numbers only, e.g. vpn or gaming):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="admin_back")]]))

    elif d == "admin_rename_cat_menu":
        cats = db.get_all_categories()
        kb   = [[InlineKeyboardButton(v["emoji"] + " " + v["name"], callback_data="admin_renamecat_" + k)]
                for k, v in cats.items()]
        kb.append([InlineKeyboardButton("Back", callback_data="admin_back")])
        await q.edit_message_text("Select category to rename:", reply_markup=InlineKeyboardMarkup(kb))

    elif d.startswith("admin_renamecat_"):
        cat_key = d[16:]
        context.user_data["rename_cat_key"] = cat_key
        context.user_data["admin_cat_step"]  = "rename"
        cats = db.get_all_categories()
        info = cats.get(cat_key, {"name": cat_key, "emoji": "?"})
        await q.edit_message_text(
            "Rename: " + info["emoji"] + " " + info["name"] + "\n\nSend new name with emoji:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="admin_rename_cat_menu")]]))

    # ── BULK DELIVERY TYPE ──
    elif d == "admin_bulk_delivery":
        await _bulk_delivery_menu(q)

    elif d == "admin_bulk_delivery_auto":
        await _bulk_delivery_list(q, "auto")

    elif d == "admin_bulk_delivery_manual":
        await _bulk_delivery_list(q, "manual")

    elif d.startswith("admin_bdel_sel_"):
        # Toggle selection: admin_bdel_sel_<pid>_<target_type>
        parts = d.split("_"); pid2 = int(parts[3]); ttype = parts[4]
        sel_key = "bdel_selected_" + ttype
        sel = context.user_data.get(sel_key, set())
        if pid2 in sel: sel.discard(pid2)
        else:           sel.add(pid2)
        context.user_data[sel_key] = sel
        await _bulk_delivery_list(q, ttype, context)

    elif d.startswith("admin_bdel_all_"):
        # Select all: admin_bdel_all_<target_type>
        ttype   = d[15:]
        sel_key = "bdel_selected_" + ttype
        all_prods = db.get_all_products()
        # Select all products that are currently the OPPOSITE type
        opposite = "manual" if ttype == "auto" else "auto"
        sel = {p["id"] for p in all_prods if p["delivery_type"] == opposite}
        context.user_data[sel_key] = sel
        await _bulk_delivery_list(q, ttype, context)

    elif d.startswith("admin_bdel_none_"):
        ttype = d[16:]
        context.user_data["bdel_selected_" + ttype] = set()
        await _bulk_delivery_list(q, ttype, context)

    elif d.startswith("admin_bdel_confirm_"):
        ttype   = d[19:]
        sel_key = "bdel_selected_" + ttype
        sel     = context.user_data.pop(sel_key, set())
        if not sel:
            await q.answer("No products selected!", show_alert=True); return
        changed = 0
        for pid2 in sel:
            p2 = db.get_product(pid2)
            if not p2: continue
            if ttype == "auto":
                sf = db.set_product_auto(pid2)
            else:
                conn2 = db.get_db()
                conn2.execute("UPDATE products SET delivery_type='manual' WHERE id=?", (pid2,))
                conn2.commit()
            # Clear product cache so next call gets fresh data
            db._product_cache.delete(f"p_{pid2}")
            changed += 1
        # Clear full product list cache
        db._product_cache.delete("all")
        await q.edit_message_text(
            "BULK DELIVERY CHANGE DONE\n\n"
            "Changed " + str(changed) + " products to " + ttype.upper() + " delivery.\n\n"
            + ("Note: Auto-delivery products need stock added before they can deliver." if ttype == "auto" else ""),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Bulk Stock Add",     callback_data="admin_bulk_stock")],
                [InlineKeyboardButton("Bulk Delivery",      callback_data="admin_bulk_delivery")],
                [InlineKeyboardButton("Admin",              callback_data="admin_back")]]))

    elif d == "admin_broadcast":
        context.user_data["waiting_broadcast"] = True
        await q.edit_message_text("📢 Type broadcast message:\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))
    elif d == "admin_promo":
        context.user_data["waiting_promo"] = True
        await q.edit_message_text("📸 Send image+caption:\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))

    # ── Blogs ──
    elif d == "admin_blogs":             await _blogs(q)
    elif d == "admin_add_blog":
        context.user_data["adding_blog"] = True
        await q.edit_message_text(
            "📚 ADD BLOG\n\nSend:\nTitle: ...\nLink: https://...\n\nOr:\nTitle: ...\nContent: ...\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_blogs")]]))

    # ── Requests ──
    elif d == "admin_requests":          await _requests(q)
    elif d.startswith("replyreq_avail_"):
        rid = int(d[15:]); r = db.get_request(rid)
        db.reply_product_request(rid,"We'll notify you when available.")
        await q.edit_message_text("✅ Replied.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Requests", callback_data="admin_requests")]]))
        if r:
            try: await context.bot.send_message(r["user_id"],"📝 Your product request: We'll notify you when it's available!")
            except: pass
    elif d.startswith("replyreq_"):
        rid = int(d[9:]); context.user_data["replying_request"] = rid
        await q.edit_message_text("✏️ Type reply to user:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_requests")]]))

    # ── Moderators ──
    elif d == "admin_moderators":        await _moderators(q, context)
    elif d == "admin_add_mod":
        context.user_data["adding_mod"] = True
        await q.edit_message_text("👮 Send user's Telegram ID:\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_moderators")]]))
    elif d.startswith("removemod_"):
        db.remove_moderator(int(d[10:]))
        await _moderators(q, context)

    # ── Resellers ──
    elif d == "admin_resellers":         await _resellers(q)
    elif d == "admin_resellers_all":     await _resellers_all(q)
    elif d.startswith("res_approve_"):
        uid2=int(d[12:]); await _reseller_approve_prompt(q,context,uid2)
    elif d.startswith("res_do_approve_"):
        parts=d.split("_"); uid2=int(parts[3]); disc=int(parts[4])
        db.approve_reseller(uid2,q.from_user.id,disc)
        u=db.get_user(uid2); fn=u["first_name"] if u else uid2
        await q.edit_message_text(f"✅ {fn} approved as reseller ({disc}% discount)!",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Resellers",callback_data="admin_resellers")]]))
        try: await context.bot.send_message(uid2,
            f"🎉 RESELLER APPROVED!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"You now have {disc}% discount on all products!\n\nUse /reseller to open your panel.")
        except: pass
    elif d.startswith("res_reject_"):
        uid2=int(d[11:]); db.reject_reseller(uid2)
        u=db.get_user(uid2); fn=u["first_name"] if u else uid2
        await q.edit_message_text(f"❌ {fn} rejected.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_resellers")]]))
        try: await context.bot.send_message(uid2,f"❌ Reseller application rejected.\nContact @{ADMIN_CONTACT}")
        except: pass
    elif d.startswith("res_remove_"):
        uid2=int(d[11:]); db.remove_reseller(uid2)
        await q.edit_message_text("✅ Reseller removed.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_resellers")]]))
        try: await context.bot.send_message(uid2,"\u2139\ufe0f Your reseller access has been removed.\nContact admin.")
        except: pass
    elif d.startswith("res_setdisc_"):
        uid2=int(d[12:]); context.user_data["set_res_disc_uid"]=uid2
        r=db.get_reseller(uid2); u=db.get_user(uid2); fn=u["first_name"] if u else uid2
        curr=r["discount_pct"] if r else 20
        await q.edit_message_text(f"✏️ New discount % for {fn}\nCurrent: {curr}%\n\nEnter new % (e.g. 25):\n\n/cancel to abort.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_back")]]))
    elif d == "admin_reseller_prices":   await _reseller_prices(q)
    elif d == "admin_res_bulk_discount":
        context.user_data["bulk_res_discount"]=True
        await q.edit_message_text(
            "\U0001f4b2 SET RESELLER DISCOUNT %\n\n"
            "Enter % discount to apply to ALL products for resellers.\n"
            "e.g. 20 = resellers pay 20% less than retail.\n\n"
            "Current reseller prices will be recalculated.\n\n/cancel",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("\u274c Cancel",callback_data="admin_reseller_prices")]]))

    # ── Bulk Add Products ──
    elif d == "admin_bulk_edit_prices":
        context.user_data.pop("pkq_be", None); await _product_picker(q, context, "be")
    elif d.startswith("bulkeditprice_"):
        pid=int(d[14:]); context.user_data["bulk_edit_pid"]=pid
        p=db.get_product(pid)
        await q.edit_message_text(
            f"✏️ Edit price: {p['emoji']} {p['name']}\n"
            f"Current: {fmt_price(p['price'])}\n\nEnter new price in INR:\n(e.g. 499)\n\n"
            f"Type 'skip' to skip this product.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("\u274c Cancel All",callback_data="admin_products")]]))
    elif d == "admin_bulk_add":
        context.user_data["bulk_adding_products"]=True
        await q.edit_message_text(
            "\U0001f4e6 BULK ADD PRODUCTS\n\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
            "Send multiple products \u2014 ONE per line:\n\n"
            "<code>Name | Emoji | Price(INR) | Type | Category | Description</code>\n\n"
            "Examples:\n"
            "<code>Netflix 1M | \U0001f3ac | 299 | auto | streaming | 1 month Netflix</code>\n"
            "<code>Spotify 3M | \U0001f3b5 | 199 | auto | music | 3 month Spotify</code>\n"
            "<code>Canva Pro | \U0001f3a8 | 499 | manual | design | 1 year Canva Pro</code>\n\n"
            "Type: auto or manual\n"
            "Category: streaming/music/cloud/ai/design/business/dev/learning/other\n\n/cancel",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("\u274c Cancel",callback_data="admin_products")],
                [InlineKeyboardButton("\u25c4 Back to Admin",callback_data="admin_back")]]))

    # ── Chat ──
    elif d == "admin_chat":              await _chat_list(q, context)
    elif d == "admin_chat_requests":     await _chat_requests(q, context)
    elif d.startswith("acceptchat_"):    await _accept_chat(q, context, int(d[11:]))
    elif d.startswith("chatuser_"):      await _start_chat(q, context, int(d[9:]))
    elif d.startswith("chatask_"):
        parts = d.split("_"); await _quick_ask(q, context, int(parts[1]), parts[2])
    elif d.startswith("chatcustom_"):
        uid2 = int(d[11:]); context.user_data["custom_chat_msg_uid"] = uid2
        await q.edit_message_text(f"✏️ Message to send to user {uid2}:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_chat")]]))
    elif d == "endchat":
        await _end_chat(q, context)


# ══════════════════════════════════════════════════════════
# PAYMENT METHODS – ADD FLOW
# ══════════════════════════════════════════════════════════
async def _pm_add_step1(q, context):
    """Step 1: choose type"""
    kb = []
    for tkey, tinfo in PAYMENT_METHOD_TYPES.items():
        kb.append([InlineKeyboardButton(f"{tinfo['emoji']} {tinfo['name']}", callback_data=f"pm_add_type_{tkey}")])
    kb.append([InlineKeyboardButton("◀ Cancel", callback_data="admin_paymethods")])
    await q.edit_message_text(
        "➕ ADD PAYMENT METHOD\n\nStep 1: Choose method type:",
        reply_markup=InlineKeyboardMarkup(kb))

async def _pm_add_step2(q, context):
    """Step 2: ask for display name"""
    mtype = context.user_data.get("pm_adding_type","custom")
    tinfo = PAYMENT_METHOD_TYPES.get(mtype, {"name":"Custom","emoji":"💰"})
    context.user_data["pm_adding_step"] = "name"
    await q.edit_message_text(
        f"➕ ADD: {tinfo['emoji']} {tinfo['name']}\n\n"
        f"Step 2: Enter a display name for this method\n"
        f"(e.g. 'My UPI', 'USDT BEP20', 'Bitcoin'):\n\n/cancel",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="admin_paymethods")]]))


# ══════════════════════════════════════════════════════════
# ORDERS
# ══════════════════════════════════════════════════════════
async def _pending_orders(q):
    orders = db.get_pending_orders()
    if not orders:
        await q.edit_message_text("✅ No pending orders!",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Admin", callback_data="admin_back")]])); return
    text = f"📦 PENDING ({len(orders)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for o in orders[:25]:
        u = db.get_user(o["user_id"]); nm = u["first_name"] if u else "?"
        st = "⏳" if o["status"]=="pending" else "🔄"
        qi = f" x{o.get('quantity',1)}" if o.get("quantity",1)>1 else ""
        kb.append([InlineKeyboardButton(f"{st} #{o['id']} {o['product_name']}{qi} — {nm}", callback_data=f"vieworder_{o['id']}")])
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _view_order(q, context, oid):
    o = db.get_order(oid)
    if not o:
        await q.edit_message_text("❌ Not found.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀", callback_data="admin_pending_orders")]])); return
    u = db.get_user(o["user_id"]); nm = f"{u['first_name']} (@{u.get('username','?')})" if u else "?"
    smap = {"pending":"⏳","processing":"🔄","delivered":"✅","cancelled":"❌"}
    qty = o.get("quantity",1); dlv = o.get("delivered_qty",0)
    text = (f"📦 ORDER #{o['id']}\n━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 {nm}\n📦 {o['product_name']}\n"
            f"📊 {qty}x | {dlv}/{qty} delivered\n"
            f"💰 {fmt_price(o['credits_used'])}\n"
            f"{smap.get(o['status'])} {o['created_at']}\n")
    if o.get("delivery_time"): text += f"⏱ {o['delivery_time']}\n"
    if o.get("payment_request_id"): text += f"💳 Via Payment #{o['payment_request_id']}\n"
    if o.get("delivery_data"): text += f"\n🔑:\n{o['delivery_data']}\n"
    kb = []
    if o["status"] in ("pending","processing"):
        kb += [[InlineKeyboardButton("🔄 Process", callback_data=f"orderprocess_{oid}")],
               [InlineKeyboardButton("📤 Deliver", callback_data=f"orderdeliver_{oid}")],
               [InlineKeyboardButton("💬 Chat User", callback_data=f"chatuser_{o['user_id']}")],
               [InlineKeyboardButton("❌ Cancel+Refund", callback_data=f"ordercancel_{oid}")]]
    kb += [[InlineKeyboardButton("◀ Orders", callback_data="admin_pending_orders")],
           [InlineKeyboardButton("◀ Admin",  callback_data="admin_back")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _process_order(q, context, oid):
    db.update_order_status(oid,"processing"); o = db.get_order(oid)
    kb = [[InlineKeyboardButton("⚡~10m", callback_data=f"ordertime_{oid}_10min"),
           InlineKeyboardButton("~30m",  callback_data=f"ordertime_{oid}_30min")],
          [InlineKeyboardButton("1-4h",  callback_data=f"ordertime_{oid}_1to4hr"),
           InlineKeyboardButton("6-24h", callback_data=f"ordertime_{oid}_6to24hr")],
          [InlineKeyboardButton("📤 Deliver", callback_data=f"orderdeliver_{oid}")],
          [InlineKeyboardButton("◀", callback_data=f"vieworder_{oid}")]]
    await q.edit_message_text(f"🔄 #{oid} Processing — set ETA:", reply_markup=InlineKeyboardMarkup(kb))
    try: await context.bot.send_message(o["user_id"],f"🔄 Order #{oid} is being processed!\n📦 {o['product_name']}")
    except: pass

async def _set_time(q, context, oid, tk):
    tmap = {"10min":"⚡~10min","30min":"~30min","1to4hr":"1-4hr","6to24hr":"6-24hr"}
    t = tmap.get(tk, tk); db.update_order_status(oid,"processing",delivery_time=t); o = db.get_order(oid)
    await q.edit_message_text(f"✅ ETA: {t}",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📤 Deliver", callback_data=f"orderdeliver_{oid}")],
            [InlineKeyboardButton("◀", callback_data=f"vieworder_{oid}")],
        ]))
    try: await context.bot.send_message(o["user_id"],f"⏱ Order #{oid}\n{o['product_name']}\nETA: {t}")
    except: pass

async def _cancel_order(q, context, oid):
    o = db.cancel_order(oid)
    if not o: return
    await q.edit_message_text(f"❌ #{oid} cancelled. Refunded {fmt_price(o['credits_used'])}.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀", callback_data="admin_pending_orders")]]))
    try: await context.bot.send_message(o["user_id"],f"❌ Order #{oid} cancelled.\n💰 {fmt_price(o['credits_used'])} refunded.\nContact: @{ADMIN_CONTACT}")
    except: pass

async def _all_orders(q):
    ords = db.get_all_orders(25); smap={"pending":"⏳","processing":"🔄","delivered":"✅","cancelled":"❌"}
    if not ords:
        await q.edit_message_text("None.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    text = "📋 ALL ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for o in ords: text += f"{smap.get(o['status'])} #{o['id']} {o['product_name']} {fmt_price(o['credits_used'])}\n"
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]]))

# ══════════════════════════════════════════════════════════
# USERS
# ══════════════════════════════════════════════════════════
async def _users(q):
    users = db.get_all_users()
    text = f"👥 ALL USERS ({len(users)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for u in users[:25]:
        st = "✅" if not u["banned"] else "🚫"
        fn=u["first_name"] or "?"; un=u["username"] or "?"
        text += f"{st} {fn} (@{un}) — {fmt_bal(u['credits'])}\n"
        row = []
        if not u["banned"]:
            row.append(InlineKeyboardButton(f"💰 {fn}",callback_data=f"credit_add_{u['user_id']}"))
            row.append(InlineKeyboardButton("🚫 Ban",callback_data=f"ban_{u['user_id']}"))
        else:
            row.append(InlineKeyboardButton(f"✅ Unban {fn}",callback_data=f"unban_{u['user_id']}"))
        if row: kb.append(row)
    kb.append([InlineKeyboardButton("◀ Admin",callback_data="admin_back")])
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup(kb))

# ══════════════════════════════════════════════════════════
# API MANAGEMENT
# ══════════════════════════════════════════════════════════
API_LOW_BALANCE_INR = 500

def _api_admin_rows():
    reseller_api.ensure_schema()
    rows = []
    conn = db.get_db()
    cur = conn.cursor()
    for r in db.get_all_resellers(approved_only=True):
        uid = int(r["user_id"])
        summary = reseller_api.reseller_summary(uid)
        cur.execute("SELECT MAX(last_seen_at) FROM reseller_bot_connections WHERE reseller_id=?", (uid,))
        last_seen = (cur.fetchone() or [None])[0]
        summary["last_seen_at"] = last_seen
        rows.append(summary)
    rows.sort(key=lambda x: (x.get("token_last_used_at") or x.get("last_seen_at") or ""), reverse=True)
    return rows

def _api_low_rows():
    return [r for r in _api_admin_rows() if int(r.get("balance") or 0) < API_LOW_BALANCE_INR]

def _api_connected_count(rows):
    return sum(1 for r in rows if r.get("token_last_used_at") or r.get("last_seen_at"))

async def _api_management(q):
    rows = _api_admin_rows()
    low = [r for r in rows if int(r.get("balance") or 0) < API_LOW_BALANCE_INR]
    active_tokens = sum(1 for r in rows if (r.get("token_status") or "") == "active")
    orders = sum(int(r.get("total_orders") or 0) for r in rows)
    spent = sum(int(r.get("total_spent") or 0) for r in rows)
    text = (
        "🔌 API MANAGEMENT\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 API Users: {len(rows)}\n"
        f"🟢 Active Tokens: {active_tokens}\n"
        f"🤖 Connected/Used API: {_api_connected_count(rows)}\n"
        f"⚠️ Low Balance: {len(low)} below {fmt_inr(API_LOW_BALANCE_INR)}\n"
        f"📦 API Orders: {orders}\n"
        f"💸 API Spend: {fmt_inr(spent)}\n\n"
        "Manage API users, balances, tokens, and topup reminders."
    )
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 API Users", callback_data="admin_api_users"),
         InlineKeyboardButton("⚠️ Low Balance", callback_data="admin_api_low")],
        [InlineKeyboardButton("🤝 Pending/Approve API", callback_data="admin_resellers")],
        [InlineKeyboardButton("💰 Add Credits", callback_data="admin_topup")],
        [InlineKeyboardButton("◀ Admin", callback_data="admin_back")],
    ]))

async def _api_users(q):
    rows = _api_admin_rows()
    if not rows:
        await q.edit_message_text(
            "🔌 API USERS\n\nNo approved API users yet.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Approve API Users", callback_data="admin_resellers")],
                [InlineKeyboardButton("◀ API Management", callback_data="admin_api")],
            ])); return
    text = "🔌 API USERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb = []
    for r in rows[:30]:
        status = "🟢" if (r.get("token_status") or "") == "active" else "🟡"
        connected = "🤖" if r.get("token_last_used_at") or r.get("last_seen_at") else "🔌"
        low = " ⚠️" if int(r.get("balance") or 0) < API_LOW_BALANCE_INR else ""
        name = str(r.get("name") or r.get("reseller_id"))
        text += (
            f"{status}{connected} {name} #{r.get('reseller_id')}{low}\n"
            f"   Balance: {fmt_bal(r.get('balance', 0))} | Orders: {r.get('total_orders', 0)} | Products: {r.get('active_products', 0)}/{r.get('total_products', 0)}\n"
        )
        kb.append([InlineKeyboardButton(f"{status} {name[:22]} {fmt_bal(r.get('balance', 0))}", callback_data=f"admin_api_user_{r.get('reseller_id')}")])
    kb.append([InlineKeyboardButton("⚠️ Low Balance", callback_data="admin_api_low")])
    kb.append([InlineKeyboardButton("◀ API Management", callback_data="admin_api")])
    await q.edit_message_text(text[:3900], reply_markup=InlineKeyboardMarkup(kb))

async def _api_low_balance(q, notice=None):
    rows = _api_low_rows()
    text = "⚠️ API LOW BALANCE\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    if notice:
        text += notice + "\n\n"
    text += f"Reminder threshold: {fmt_inr(API_LOW_BALANCE_INR)} / about $5\n\n"
    kb = []
    if not rows:
        text += "No API users are below the threshold."
    else:
        for r in rows[:30]:
            name = str(r.get("name") or r.get("reseller_id"))
            text += f"⚠️ {name} #{r.get('reseller_id')} - {fmt_bal(r.get('balance', 0))}\n"
            kb.append([InlineKeyboardButton(f"Send Reminder - {name[:24]}", callback_data=f"admin_api_remind_{r.get('reseller_id')}")])
        kb.insert(0, [InlineKeyboardButton("📣 Remind All Low Balance", callback_data="admin_api_remind_low")])
    kb.append([InlineKeyboardButton("👥 API Users", callback_data="admin_api_users"),
               InlineKeyboardButton("◀ API", callback_data="admin_api")])
    await q.edit_message_text(text[:3900], reply_markup=InlineKeyboardMarkup(kb))

async def _api_user_detail(q, uid2, notice=None):
    r = reseller_api.reseller_summary(uid2)
    user = db.get_user(uid2) or {}
    conn = db.get_db()
    cur = conn.cursor()
    cur.execute("SELECT MAX(last_seen_at) FROM reseller_bot_connections WHERE reseller_id=?", (uid2,))
    last_seen = (cur.fetchone() or [None])[0]
    token_status = r.get("token_status") or "missing"
    connected = "Yes" if r.get("token_last_used_at") or last_seen else "Not used yet"
    text = "🔌 API USER DETAIL\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    if notice:
        text += "✅ " + notice + "\n\n"
    text += (
        f"🆔 User ID: {uid2}\n"
        f"👤 Name: {user.get('first_name') or r.get('name')}\n"
        f"🔗 Username: @{user.get('username') or '-'}\n"
        f"💵 Balance: {fmt_bal(r.get('balance', 0))}\n"
        f"🏷 Discount: {r.get('discount_pct', 0)}%\n"
        f"🧾 Token: {token_status} ({r.get('token_prefix') or 'no token'})\n"
        f"🤖 Connected: {connected}\n"
        f"🕘 Last API Use: {r.get('token_last_used_at') or last_seen or '-'}\n"
        f"🛒 Products: {r.get('active_products', 0)}/{r.get('total_products', 0)} visible\n"
        f"📦 API Orders: {r.get('total_orders', 0)}\n"
        f"💸 API Spend: {fmt_inr(r.get('total_spent', 0))}"
    )
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 Topup Balance", callback_data=f"credit_add_{uid2}"),
         InlineKeyboardButton("📣 Topup Reminder", callback_data=f"admin_api_remind_{uid2}")],
        [InlineKeyboardButton("🚫 Disable API", callback_data=f"admin_api_disable_{uid2}")],
        [InlineKeyboardButton("👥 API Users", callback_data="admin_api_users"),
         InlineKeyboardButton("◀ API", callback_data="admin_api")],
    ]))

async def _send_api_topup_reminder(context, uid2):
    user = db.get_user(uid2) or {}
    balance = int(user.get("credits") or 0)
    try:
        await context.bot.send_message(
            uid2,
            "⚠️ API wallet low balance\n\n"
            f"Your API wallet balance is {fmt_bal(balance)}.\n"
            f"Please top up when it goes below {fmt_inr(API_LOW_BALANCE_INR)} to avoid failed API orders."
        )
        return True
    except Exception:
        return False

async def _send_low_balance_reminders(context):
    sent = 0
    for r in _api_low_rows():
        if await _send_api_topup_reminder(context, int(r.get("reseller_id"))):
            sent += 1
    return sent

# ══════════════════════════════════════════════════════════
# RESELLERS
# ══════════════════════════════════════════════════════════
async def _resellers(q):
    pending = db.get_pending_resellers()
    all_res = db.get_all_resellers(approved_only=True)
    text = "🔌 API ACCESS APPROVAL\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    text += f"⏳ Pending: {len(pending)}\n✅ Active: {len(all_res)}\n\n"
    kb = []
    if pending:
        text += "\u2500\u2500 PENDING APPLICATIONS \u2500\u2500\n"
        for r in pending[:10]:
            u = db.get_user(r["user_id"]); fn = u["first_name"] if u else "?"
            un = u.get("username","N/A") if u else "N/A"
            text += f"• {fn} (@{un}) — {r['applied_at'][:10]}\n"
            kb.append([
                InlineKeyboardButton(f"✅ Approve {fn}", callback_data=f"res_approve_{r['user_id']}"),
                InlineKeyboardButton("\u274c Reject",        callback_data=f"res_reject_{r['user_id']}"),
            ])
    if all_res:
        text += "\n── ACTIVE API USERS ──\n"
        for r in all_res[:10]:
            u = db.get_user(r["user_id"]); fn = u["first_name"] if u else "?"
            text += f"✅ {fn} — {r['discount_pct']}% disc\n"
            kb.append([
                InlineKeyboardButton(f"🏷 {fn} ({r['discount_pct']}%)", callback_data=f"res_setdisc_{r['user_id']}"),
                InlineKeyboardButton("\u274c Remove",                             callback_data=f"res_remove_{r['user_id']}"),
            ])
    if not pending and not all_res:
        text += "No API users yet.\n"
    kb.append([InlineKeyboardButton("\U0001f4b2 Set Reseller Prices", callback_data="admin_reseller_prices")])
    kb.append([InlineKeyboardButton("🔌 API Management", callback_data="admin_api")])
    kb.append([InlineKeyboardButton("\u25c4 Admin", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _resellers_all(q):
    res = db.get_all_resellers()
    text = f"🤝 ALL RESELLERS ({len(res)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for r in res:
        u = db.get_user(r["user_id"]); fn = u["first_name"] if u else "?"
        st = "\u2705" if r["approved"] else "\u23f3"
        text += f"{st} {fn} — {r['discount_pct']}%\n"
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("\u25c4 Resellers", callback_data="admin_resellers")]]))


async def _reseller_approve_prompt(q, context, uid2):
    u = db.get_user(uid2); fn = u["first_name"] if u else "?"
    kb = [
        [InlineKeyboardButton("10% off", callback_data=f"res_do_approve_{uid2}_10"),
         InlineKeyboardButton("15% off", callback_data=f"res_do_approve_{uid2}_15")],
        [InlineKeyboardButton("20% off", callback_data=f"res_do_approve_{uid2}_20"),
         InlineKeyboardButton("25% off", callback_data=f"res_do_approve_{uid2}_25")],
        [InlineKeyboardButton("30% off", callback_data=f"res_do_approve_{uid2}_30"),
         InlineKeyboardButton("40% off", callback_data=f"res_do_approve_{uid2}_40")],
        [InlineKeyboardButton("✏️ Custom %", callback_data=f"res_setdisc_{uid2}")],
        [InlineKeyboardButton("◀ Cancel",  callback_data="admin_resellers")],
    ]
    await q.edit_message_text(
        f"✅ APPROVE RESELLER: {fn}\n\nSelect their discount %:",
        reply_markup=InlineKeyboardMarkup(kb))
async def _reseller_prices(q):
    prods = db.get_all_products()
    res_prices = db.get_all_reseller_prices()
    text = "\U0001f4b2 RESELLER PRICES\n\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
    for p in prods[:20]:
        rp = res_prices.get(p["id"])
        if rp:
            saving = p["price"] - rp
            text += f"{p['emoji']} {p['name']}\n   Retail: {fmt_price(p['price'])} → Reseller: {fmt_price(rp)} (save {fmt_price(saving)})\n"
        else:
            text += f"{p['emoji']} {p['name']}\n   Retail: {fmt_price(p['price'])} → Reseller: uses discount %\n"
    kb = [
        [InlineKeyboardButton("\U0001f4b2 Bulk Set % Discount", callback_data="admin_res_bulk_discount")],
        [InlineKeyboardButton("\u25c4 Resellers", callback_data="admin_resellers")],
        [InlineKeyboardButton("\u25c4 Admin",     callback_data="admin_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


# ══════════════════════════════════════════════════════════
# CREDITS
# ══════════════════════════════════════════════════════════
async def _ucl(q, mode):
    users = [u for u in db.get_all_users() if u["approved"]]
    if not users:
        await q.edit_message_text("No users.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    pfx = "credit_add_" if mode=="add" else "credit_deduct_"
    kb = [[InlineKeyboardButton(f"{u['first_name']} — {fmt_bal(u['credits'])}",callback_data=f"{pfx}{u['user_id']}")] for u in users[:30]]
    kb.append([InlineKeyboardButton("◀",callback_data="admin_back")])
    await q.edit_message_text(f"{'💰 ADD' if mode=='add' else '➖ DEDUCT'}\nSelect user:",reply_markup=InlineKeyboardMarkup(kb))

async def _prompt_cr(q, context, uid, mode):
    u = db.get_user(uid); pfx="addcr" if mode=="add" else "deductcr"; cpfx=f"customcr_{mode}"
    kb = [[InlineKeyboardButton(str(x),callback_data=f"{pfx}_{uid}_{x}") for x in [5,10,25]],
          [InlineKeyboardButton(str(x),callback_data=f"{pfx}_{uid}_{x}") for x in [50,100,500]],
          [InlineKeyboardButton("✏️ Custom",callback_data=f"{cpfx}_{uid}")],
          [InlineKeyboardButton("◀",callback_data="admin_topup" if mode=="add" else "admin_deduct")]]
    await q.edit_message_text(f"{'💰' if mode=='add' else '➖'} {u['first_name']}\nBalance: {fmt_bal(u['credits'])}\nAmount:",reply_markup=InlineKeyboardMarkup(kb))

async def _exec_cr(q, context, uid, amt, mode):
    u = db.get_user(uid)
    if mode=="add":
        db.add_credits(uid,amt,q.from_user.id); up=db.get_user(uid)
        await q.edit_message_text(f"✅ +{fmt_price(amt)} → {fmt_bal(up['credits'])}",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]]))
        try: await context.bot.send_message(uid,f"💰 +{fmt_price(amt)} added!\nBalance: {fmt_bal(up['credits'])}")
        except: pass
    else:
        if u["credits"]<amt:
            await q.edit_message_text(f"❌ Only {fmt_bal(u['credits'])}.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_deduct")]])); return
        db.deduct_credits(uid,amt,"Admin"); up=db.get_user(uid)
        await q.edit_message_text(f"➖ -{fmt_price(amt)} → {fmt_bal(up['credits'])}",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]]))

# ══════════════════════════════════════════════════════════
# PRODUCTS
# ══════════════════════════════════════════════════════════
_PRODUCTS_PAGE = 20

# ── Reusable product picker: paginated + Microsoft-separated + searchable ──────────
# Products / Add Stock / View-Delete Stock / Bulk Edit Prices all need "pick a product
# from the whole catalog". With 200+ SKUs, listing every product as a button in one
# message blew past Telegram's limits (message >4096 chars / reply_markup too large),
# which is why Add Stock & Bulk Edit Prices silently did nothing. So: paginate
# (_PICK_PAGE per page), keep Microsoft behind a "🪟 Microsoft" filter instead of
# flooding the list, and give every page a 🔍 Search + ◀ Back.
_PICK_PAGE = 20

def _pick_label_stock(p):
    st  = "🟢" if p["active"] else "🔴"
    stk = sm.get_stock_count(p.get("stock_file")) if p["delivery_type"] == "auto" else "—"
    return "%s %s %s [%s]" % (st, p["emoji"], p["name"][:30], stk)

def _pick_label_price(p):
    st = "🟢" if p["active"] else "🔴"
    return "%s %s %s — %s" % (st, p["emoji"], p["name"][:30], fmt_price(p["price"]))

# kind -> (title, back_callback, item_callback(p) -> str, label(p) -> str)
_PICK = {
    "pr": ("🏪 PRODUCTS",            "admin_back",     lambda p: "viewprod_%d" % p["id"],      _pick_label_stock),
    "st": ("📦 ADD STOCK",           "admin_back",     lambda p: "stockadd_%d" % p["id"],       _pick_label_stock),
    "vs": ("🗂️ VIEW / DELETE STOCK", "admin_back",     lambda p: "vstk_prod_%d_0" % p["id"],    _pick_label_stock),
    "be": ("💲 BULK EDIT PRICES",    "admin_products", lambda p: "bulkeditprice_%d" % p["id"],  _pick_label_price),
    "bs": ("📦 BULK STOCK ADD",      "admin_back",     lambda p: "admin_bstock_%d" % p["id"],    _pick_label_stock),
}

def _build_picker(context, k, flt="a", page=0):
    """Return (text, InlineKeyboardMarkup) for a paginated product picker."""
    title, back_cb, item_cb, label = _PICK.get(k, _PICK["pr"])
    prods   = db.get_all_products()
    query   = ((context.user_data.get("pkq_%s" % k) or "").strip().lower()) if context else ""
    ms_list = [p for p in prods if pv.is_ms_product(p["name"])]
    non_ms  = [p for p in prods if not pv.is_ms_product(p["name"])]
    if query:
        base  = [p for p in prods if query in p["name"].lower()]   # search spans the WHOLE catalog (incl. Microsoft)
        scope = "🔍 “%s” (%d)" % (query, len(base))
    elif flt == "m":
        base, scope = ms_list, "🪟 Microsoft (%d)" % len(ms_list)
    else:
        base, scope = non_ms, "All (%d)" % len(non_ms)
    try:    page = int(page)
    except Exception: page = 0
    pages = max(1, (len(base) + _PICK_PAGE - 1) // _PICK_PAGE)
    page  = max(0, min(page, pages - 1))
    chunk = base[page * _PICK_PAGE:(page + 1) * _PICK_PAGE]
    text  = "%s\n━━━━━━━━━━━━━━━━━━━━━━\n%s" % (title, scope)
    if pages > 1:
        text += "  ·  Page %d/%d" % (page + 1, pages)
    if not chunk:
        text += "\n\n(nothing here)"
    kb = [[InlineKeyboardButton(label(p), callback_data=item_cb(p))] for p in chunk]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Prev", callback_data="pk_%s_%s_%d" % (k, flt, page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶", callback_data="pk_%s_%s_%d" % (k, flt, page + 1)))
    if nav:
        kb.append(nav)
    ctrl = [InlineKeyboardButton("🔍 Search", callback_data="pks_%s" % k)]
    if query:
        ctrl.append(InlineKeyboardButton("✖ Clear search", callback_data="pkc_%s" % k))
    elif flt == "m":
        ctrl.append(InlineKeyboardButton("📦 All (%d)" % len(non_ms), callback_data="pk_%s_a_0" % k))
    elif ms_list:
        ctrl.append(InlineKeyboardButton("🪟 Microsoft (%d)" % len(ms_list), callback_data="pk_%s_m_0" % k))
    kb.append(ctrl)
    kb.append([InlineKeyboardButton("◀ Back", callback_data=back_cb),
               InlineKeyboardButton("🏠 Admin", callback_data="admin_back")])
    return text, InlineKeyboardMarkup(kb)

async def _product_picker(q, context, k, flt="a", page=0):
    if context:
        context.user_data.pop("pk_search_k", None)
    text, markup = _build_picker(context, k, flt, page)
    await q.edit_message_text(text, reply_markup=markup)


async def _products(q, page=0):
    prods = db.get_all_products()
    total = len(prods)
    pages = max(1, (total + _PRODUCTS_PAGE - 1) // _PRODUCTS_PAGE)
    try:
        page = max(0, min(int(page), pages - 1))
    except Exception:
        page = 0
    chunk = prods[page * _PRODUCTS_PAGE:(page + 1) * _PRODUCTS_PAGE]
    text = "🏪 PRODUCTS (%d)\n━━━━━━━━━━━━━━━━━━━━━━" % total
    if pages > 1:
        text += "\nPage %d / %d" % (page + 1, pages)
    kb = []
    for p in chunk:
        st = "🟢" if p["active"] else "🔴"
        stk = sm.get_stock_count(p.get("stock_file")) if p["delivery_type"] == "auto" else "—"
        kb.append([InlineKeyboardButton(
            "%s %s %s — %s [%s]" % (st, p["emoji"], p["name"], fmt_price(p["price"]), stk),
            callback_data="viewprod_%d" % p["id"])])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Prev", callback_data="admin_products_p_%d" % (page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶", callback_data="admin_products_p_%d" % (page + 1)))
    if nav:
        kb.append(nav)
    kb += [
        [InlineKeyboardButton("➕ Add Product",        callback_data="admin_add_product"),
         InlineKeyboardButton("📦 Bulk Add",           callback_data="admin_bulk_add")],
        [InlineKeyboardButton("💲 Bulk Edit Prices",   callback_data="admin_bulk_edit_prices")],
        [InlineKeyboardButton("◀ Admin",               callback_data="admin_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _buylinks(q, page=0):
    """Paginated product list — tap one to get its shareable direct buy link."""
    prods = [p for p in db.get_all_products() if p.get("active", 1)]
    total = len(prods)
    pages = max(1, (total + _PRODUCTS_PAGE - 1) // _PRODUCTS_PAGE)
    try:
        page = max(0, min(int(page), pages - 1))
    except Exception:
        page = 0
    chunk = prods[page * _PRODUCTS_PAGE:(page + 1) * _PRODUCTS_PAGE]
    text = ("🔗 PRODUCT BUY LINKS (%d)\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Tap a product to get its direct buy link to share with customers." % total)
    if pages > 1:
        text += "\nPage %d / %d" % (page + 1, pages)
    kb = [[InlineKeyboardButton("%s %s — %s" % (p.get("emoji", "📦"), p["name"], fmt_price(p["price"])),
                                callback_data="getlink_%d" % p["id"])] for p in chunk]
    kb.insert(0, [InlineKeyboardButton("🔍 Search Product", callback_data="buylinks_search")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Prev", callback_data="buylinks_p_%d" % (page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶", callback_data="buylinks_p_%d" % (page + 1)))
    if nav:
        kb.append(nav)
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _buylinks_results(msg, context, term):
    """Buy-link buttons for products matching a search term (from Search Product)."""
    term_l = (term or "").strip().lower()
    prods = [p for p in db.get_all_products()
             if p.get("active", 1) and term_l and term_l in str(p.get("name", "")).lower()]
    if not prods:
        await msg.reply_text(
            ("🔍 No products match “%s”." % term.strip()) if term_l else "Please type a product name to search.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔍 Search again", callback_data="buylinks_search")],
                                               [InlineKeyboardButton("◀ Back to list", callback_data="admin_buylinks")]]))
        return
    shown = prods[:25]
    text = ("🔗 BUY LINKS — search results (%d)\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "“%s” — tap a product to get its share link." % (len(prods), term.strip()))
    if len(prods) > 25:
        text += "\n\n(Showing first 25 — type a more specific name.)"
    kb = [[InlineKeyboardButton("%s %s — %s" % (p.get("emoji", "📦"), p["name"], fmt_price(p["price"])),
                                callback_data="getlink_%d" % p["id"])] for p in shown]
    kb.append([InlineKeyboardButton("🔍 Search again", callback_data="buylinks_search")])
    kb.append([InlineKeyboardButton("◀ Back to list", callback_data="admin_buylinks")])
    await msg.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _buylink_show(q, context, pid):
    """Show a single product's direct buy link (copy + open + share)."""
    import html
    p = db.get_product(pid)
    if not p:
        await q.answer("Product not found.", show_alert=True); return
    bot_user = getattr(context.bot, "username", None)
    if not bot_user:
        try:
            bot_user = (await context.bot.get_me()).username
        except Exception:
            bot_user = None
    back = InlineKeyboardButton("◀ Back to list", callback_data="admin_buylinks")
    if not bot_user:
        await q.edit_message_text("⚠️ Bot username unavailable — set the BOT_USERNAME env var to enable share links.",
                                  reply_markup=InlineKeyboardMarkup([[back]]))
        return
    link = "https://t.me/%s?start=buy_%d" % (str(bot_user).lstrip("@"), pid)
    text = ("🔗 <b>Buy Link</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "%s <b>%s</b>\n💰 %s\n\n"
            "Direct buy link — opens the bot straight on this product:\n"
            "<code>%s</code>\n\n"
            "<i>Tap the link above to copy, then share it with your customer.</i>"
            % (p.get("emoji", "📦"), html.escape(str(p["name"])), fmt_price(p["price"]), link))
    kb = [[InlineKeyboardButton("🛒 Open link", url=link)], [back]]
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)

async def _product_detail_admin(q, context, pid):
    """Full product detail page with all edit options."""
    p = db.get_product(pid)
    if not p:
        await q.edit_message_text("❌ Product not found.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Products",callback_data="admin_products")]])); return
    stk = sm.get_stock_count(p.get("stock_file")) if p["delivery_type"]=="auto" else "N/A"
    res_prices = db.get_all_reseller_prices()
    rp = res_prices.get(p["id"])
    res_txt = fmt_price(rp) if rp else f"uses discount %"
    status = "🟢 Active" if p["active"] else "🔴 Inactive"
    text = (
        f"{p['emoji']} {p['name']}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 User Price: {fmt_price(p['price'])}\n"
        f"🤝 Reseller Price: {res_txt}\n"
        f"📦 Type: {p['delivery_type']}\n"
        f"📂 Category: {p.get('category','other')}\n"
        f"📊 Stock: {stk}\n"
        f"📋 Description: {p.get('description') or '—'}\n"
        f"📊 Status: {status}\n"
    )
    toggle_label = "🔴 Deactivate" if p["active"] else "🟢 Activate"
    kb = [
        [InlineKeyboardButton("📥 Add Stock",            callback_data=f"admin_bstock_{pid}"),
         InlineKeyboardButton("🗑️ Delete Product",      callback_data=f"admin_del_{pid}")],
        [InlineKeyboardButton("💰 Edit User Price",     callback_data=f"editprice_{pid}"),
         InlineKeyboardButton("🤝 Edit Reseller Price", callback_data=f"editresprice_{pid}")],
        [InlineKeyboardButton("📥 Add Stock",           callback_data=f"stockadd_{pid}"),
         InlineKeyboardButton("📸 Set Image",           callback_data=f"setimage_{pid}")],
        [InlineKeyboardButton("📝 Edit Description",    callback_data=f"editdesc_{pid}"),
         InlineKeyboardButton("📂 Change Category",     callback_data=f"editcat_{pid}")],
        [InlineKeyboardButton("🔄 Change Delivery Type", callback_data=f"edittype_{pid}"),
         InlineKeyboardButton("📥 Add Stock",            callback_data=f"stockadd_{pid}")],
        [InlineKeyboardButton(toggle_label,             callback_data=f"toggleprod_{pid}")],
        [InlineKeyboardButton("◀ Products",             callback_data="admin_products"),
         InlineKeyboardButton("🏠 Admin Home",          callback_data="admin_back")],
    ]
    if ai_client.is_enabled():
        kb.insert(-1, [InlineKeyboardButton("🤖 AI Promo (WhatsApp + Telegram)", callback_data=f"aipromo_{pid}")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _send_price_list(msg, header, context=None):
    """Send the (paginated) product price list as a new message after an edit."""
    text, markup = _build_picker(context, "be", "a", 0)
    if header:
        text = "%s\n\n%s" % (header, text)
    await msg.reply_text(text, reply_markup=markup)
    return
    prods = db.get_all_products()
    text  = f"{header}\n\n💲 PRODUCT PRICES\n━━━━━━━━━━━━━━━━━━━━━━\n\nTap any product to edit price | type 'skip' to skip:\n"
    kb = []
    for p in prods:
        st = "\U0001f7e2" if p["active"] else "\U0001f534"
        kb.append([InlineKeyboardButton(
            f"{st} {p['emoji']} {p['name']} — {fmt_price(p['price'])}",
            callback_data=f"bulkeditprice_{p['id']}")])
    kb.append([InlineKeyboardButton("\u25c4 Products", callback_data="admin_products"),
               InlineKeyboardButton("\U0001f3e0 Admin",  callback_data="admin_back")])
    await msg.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _bulk_edit_prices_list(q, context):
    """Show all products as buttons for one-by-one price editing."""
    prods = db.get_all_products()
    context.user_data["bulk_edit_queue"] = [p["id"] for p in prods]
    context.user_data["bulk_edit_done"]  = []
    text = (
        "\U0001f4b2 BULK EDIT PRICES\n"
        "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
        f"Tap any product to edit its price.\n"
        f"Or use 'Edit All One by One' to go sequentially.\n\n"
        f"Total: {len(prods)} products\n"
    )
    kb = []
    for p in prods:
        st = "\U0001f7e2" if p["active"] else "\U0001f534"
        kb.append([InlineKeyboardButton(
            f"{st} {p['emoji']} {p['name']} — {fmt_price(p['price'])}",
            callback_data=f"bulkeditprice_{p['id']}")])
    kb.append([InlineKeyboardButton("\u25c4 Products", callback_data="admin_products"),
               InlineKeyboardButton("\U0001f3e0 Admin",  callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _stock_prods(q):
    all_prods = db.get_all_products()
    if not all_prods:
        await q.edit_message_text("No products yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Admin", callback_data="admin_back")]])); return

    auto_prods   = [p for p in all_prods if p["delivery_type"] == "auto"]
    manual_prods = [p for p in all_prods if p["delivery_type"] == "manual"]

    total_stock = 0
    text = "📦 STOCK MANAGEMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb   = []

    if auto_prods:
        text += "⚡ AUTO-DELIVERY PRODUCTS:\n"
        for p in auto_prods:
            cnt = sm.get_stock_count(p.get("stock_file"))
            total_stock += cnt
            icon = "✅" if cnt > 5 else ("⚠️" if cnt > 0 else "🔴")
            text += f"{icon} {p['emoji']} {p['name']}: {cnt} items\n"
            kb.append([InlineKeyboardButton(
                f"📥 {p['emoji']} {p['name']} ({cnt} in stock)",
                callback_data=f"stockadd_{p['id']}")])

    if manual_prods:
        text += "\n📋 MANUAL-DELIVERY PRODUCTS (Add stock to make auto):\n"
        for p in manual_prods:
            text += f"📋 {p['emoji']} {p['name']}\n"
            kb.append([InlineKeyboardButton(
                f"📥 {p['emoji']} {p['name']} (manual → add stock)",
                callback_data=f"stockadd_{p['id']}")])

    text += f"\n📊 Total auto-delivery stock: {total_stock} items"
    kb.append([InlineKeyboardButton("📊 Check Stock Levels", callback_data="admin_stock_check")])
    kb.append([InlineKeyboardButton("◀ Admin",               callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _view_stock_menu(q):
    """Show product list to select which product stock to view/delete."""
    prods = db.get_all_products()
    kb    = []
    text  = "VIEW / DELETE STOCK\n\nSelect a product to view its keys:"
    for p in prods:
        sf  = p.get("stock_file") or ""
        cnt = sm.get_stock_count(sf) if sf else 0
        if cnt == 0:
            icon = "🔴"
        elif cnt <= 5:
            icon = "⚠️"
        else:
            icon = "✅"
        kb.append([InlineKeyboardButton(
            icon + " " + p["emoji"] + " " + p["name"][:28] + " (" + str(cnt) + " keys)",
            callback_data="vstk_prod_" + str(p["id"]) + "_0")])
    kb.append([InlineKeyboardButton("Back", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _view_stock_product(q, pid, page=0):
    """Show paginated stock keys for one product with delete buttons."""
    p  = db.get_product(pid)
    if not p:
        await q.answer("Product not found.", show_alert=True); return

    sf          = p.get("stock_file") or ""
    per_page    = 8
    items, total = sm.get_stock_items(sf, page, per_page)
    total_pages = max(1, (total + per_page - 1) // per_page)

    text = (p["emoji"] + " " + p["name"] + "\n"
            "Total keys: " + str(total) + "  |  Page " + str(page + 1) + "/" + str(total_pages) + "\n\n"
            "Tap a key to DELETE it:").strip()

    kb = []

    if not items:
        kb.append([InlineKeyboardButton("No stock keys found.", callback_data="noop")])
    else:
        # Global index = page * per_page + local_index
        for local_idx, item in enumerate(items):
            global_idx = page * per_page + local_idx
            # Truncate display but show enough to identify the key
            display = item[:38] + ".." if len(item) > 40 else item
            kb.append([
                InlineKeyboardButton(str(global_idx + 1) + ". " + display, callback_data="noop"),
                InlineKeyboardButton("🗑️", callback_data="vstk_del_" + str(pid) + "_" + str(global_idx) + "_" + str(page)),
            ])

    # Pagination row
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Prev", callback_data="vstk_prod_" + str(pid) + "_" + str(page - 1)))
    if (page + 1) < total_pages:
        nav.append(InlineKeyboardButton("Next ▶", callback_data="vstk_prod_" + str(pid) + "_" + str(page + 1)))
    if nav:
        kb.append(nav)

    # Action buttons
    kb.append([
        InlineKeyboardButton("📥 Add More Stock", callback_data="stockadd_" + str(pid)),
        InlineKeyboardButton("🗑️ Clear ALL",      callback_data="vstk_clear_" + str(pid)),
    ])
    kb.append([InlineKeyboardButton("Back to Stock Menu", callback_data="admin_view_stock"),
               InlineKeyboardButton("Admin",              callback_data="admin_back")])

    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _stock_check_only(q):
    """View stock levels without purchasing intent — admin only fetch."""
    prods = [p for p in db.get_all_products() if p["delivery_type"]=="auto"]
    if not prods:
        await q.edit_message_text("No auto-delivery products.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Stock", callback_data="admin_addstock")]])); return

    text = "📊 STOCK LEVELS — OVERVIEW\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    low_stock = []
    out_stock = []
    total = 0

    for p in prods:
        cnt = sm.get_stock_count(p.get("stock_file"))
        total += cnt
        icon = "✅" if cnt > 5 else ("⚠️" if cnt > 0 else "🔴")
        text += f"{icon} {p['emoji']} {p['name']}\n   Stock: {cnt} items\n"
        if cnt == 0: out_stock.append(p['name'])
        elif cnt <= 5: low_stock.append(f"{p['name']} ({cnt})")

    text += f"\n━━━━━━━━━━━━━━━━━━━━━━\n"
    text += f"📦 Total Items: {total}\n"
    if out_stock: text += f"🔴 Out of Stock: {', '.join(out_stock)}\n"
    if low_stock: text += f"⚠️ Low Stock: {', '.join(low_stock)}\n"
    if not out_stock and not low_stock: text += "✅ All products well stocked!\n"

    kb = [
        [InlineKeyboardButton("📥 Add Stock to a Product", callback_data="admin_addstock")],
        [InlineKeyboardButton("◀ Admin", callback_data="admin_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

# ══════════════════════════════════════════════════════════
# VOUCHERS
# ══════════════════════════════════════════════════════════
async def _voucher_amounts(q):
    kb = [[InlineKeyboardButton(f"${x} (₹{x*current_usd_to_inr()})",callback_data=f"genvoucher_{x}") for x in r]
          for r in [[10,50,100,200],[250,500,750,2000]]]
    kb += [[InlineKeyboardButton("✏️ Custom USD",callback_data="admin_custom_voucher_usd")],
           [InlineKeyboardButton("✏️ Custom INR",callback_data="admin_custom_voucher_inr")],
           [InlineKeyboardButton("◀",callback_data="admin_back")]]
    await q.edit_message_text("🎟 CREATE VOUCHER\n\nAmount:",reply_markup=InlineKeyboardMarkup(kb))

async def _gen_voucher(q, amt):
    code = f"CR{amt}"+"".join(random.choices(string.ascii_uppercase+string.digits,k=12))
    for _ in range(10):
        if db.create_voucher(code,amt,q.from_user.id): break
        code = f"CR{amt}"+"".join(random.choices(string.ascii_uppercase+string.digits,k=12))
    await q.edit_message_text(
        f"✅ VOUCHER CREATED!\n\n💰 {fmt_price(amt)}\n🔑 Code:\n<code>{code}</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🎟 Another",callback_data="admin_voucher")],
            [InlineKeyboardButton("◀",callback_data="admin_back")]]))

async def _vouchers_list(q):
    vs = db.get_all_vouchers(20)
    if not vs:
        await q.edit_message_text("No vouchers.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎟 Create",callback_data="admin_voucher")],[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    text = "📃 VOUCHERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for v in vs:
        text += f"{'✅' if v['used'] else '🟢'} {fmt_price(v['credits'])} | <code>{v['code']}</code>\n"
    await q.edit_message_text(text,parse_mode="HTML",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎟 Create",callback_data="admin_voucher")],[InlineKeyboardButton("◀",callback_data="admin_back")]]))

# ══════════════════════════════════════════════════════════
# BLOGS / REQUESTS / MODERATORS
# ══════════════════════════════════════════════════════════
async def _blogs(q):
    blogs = db.get_all_blogs()
    text = "📚 BLOGS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for b in blogs: text += f"📖 {b['title']}" + (f" — {b['link']}" if b.get("link") else "") + "\n"
    if not blogs: text += "None.\n"
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ Add",callback_data="admin_add_blog")],[InlineKeyboardButton("◀",callback_data="admin_back")]]))

async def _requests(q):
    reqs = db.get_pending_requests()
    if not reqs:
        await q.edit_message_text("No requests.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    text = f"📝 REQUESTS ({len(reqs)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for r in reqs[:15]:
        u=db.get_user(r["user_id"]); fn=u["first_name"] if u else "?"
        text += f"#{r['id']} {fn}: {r['request_text'][:50]}\n"
        kb.append([InlineKeyboardButton(f"✏️ Reply #{r['id']}",callback_data=f"replyreq_{r['id']}"),
                   InlineKeyboardButton("📋 Will Notify",callback_data=f"replyreq_avail_{r['id']}")])
    kb.append([InlineKeyboardButton("◀",callback_data="admin_back")])
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup(kb))

async def _moderators(q, context):
    if not is_admin(q.from_user.id):
        await q.edit_message_text("⛔ Owner only."); return
    mods = db.get_all_moderators()
    text = "👮 MODERATORS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for m in mods:
        u=db.get_user(m["user_id"]); fn=u["first_name"] if u else str(m["user_id"])
        text += f"👮 {fn} — {m['permissions']}\n"
        kb.append([InlineKeyboardButton(f"❌ Remove {fn}",callback_data=f"removemod_{m['user_id']}")])
    if not mods: text += "None yet.\n"
    kb += [[InlineKeyboardButton("➕ Add Mod",callback_data="admin_add_mod")],[InlineKeyboardButton("◀",callback_data="admin_back")]]
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup(kb))

# ══════════════════════════════════════════════════════════
# CHAT
# ══════════════════════════════════════════════════════════
async def _chat_list(q, context):
    users = [u for u in db.get_all_users() if u["approved"] and not u["banned"]]
    kb = [[InlineKeyboardButton(f"💬 {u['first_name']} (@{u['username'] or '?'})",callback_data=f"chatuser_{u['user_id']}")] for u in users[:30]]
    kb.append([InlineKeyboardButton("◀",callback_data="admin_back")])
    await q.edit_message_text("💬 SELECT USER:",reply_markup=InlineKeyboardMarkup(kb))

async def _start_chat(q, context, uid):
    _cs(context); context.user_data["chat_with_uid"] = uid
    if "active_chats" not in context.bot_data: context.bot_data["active_chats"] = {}
    context.bot_data["active_chats"][str(uid)] = q.from_user.id
    u = db.get_user(uid); fn = u["first_name"] if u else "?"
    kb = [[InlineKeyboardButton("📧 Email",callback_data=f"chatask_{uid}_email"),InlineKeyboardButton("🔢 OTP",callback_data=f"chatask_{uid}_otp")],
          [InlineKeyboardButton("📱 Phone",callback_data=f"chatask_{uid}_phone"),InlineKeyboardButton("🔑 Activation",callback_data=f"chatask_{uid}_activation")],
          [InlineKeyboardButton("🔗 Login Link",callback_data=f"chatask_{uid}_login"),InlineKeyboardButton("📋 Screenshot",callback_data=f"chatask_{uid}_screenshot")],
          [InlineKeyboardButton("✏️ Custom",callback_data=f"chatcustom_{uid}")],
          [InlineKeyboardButton("🔴 End Chat",callback_data="endchat")]]
    await q.edit_message_text(f"💬 CHAT — {fn}\n🟢 Active. Type to send.",reply_markup=InlineKeyboardMarkup(kb))
    try: await context.bot.send_message(uid,"💬 Admin started a chat. Reply here.")
    except: pass

async def _quick_ask(q, context, uid, t):
    msgs={"email":"📧 Please share your Email ID:","otp":"🔢 Please share OTP:","phone":"📱 Phone Number:","activation":"🔑 Activation Code:","login":"🔗 Login Link:","screenshot":"📋 Send Screenshot."}
    try: await context.bot.send_message(uid,f"💬 Admin:\n\n{msgs.get(t,'Please share required info.')}")
    except: pass
    await q.edit_message_text("✅ Sent.",reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("📧",callback_data=f"chatask_{uid}_email"),InlineKeyboardButton("🔢",callback_data=f"chatask_{uid}_otp"),InlineKeyboardButton("📱",callback_data=f"chatask_{uid}_phone")],
        [InlineKeyboardButton("🔑",callback_data=f"chatask_{uid}_activation"),InlineKeyboardButton("🔗",callback_data=f"chatask_{uid}_login")],
        [InlineKeyboardButton("🔴 End",callback_data="endchat")]]))

async def _end_chat(q, context):
    uid = context.user_data.pop("chat_with_uid",None)
    if uid and "active_chats" in context.bot_data: context.bot_data["active_chats"].pop(str(uid),None)
    if uid:
        try: await context.bot.send_message(uid,f"💬 Chat ended. @{ADMIN_CONTACT}")
        except: pass
    await q.edit_message_text("🔴 Chat ended.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]]))

async def _chat_requests(q, context):
    reqs = db.get_pending_chat_requests()
    if not reqs:
        await q.edit_message_text("📩 No pending.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    text = f"📩 CHAT REQUESTS ({len(reqs)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for r in reqs[:15]:
        u=db.get_user(r["user_id"]); fn=u["first_name"] if u else "?"
        text += f"#{r['id']} {fn}: {r['topic']}\n"
        kb.append([InlineKeyboardButton(f"✅ Accept #{r['id']} — {fn}",callback_data=f"acceptchat_{r['id']}")])
    kb.append([InlineKeyboardButton("◀",callback_data="admin_back")])
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup(kb))

async def _accept_chat(q, context, rid):
    r = db.get_chat_request(rid)
    if not r: await q.edit_message_text("❌ Not found."); return
    db.accept_chat_request(rid,q.from_user.id)
    await _start_chat(q,context,r["user_id"])
    try: await context.bot.send_message(r["user_id"],f"💬 Chat accepted!\nTopic: {r['topic']}\n\nType your message:")
    except: pass

# ══════════════════════════════════════════════════════════
# HELPER FUNCTIONS — Sales Report & Bulk Stock
# ══════════════════════════════════════════════════════════

async def _bulk_delivery_menu(q):
    """Show bulk delivery type change menu."""
    prods = db.get_all_products()
    auto_c   = sum(1 for p in prods if p["delivery_type"] == "auto")
    manual_c = sum(1 for p in prods if p["delivery_type"] == "manual")
    text = (
        "BULK DELIVERY TYPE CHANGE\n"
        "Total products: " + str(len(prods)) + "\n"
        "Auto: " + str(auto_c) + "  |  Manual: " + str(manual_c) + "\n\n"
        "Choose what to do:"
    )
    kb = [
        [InlineKeyboardButton(
            "Convert MANUAL → AUTO (" + str(manual_c) + " products)",
            callback_data="admin_bulk_delivery_auto")],
        [InlineKeyboardButton(
            "Convert AUTO → MANUAL (" + str(auto_c) + " products)",
            callback_data="admin_bulk_delivery_manual")],
        [InlineKeyboardButton("Back", callback_data="admin_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _bulk_delivery_list(q, target_type, context=None):
    """
    Show all products that CAN be changed to target_type.
    target_type = "auto"   → show current manual products (to convert to auto)
    target_type = "manual" → show current auto products (to convert to manual)
    """
    prods     = db.get_all_products()
    opposite  = "manual" if target_type == "auto" else "auto"
    sel_key   = "bdel_selected_" + target_type
    sel       = (context.user_data.get(sel_key, set()) if context else set())

    # Candidates = products currently set to opposite type
    candidates = [p for p in prods if p["delivery_type"] == opposite]
    # Also show already-correct ones (greyed) for reference
    already    = [p for p in prods if p["delivery_type"] == target_type]

    arrow = "MANUAL → AUTO" if target_type == "auto" else "AUTO → MANUAL"
    text  = (
        "BULK: Convert " + arrow + "\n"
        "Tap products to select/deselect.\n"
        "Selected: " + str(len(sel)) + " / " + str(len(candidates)) + "\n"
    )
    kb = []

    if candidates:
        kb.append([InlineKeyboardButton("── Select from list ──", callback_data="noop")])
        for p in candidates:
            sf   = p.get("stock_file") or ""
            cnt  = sm.get_stock_count(sf) if sf else 0
            tick = "☑️" if p["id"] in sel else "☐"
            stk  = " (" + str(cnt) + " keys)" if target_type == "manual" else ""
            kb.append([InlineKeyboardButton(
                tick + " " + p["emoji"] + " " + p["name"][:28] + stk,
                callback_data="admin_bdel_sel_" + str(p["id"]) + "_" + target_type)])
    else:
        text += "\nNo products to convert!"

    if already:
        kb.append([InlineKeyboardButton(
            "── Already " + target_type.upper() + " (" + str(len(already)) + ") ──",
            callback_data="noop")])
        for p in already[:5]:
            kb.append([InlineKeyboardButton(
                "✅ " + p["emoji"] + " " + p["name"][:32],
                callback_data="noop")])
        if len(already) > 5:
            kb.append([InlineKeyboardButton(
                "... and " + str(len(already) - 5) + " more",
                callback_data="noop")])

    # Action buttons
    action_row = []
    if candidates:
        action_row.append(InlineKeyboardButton(
            "Select All", callback_data="admin_bdel_all_" + target_type))
        action_row.append(InlineKeyboardButton(
            "Clear All",  callback_data="admin_bdel_none_" + target_type))
    if action_row:
        kb.append(action_row)

    if sel:
        kb.append([InlineKeyboardButton(
            "APPLY TO " + str(len(sel)) + " PRODUCTS",
            callback_data="admin_bdel_confirm_" + target_type)])

    kb.append([InlineKeyboardButton("Back", callback_data="admin_bulk_delivery")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _bulk_stock_menu(q):
    """Show all products for bulk stock add."""
    prods = db.get_all_products()
    kb = []
    for p in prods:
        sf  = p.get("stock_file") or ""
        cnt = sm.get_stock_count(sf) if sf else 0
        icon = "✅" if cnt > 5 else ("⚠️" if cnt > 0 else "🔴")
        kb.append([InlineKeyboardButton(
            icon + " " + p["emoji"] + " " + p["name"][:28] + " (" + str(cnt) + " in stock)",
            callback_data="admin_bstock_" + str(p["id"]))])
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text("Select product to add stock:", reply_markup=InlineKeyboardMarkup(kb))


async def _show_sales_report(q, days=30):
    """Show sales report for given number of days."""
    try:
        summary = db.get_sales_summary(days)
        by_prod = db.get_sales_report(days)
        by_day  = db.get_sales_by_day(7)
    except Exception as e:
        await q.edit_message_text(
            "No sales data yet. Sales will be tracked going forward.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))
        return

    lines = [
        "SALES REPORT — Last " + str(days) + " days",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "Orders:  " + str(summary.get("orders", 0)),
        "Items:   " + str(summary.get("items", 0)),
        "Revenue: Rs." + str(summary.get("revenue", 0)),
        "",
        "TOP PRODUCTS:",
    ]
    for i, p in enumerate(by_prod[:10], 1):
        lines.append(str(i) + ". " + p["product_name"][:25] + " — " + str(p["total_qty"]) + " sold | Rs." + str(p["total_revenue"]))
    if not by_prod:
        lines.append("  No sales yet")

    lines += ["", "DAILY — last 7 days:"]
    for row in by_day:
        lines.append("  " + row["day"] + ": " + str(row["orders"]) + " orders | Rs." + str(row["revenue"]))
    if not by_day:
        lines.append("  No data yet")

    kb = [
        [InlineKeyboardButton("7 Days",  callback_data="admin_sales_7"),
         InlineKeyboardButton("30 Days", callback_data="admin_sales_30"),
         InlineKeyboardButton("90 Days", callback_data="admin_sales_90")],
        [InlineKeyboardButton("◀ Admin", callback_data="admin_back")],
    ]
    await q.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(kb))


# ══════════════════════════════════════════════════════════
# TEXT HANDLER (admin states)
# ══════════════════════════════════════════════════════════
async def handle_admin_text(update, context):
    uid = update.effective_user.id
    if not is_staff(uid): return False

    # ── Buy-links product search ──
    if context.user_data.get("awaiting_buylinks_search"):
        context.user_data.pop("awaiting_buylinks_search", None)
        await _buylinks_results(update.message, context, (update.message.text or ""))
        return True

    # ── Generate custom payment link ──
    if context.user_data.get("awaiting_paylink"):
        context.user_data.pop("awaiting_paylink", None)
        parts = (update.message.text or "").strip().split(None, 1)
        try:
            amt = int(round(float(parts[0].replace("₹", "").replace(",", "")))) if parts else 0
        except Exception:
            amt = 0
        if amt <= 0:
            await update.message.reply_text(
                "❌ Send a valid amount, e.g.  1500 Netflix 1yr",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))
            return True
        note = parts[1].strip() if len(parts) > 1 else ""
        try:
            link = paylinks.generate(amt, note)
            url = paylinks.pay_url(link["token"])
        except Exception as e:
            await update.message.reply_text("❌ Couldn't create link: %s" % e,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))
            return True
        await update.message.reply_text(
            "✅ <b>Payment link created</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💰 Payable: <b>₹%s</b>%s\n\n"
            "🔗 Share this link:\n%s\n\n"
            "<i>The buyer must pay exactly ₹%s for auto-verify. You'll be notified here when it's paid.</i>"
            % (int(link["amount"]), ("\n📝 " + note) if note else "", url, int(link["amount"])),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ New Link", callback_data="admin_paylink")],
                [InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))
        return True

    # ── Brand logos: capture custom-emoji icons ──
    if context.user_data.get("awaiting_brand_logos"):
        pairs = _parse_brand_logos(update.message)
        if pairs:
            context.user_data.pop("awaiting_brand_logos", None)
            saved = []
            for label, value, kind in pairs:
                key = _brand_key(label)
                if key:
                    db.set_brand_logo(key, value, label, kind=kind)
                    saved.append(label + ("" if kind == "custom" else " " + value))
            await update.message.reply_text(
                "✅ Saved %d brand icon(s):\n%s\n\nOpen the shop — they now show on the brand &amp; plan buttons."
                % (len(saved), ", ".join(saved) if saved else "—"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ Add More",    callback_data="admin_brandlogos_add")],
                    [InlineKeyboardButton("🎨 Brand Icons", callback_data="admin_brandlogos")],
                    [InlineKeyboardButton("◀ Admin",        callback_data="admin_back")]]))
        else:
            await update.message.reply_text(
                "❌ No emoji detected in that message.\n\n"
                "Type the brand name, a space, then its icon — a custom-emoji logo (tap it so it "
                "appears inline, not as a separate sticker) or a plain emoji. Example:  ChatGPT 🤖\n\n"
                "Send again, or tap Cancel.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Cancel", callback_data="admin_brandlogos")]]))
        return True

    # ── Bot command: edit menu text ──
    if context.user_data.get("editing_cmd"):
        cmd = context.user_data.pop("editing_cmd")
        new = (update.message.text or "").strip()
        if new.lower() == "reset":
            db.delete_setting("cmd_desc_" + cmd); note = "Restored default for /%s." % cmd
        else:
            db.set_setting("cmd_desc_" + cmd, new[:256]); note = "Updated /%s menu text." % cmd
        await _apply_bot_commands(context)
        await update.message.reply_text(
            "✅ " + note + "\n(Reopen the chat or pull down the menu to see the change.)",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 Bot Commands", callback_data="admin_botcmds")],
                [InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))
        return True

    # ── Bulk stock text input ──
    if context.user_data.get("bulk_stock_pid"):
        pid   = context.user_data.pop("bulk_stock_pid")
        p     = db.get_product(pid)
        sf    = db.set_product_auto(pid)
        lines = [l.strip() for l in update.message.text.strip().split("\n") if l.strip()]
        if lines:
            old_stock = sm.get_stock_count(sf)
            added, dupes = sm.add_stock(sf, lines)
            cnt  = sm.get_stock_count(sf)
            if added:
                await update_posts.sendStockNotification(context.bot, db.get_product(pid), "new_stock", old_stock)
            msg2 = (p["emoji"] + " " + p["name"] + "\n"
                   "Added: " + str(added) + " keys\n"
                   + ("Duplicates skipped: " + str(dupes) + "\n" if dupes else "")
                   + "Total stock now: " + str(cnt))
            await update.message.reply_text(
                msg2,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Add More",       callback_data="admin_bstock_" + str(pid))],
                    [InlineKeyboardButton("View/Del Stock", callback_data="vstk_prod_" + str(pid) + "_0")],
                    [InlineKeyboardButton("All Stock",      callback_data="admin_bulk_stock")],
                    [InlineKeyboardButton("Admin",          callback_data="admin_back")]]))
        return True

    # ── New category — step: key ──
    if context.user_data.get("admin_cat_step") == "key":
        key = update.message.text.strip().lower().replace(" ", "_")
        context.user_data["new_cat_key"]    = key
        context.user_data["admin_cat_step"] = "name"
        await update.message.reply_text(
            "Now send category name with emoji:\nExample: 🎮 Gaming Tools",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="admin_back")]]))
        return True

    # ── New category — step: name ──
    if context.user_data.get("admin_cat_step") == "name":
        name = update.message.text.strip()
        key  = context.user_data.pop("new_cat_key", "newcat")
        context.user_data.pop("admin_cat_step", None)
        emoji = "📦"
        for ch in name:
            if not ch.isalpha() and not ch.isspace() and not ch.isdigit():
                emoji = ch; break
        db.add_custom_category(key, name, emoji)
        await update.message.reply_text(
            "Category created: " + name + "\nKey: " + key + "\n\nNow assign products to it via Products → Change Category.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True

    # ── Rename category ──
    if context.user_data.get("admin_cat_step") == "rename":
        name    = update.message.text.strip()
        cat_key = context.user_data.pop("rename_cat_key", None)
        context.user_data.pop("admin_cat_step", None)
        if cat_key:
            emoji = "📦"
            for ch in name:
                if not ch.isalpha() and not ch.isspace() and not ch.isdigit():
                    emoji = ch; break
            db.rename_category(cat_key, name, emoji)
        await update.message.reply_text(
            "Renamed to: " + name,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True
    msg = update.message; text = msg.text.strip()

    # ── Admin product-picker search input ──
    if context.user_data.get("pk_search_k"):
        k = context.user_data.pop("pk_search_k")
        context.user_data["pkq_%s" % k] = text
        asyncio.create_task(_autodel(msg, 2))
        t, markup = _build_picker(context, k, "a", 0)
        await msg.reply_text(t, reply_markup=markup)
        return True

    # ── Custom rejection reason ──
    if context.user_data.get("reject_custom_reason"):
        context.user_data.pop("reject_custom_reason")
        rid = context.user_data.pop("rejecting_payment_rid",None)
        if rid:
            # Create a fake query-like object isn't possible; send as message
            pr = db.get_payment_request(rid)
            if pr:
                db.update_payment_request(rid, status="rejected", handled_by=uid, admin_note=text)
                u = db.get_user(pr["user_id"]); fn = u["first_name"] if u else "?"
                ok = await msg.reply_text(f"❌ Payment #{rid} rejected. {fn} notified.")
                asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,6))
                try:
                    await context.bot.send_message(pr["user_id"],
                        f"❌ PAYMENT #{rid} REJECTED\n\nReason: {text}\n\nContact @{ADMIN_CONTACT} for help.")
                except: pass
        return True

    # ── Payment method add flow ──
    step = context.user_data.get("pm_adding_step")
    if step == "name":
        context.user_data["pm_adding_name"] = text
        context.user_data["pm_adding_step"] = "value"
        mtype = context.user_data.get("pm_adding_type","custom")
        tinfo = PAYMENT_METHOD_TYPES.get(mtype,{"name":"Custom"})
        asyncio.create_task(_autodel(msg,2))
        await msg.reply_text(
            f"➕ {tinfo['name']}: {text}\n\n"
            f"Step 3: Enter the value (address/ID/number):\n"
            f"(e.g. UPI ID: user@upi  |  BTC: bc1q...  |  Binance ID: 123456789)\n\n/cancel")
        return True
    if step == "value":
        context.user_data["pm_adding_value"] = text
        context.user_data["pm_adding_step"]  = "note"
        asyncio.create_task(_autodel(msg,2))
        await msg.reply_text(
            f"Step 4 (optional): Enter an extra note for users\n"
            f"(e.g. 'Minimum ₹100', 'BEP20 network only')\n\n"
            f"Send 'skip' to skip:\n\n/cancel")
        return True
    if step == "note":
        note = None if text.lower()=="skip" else text
        context.user_data.pop("pm_adding_step",None)
        mtype  = context.user_data.pop("pm_adding_type","custom")
        name   = context.user_data.pop("pm_adding_name","Method")
        value  = context.user_data.pop("pm_adding_value","")
        mid    = db.add_payment_method(mtype, name, value, note)
        asyncio.create_task(_autodel(msg,2))
        ok = await msg.reply_text(
            f"✅ Payment method added!\n\n"
            f"{PAYMENT_METHOD_TYPES.get(mtype,{}).get('emoji','💰')} {name}\n"
            f"Value: {value}\n\n"
            f"Optionally send QR image via /admin → 💳 Pay Methods → Set QR\n\n/admin")
        asyncio.create_task(_autodel(ok,10))
        return True

    # ── Payment method edit ──
    if context.user_data.get("pm_editing_field") == "value":
        mid = context.user_data.pop("pm_editing_mid",None)
        context.user_data.pop("pm_editing_field",None)
        if mid: db.update_payment_method(mid, value=text)
        ok = await msg.reply_text(f"✅ Updated. /admin"); asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,6))
        return True
    if context.user_data.get("pm_editing_field") == "note":
        mid = context.user_data.pop("pm_editing_mid",None)
        context.user_data.pop("pm_editing_field",None)
        note = None if text.lower()=="none" else text
        if mid: db.update_payment_method(mid, extra_note=note)
        ok = await msg.reply_text(f"✅ Note updated. /admin"); asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,6))
        return True
    if context.user_data.get("pm_editing_field") == "paylink":
        mid = context.user_data.pop("pm_editing_mid",None)
        context.user_data.pop("pm_editing_field",None)
        link = None if text.strip().lower()=="none" else text.strip()
        if mid: db.update_payment_method(mid, pay_link=link)
        ok = await msg.reply_text(f"✅ Payment link updated. /admin"); asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,6))
        return True

    # ── Custom chat msg ──
    if "custom_chat_msg_uid" in context.user_data:
        target = context.user_data.pop("custom_chat_msg_uid")
        context.user_data["chat_with_uid"] = target
        if "active_chats" not in context.bot_data: context.bot_data["active_chats"] = {}
        context.bot_data["active_chats"][str(target)] = uid
        try:
            await context.bot.send_message(target,f"💬 Admin:\n\n{text}")
            ok = await msg.reply_text("✅ Sent!")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,4))
        except Exception as e: await msg.reply_text(f"❌ {e}")
        return True

    # ── Add moderator ──
    if context.user_data.get("adding_mod"):
        context.user_data.pop("adding_mod")
        try: mod_uid = int(text)
        except:
            err = await msg.reply_text("❌ Send numeric Telegram ID.")
            asyncio.create_task(_autodel(err,5)); return True
        u = db.get_user(mod_uid)
        if not u:
            err = await msg.reply_text("❌ User not found. Must /start first.")
            asyncio.create_task(_autodel(err,5)); return True
        db.add_moderator(mod_uid,uid)
        ok = await msg.reply_text(f"✅ {u['first_name']} is now a moderator!")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        try: await context.bot.send_message(mod_uid,"👮 You're now a moderator! Use /admin.")
        except: pass
        return True

    # ── Custom voucher ──
    if "custom_voucher" in context.user_data:
        mode = context.user_data.pop("custom_voucher")
        try: val = int(text); assert val > 0
        except:
            err = await msg.reply_text("❌ Invalid number.")
            asyncio.create_task(_autodel(err,5)); return True
        amt = max(1, int(float(val) / current_usd_to_inr())) if mode=="inr" else val
        code = f"CR{amt}"+"".join(random.choices(string.ascii_uppercase+string.digits,k=12))
        for _ in range(10):
            if db.create_voucher(code,amt,uid): break
            code = f"CR{amt}"+"".join(random.choices(string.ascii_uppercase+string.digits,k=12))
        asyncio.create_task(_autodel(msg,2))
        await msg.reply_text(f"✅ Voucher: {fmt_price(amt)}\n<code>{code}</code>\n/admin",parse_mode="HTML")
        return True

    if context.user_data.get("set_usdt_rate"):
        context.user_data.pop("set_usdt_rate", None)
        if text.lower() == "reset":
            db.delete_setting("usd_to_inr")
            rate = current_usd_to_inr()
            ok = await msg.reply_text(f"✅ Rate reset to default ₹{rate} /admin")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
            return True
        try:
            rate = float(text)
            assert rate > 0
        except:
            err = await msg.reply_text("❌ Enter a valid rate like 92.5 or 'reset'.")
            asyncio.create_task(_autodel(err,5)); return True
        db.set_setting("usd_to_inr", str(rate))
        ok = await msg.reply_text(f"✅ Updated: 1 USDT = ₹{rate} /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Active chat ──
    if "chat_with_uid" in context.user_data:
        t = context.user_data["chat_with_uid"]
        try:
            await context.bot.send_message(t,f"💬 Admin:\n\n{text}")
            ok = await msg.reply_text("✅ Sent.")
            asyncio.create_task(_autodel(msg,1)); asyncio.create_task(_autodel(ok,4))
        except Exception as e: await msg.reply_text(f"❌ {e}")
        return True

    # ── Deliver order ──
    if "deliver_oid" in context.user_data:
        oid = context.user_data.pop("deliver_oid"); d = text
        o = db.get_order(oid)
        if o and o.get("status") == "delivered":
            await msg.reply_text(
                "Order #" + str(oid) + " was already delivered automatically. No action needed.")
            return True
        db.update_order_status(oid,"delivered",delivery_data=d,delivered_qty=o.get("quantity",1) if o else 1)
        ok = await msg.reply_text(f"✅ #{oid} delivered! /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        if o:
            try:
                await context.bot.send_message(o["user_id"],
                    f"✅ ORDER #{oid} DELIVERED!\n\n📦 {o['product_name']}\n\n🔑:\n<code>{d}</code>\n\n⚠️ Save this! @{ADMIN_CONTACT}",
                    parse_mode="HTML")
            except: pass

            # ── Trigger referral commission ──
            buyer_id = o["user_id"]
            buyer    = db.get_user(buyer_id)
            if buyer and buyer.get("referred_by"):
                referrer_id = buyer["referred_by"]
                order_amt   = float(o.get("credits_used", 0))
                commission  = db.add_referral_commission(referrer_id, buyer_id, oid, order_amt)
                if commission > 0:
                    try:
                        await context.bot.send_message(
                            referrer_id,
                            f"💰 *Referral Commission!*\n\n"
                            f"Your referred user placed an order!\n"
                            f"💰 You earned *₹{commission:.2f}* commission!\n\n"
                            f"Check your earnings: /start → 🎁 Refer & Earn",
                            parse_mode="Markdown")
                    except: pass
        return True

    # ── Custom credit amount ──
    if "cr_uid" in context.user_data:
        tuid=context.user_data.pop("cr_uid"); mode=context.user_data.pop("cr_mode")
        try: amt=int(text); assert amt>0
        except:
            err=await msg.reply_text("❌ Invalid."); asyncio.create_task(_autodel(err,5)); return True
        u=db.get_user(tuid)
        if mode=="add":
            db.add_credits(tuid,amt,uid); up=db.get_user(tuid)
            ok=await msg.reply_text(f"✅ +{fmt_price(amt)} → {fmt_bal(up['credits'])} /admin")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
            try: await context.bot.send_message(tuid,f"💰 +{fmt_price(amt)}! Balance: {fmt_bal(up['credits'])}")
            except: pass
        else:
            if u["credits"]<amt:
                err=await msg.reply_text(f"❌ Only {fmt_bal(u['credits'])}."); asyncio.create_task(_autodel(err,5)); return True
            db.deduct_credits(tuid,amt,"Admin"); up=db.get_user(tuid)
            ok=await msg.reply_text(f"➖ -{fmt_price(amt)} → {fmt_bal(up['credits'])} /admin")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Edit reseller price per product ──
    if "edit_res_price_pid" in context.user_data:
        pid = context.user_data.pop("edit_res_price_pid")
        val = msg.text.strip().lower()
        if val == "reset":
            db._exec("DELETE FROM reseller_prices WHERE product_id=?",(pid,))
            db._reseller_cache.clear()
            ok = await msg.reply_text("✅ Reseller price reset — now uses discount % /admin")
        else:
            try:
                price = int(float(val)) if "." in val else int(val); assert price > 0
            except:
                err = await msg.reply_text("❌ Enter valid INR price or 'reset'.")
                asyncio.create_task(_autodel(err,5)); return True
            db.set_reseller_price(pid, price)
            ok = await msg.reply_text(f"✅ Reseller price set to {fmt_price(price)} /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Edit product description ──
    if "edit_desc_pid" in context.user_data:
        pid = context.user_data.pop("edit_desc_pid")
        db.update_product_description(pid, msg.text.strip())
        ok = await msg.reply_text("✅ Description updated. /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True


    # ── Bulk edit price (sequential flow) ──
    if "bulk_edit_pid" in context.user_data:
        pid = context.user_data.pop("bulk_edit_pid")
        val = text.strip().lower()
        p   = db.get_product(pid)
        if val != "skip":
            try:
                raw = text.strip()
                price = int(float(raw)) if "." in raw else int(raw)
                assert price > 0
            except:
                err = await msg.reply_text("\u274c Enter valid INR price or skip.")
                asyncio.create_task(_autodel(err,5)); return True
            old_price = int(p.get("price", 0)) if p else None
            db.update_product_price(pid, price)
            await update_posts.sendUpdatePost(context.bot, "price_update", {"product": db.get_product(pid), "old_price": old_price})
            ok_txt = f"\u2705 {p['emoji']} {p['name']} \u2192 {fmt_price(price)}"
        else:
            ok_txt = f"\u23ed\ufe0f Skipped: {p['emoji']} {p['name']}"
        asyncio.create_task(_autodel(msg,2))
        await _send_price_list(msg, ok_txt, context)
        return True

    # ── Single product price edit ──
    if "edit_price_pid" in context.user_data:
        pid = context.user_data.pop("edit_price_pid")
        try:
            raw = text.strip()
            pr  = int(float(raw)) if "." in raw else int(raw)
            assert pr > 0
        except:
            err = await msg.reply_text("\u274c Enter valid INR price (e.g. 299).")
            asyncio.create_task(_autodel(err,5)); return True
        old_p = db.get_product(pid)
        old_price = int(old_p.get("price", 0)) if old_p else None
        db.update_product_price(pid, pr)
        p = db.get_product(pid)
        await update_posts.sendUpdatePost(context.bot, "price_update", {"product": p, "old_price": old_price})
        asyncio.create_task(_autodel(msg,2))
        await _send_price_list(msg, f"\u2705 {p['emoji']} {p['name']} \u2192 {fmt_price(pr)}")
        return True

    # ── Add stock ──
    if "stock_pid" in context.user_data:
        pid=context.user_data.pop("stock_pid"); p=db.get_product(pid)
        entries=[l.strip() for l in text.split("\n") if l.strip()]
        if not entries:
            err=await msg.reply_text("❌ No entries."); asyncio.create_task(_autodel(err,5)); return True
        sf=p.get("stock_file")
        if not sf: sf=f"data/stock/product_{pid}.txt"; db.update_product_stock_file(pid,sf)
        old_stock = sm.get_stock_count(sf)
        added, dupes = sm.add_stock(sf, entries); total = sm.get_stock_count(sf)
        # If product was manual, convert to auto-delivery now that it has stock
        p_check = db.get_product(pid)
        if p_check and p_check["delivery_type"] == "manual":
            conn_sa = db.get_db(); conn_sa.execute("UPDATE products SET delivery_type='auto', stock_file=? WHERE id=?", (sf, pid)); conn_sa.commit()
            print(f"✅ Product #{pid} converted from manual to auto-delivery")
        if added:
            await update_posts.sendStockNotification(context.bot, db.get_product(pid), "new_stock", old_stock)
        ok=await msg.reply_text(f"✅ +{len(entries)} items. Total: {total} /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Add product ──
    # ── Bulk add products ──
    if context.user_data.get("bulk_adding_products"):
        context.user_data.pop("bulk_adding_products")
        lines = [l.strip() for l in msg.text.strip().split("\n") if l.strip() and not l.startswith("/")]
        if not lines:
            err = await msg.reply_text("❌ No products found."); asyncio.create_task(_autodel(err,5)); return True
        products_list = []; errors = []
        CAT_MAP = {"streaming","music","cloud","ai","design","business","dev","learning","other"}
        for i, line in enumerate(lines, 1):
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 3:
                errors.append(f"Line {i}: Need at least Name|Emoji|Price"); continue
            name  = parts[0]
            emoji = parts[1] if len(parts)>1 else "📦"
            try: price = int(parts[2]) if len(parts)>2 else 0; assert price > 0
            except: errors.append(f"Line {i}: Price must be positive integer"); continue
            dtype = parts[3].strip().lower() if len(parts)>3 else "manual"
            if dtype not in ("auto","manual"): dtype = "manual"
            cat   = parts[4].strip().lower() if len(parts)>4 else "other"
            if cat not in CAT_MAP: cat = "other"
            desc  = parts[5] if len(parts)>5 else None
            sf    = f"data/stock/{name.lower().replace(' ','_')[:20]}.txt" if dtype=="auto" else None
            products_list.append({"name":name,"emoji":emoji,"price":price,"delivery_type":dtype,
                                   "stock_file":sf,"category":cat,"description":desc})
        if products_list:
            db.bulk_add_products(products_list)
        asyncio.create_task(_autodel(msg,2))
        result = f"✅ {len(products_list)} products added!"
        result = f"\u2705 {len(products_list)} products added!"
        if errors: result += f"\n\n\u26a0\ufe0f Skipped {len(errors)} lines:\n" + "\n".join(errors[:5])
        ok = await msg.reply_text(result + "\n\n/admin"); asyncio.create_task(_autodel(ok,12))
        return True

    # ── Reseller bulk discount ──
    if context.user_data.get("bulk_res_discount"):
        context.user_data.pop("bulk_res_discount")
        try: disc = int(msg.text.strip()); assert 1 <= disc <= 90
        except:
            err = await msg.reply_text("❌ Enter a valid % between 1-90."); asyncio.create_task(_autodel(err,5)); return True
        db.bulk_set_reseller_prices(disc)
        asyncio.create_task(_autodel(msg,2))
        ok = await msg.reply_text(f"\u2705 Reseller prices set to {disc}% off retail for all products!\n\n/admin")
        asyncio.create_task(_autodel(ok,10)); return True

    # ── Reseller set individual discount ──
    if "set_res_disc_uid" in context.user_data:
        tuid = context.user_data.pop("set_res_disc_uid")
        try: disc = int(msg.text.strip()); assert 1 <= disc <= 90
        except:
            err = await msg.reply_text("❌ Enter a valid % between 1-90."); asyncio.create_task(_autodel(err,5)); return True
        db.set_reseller_discount(tuid, disc)
        u = db.get_user(tuid); fn = u["first_name"] if u else tuid
        asyncio.create_task(_autodel(msg,2))
        ok = await msg.reply_text(f"✅ {fn}'s reseller discount set to {disc}% /admin")
        asyncio.create_task(_autodel(ok,8))
        try: await context.bot.send_message(tuid, f"🏷 Your reseller discount has been updated to {disc}% off retail!")
        except: pass
        return True

    if context.user_data.get("adding_product"):
        raw = text.strip()
        parts = [x.strip() for x in (raw.split("|") if "|" in raw else raw.split("\n")) if x.strip()]
        try:
            _cats = set(db.get_all_categories().keys())
        except Exception:
            _cats = set(CATEGORIES.keys())
        def _isprice(s):
            try:
                return float(str(s).replace(",", "")) > 0
            except Exception:
                return False
        labeled = {}; rest = []
        price = dtype = cat = emoji = None
        for _p in parts:
            _low = _p.lower()
            _head = _p.split(":", 1)[0].strip().lower() if ":" in _p else ""
            if _head in ("name", "emoji", "price", "type", "category", "desc", "description"):
                labeled[_head] = _p.split(":", 1)[1].strip()
            elif price is None and _isprice(_p):
                price = _p
            elif dtype is None and _low in ("auto", "manual"):
                dtype = _low
            elif cat is None and _low in _cats:
                cat = _low
            elif emoji is None and len(_p) <= 3 and not _p.isalnum() and not _isprice(_p):
                emoji = _p
            else:
                rest.append(_p)
        name  = labeled.get("name") or (rest.pop(0) if rest else None)
        price = labeled.get("price") or price
        dtype = (labeled.get("type") or dtype or "manual").lower()
        cat   = labeled.get("category") or cat or "other"
        emoji = labeled.get("emoji") or emoji or "📦"
        desc  = labeled.get("description") or labeled.get("desc") or (" ".join(rest) if rest else None)
        if dtype not in ("auto", "manual"):
            dtype = "manual"
        if not name or not _isprice(price):
            err = await msg.reply_text(
                "❌ I need at least a Name and a Price.\n\n"
                "Try one line:  Netflix 1M | 299 | auto\n"
                "Or put Name and Price on separate lines.\n\n"
                "Send again, or /cancel")
            asyncio.create_task(_autodel(err, 15))
            return True
        context.user_data.pop("adding_product")
        price = int(float(str(price).replace(",", "")))
        sf = f"data/stock/{name.lower().replace(' ', '_')[:20]}.txt" if dtype == "auto" else None
        db.add_product(name, emoji, price, dtype, sf, category=cat, description=desc)
        ok = await msg.reply_text(f"✅ {emoji} {name} — {fmt_price(price)} [{dtype}] · {cat}\n\n/admin")
        asyncio.create_task(_autodel(msg, 2))
        asyncio.create_task(_autodel(ok, 10))
        return True

    # ── Add blog ──
    if context.user_data.get("adding_blog"):
        context.user_data.pop("adding_blog")
        lines=text.split("\n"); data={}
        for l in lines:
            if ":" in l: k,v=l.split(":",1); data[k.strip().lower()]=v.strip()
        title=data.get("title"); link=data.get("link"); content=data.get("content")
        if not title:
            err=await msg.reply_text("❌ Need Title."); asyncio.create_task(_autodel(err,5)); return True
        db.add_blog(title,content,link)
        ok=await msg.reply_text(f"✅ Blog: {title} /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Reply request ──
    if context.user_data.get("replying_request"):
        rid=context.user_data.pop("replying_request"); r=db.get_request(rid)
        db.reply_product_request(rid,text)
        ok=await msg.reply_text("✅ Replied. /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        if r:
            try: await context.bot.send_message(r["user_id"],f"📝 Reply to your request:\n\n{text}")
            except: pass
        return True

    # ── Broadcast ──
    # ── Referral setting edit ──
    if context.user_data.get("admin_ref_edit_field"):
        field = context.user_data.pop("admin_ref_edit_field")
        try:
            val = int(update.message.text.strip()); assert val >= 0
        except:
            await update.message.reply_text("❌ Enter a valid number."); return
        db.set_ref_setting(field, str(val))
        labels = {"referrer_bonus":"Referrer Bonus","referred_bonus":"Referred Bonus","min_recharge":"Min Recharge"}
        await update.message.reply_text(
            f"✅ {labels.get(field, field)} set to ₹{val}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎁 Ref Settings", callback_data="admin_ref_settings")]]))
        return

    # ── Bulk stock input ──
    if context.user_data.get("bulk_stock_pid"):
        pid   = context.user_data.pop("bulk_stock_pid")
        p     = db.get_product(pid)
        sf    = db.set_product_auto(pid)
        lines = [l.strip() for l in update.message.text.strip().split("\n") if l.strip()]
        if lines:
            old_stock = sm.get_stock_count(sf)
            _added, _dupes = sm.add_stock(sf, lines)
            cnt = sm.get_stock_count(sf)
            if _added:
                await update_posts.sendStockNotification(context.bot, db.get_product(pid), "new_stock", old_stock)
            await update.message.reply_text(
                "Added " + str(len(lines)) + " items to " + p["emoji"] + " " + p["name"] + "\nTotal stock: " + str(cnt),
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Add More", callback_data="admin_bstock_" + str(pid))],
                    [InlineKeyboardButton("All Stock", callback_data="admin_bulk_stock")],
                    [InlineKeyboardButton("Admin",     callback_data="admin_back")]]))
        return True

    # ── New category key ──
    if context.user_data.get("admin_cat_step") == "key":
        key = update.message.text.strip().lower().replace(" ", "_")
        context.user_data["new_cat_key"]   = key
        context.user_data["admin_cat_step"] = "name"
        await update.message.reply_text(
            "Now send category name with emoji:\nExample: Gaming Tools",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="admin_back")]]))
        return True

    if context.user_data.get("admin_cat_step") == "name":
        name = update.message.text.strip()
        key  = context.user_data.pop("new_cat_key", "new")
        context.user_data.pop("admin_cat_step")
        emoji = "📦"
        for ch in name:
            if not ch.isalpha() and not ch.isspace():
                emoji = ch; break
        db.add_custom_category(key, name, emoji)
        await update.message.reply_text(
            "Category created: " + name,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True

    # ── Rename category ──
    if context.user_data.get("admin_cat_step") == "rename":
        name    = update.message.text.strip()
        cat_key = context.user_data.pop("rename_cat_key", None)
        context.user_data.pop("admin_cat_step")
        if cat_key:
            emoji = "📦"
            for ch in name:
                if not ch.isalpha() and not ch.isspace():
                    emoji = ch; break
            db.rename_category(cat_key, name, emoji)
        await update.message.reply_text(
            "Renamed to: " + name,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True

    if context.user_data.get("waiting_broadcast"):
        context.user_data.pop("waiting_broadcast")
        wait = await msg.reply_text("📢 Broadcasting…")
        # Copy the original message (NOT a plain-text rebuild) so formatting, links, media
        # and custom/premium emoji survive. Don't auto-delete msg — copy_message reads it.
        sent, failed = await _broadcast_copy(context, msg)
        try: await wait.edit_text(f"📢 Broadcast sent to {sent} users ({failed} failed). /admin")
        except: pass
        asyncio.create_task(_autodel(wait,12))
        return True
        users=[u for u in db.get_all_users() if u["approved"] and db.get_setting("notif_off_"+str(u["user_id"]))!="1"]; s=f=0
        for u in users:
            try: await context.bot.send_message(u["user_id"],f"📢 ANNOUNCEMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n{text}"); s+=1
            except: f+=1
        ok=await msg.reply_text(f"✅ Sent to {s} ({f} failed) /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,10))
        return True

    return False

async def handle_admin_document(update, context):
    """Handle .txt file uploads for bulk stock add."""
    uid = update.effective_user.id
    if not is_staff(uid): return False

    doc = update.message.document
    if not doc: return False

    # Only accept .txt files
    fname = doc.file_name or ""
    if not fname.lower().endswith(".txt"):
        return False

    # Must be in stock-add mode
    pid = context.user_data.get("bulk_stock_pid")
    if not pid:
        # If not in stock-add mode, ask which product
        await update.message.reply_text(
            "To upload stock via TXT file:\n"
            "1. Go to Admin → Bulk Stock Add\n"
            "2. Select the product\n"
            "3. Then send the .txt file",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Bulk Stock Add", callback_data="admin_bulk_stock")]]))
        return True

    context.user_data.pop("bulk_stock_pid")
    p  = db.get_product(pid)
    sf = db.set_product_auto(pid)

    # Download file
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        raw     = await tg_file.download_as_bytearray()
        text    = raw.decode("utf-8", errors="ignore")
    except Exception as e:
        await update.message.reply_text("Failed to read file: " + str(e))
        return True

    # Parse lines
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        await update.message.reply_text("File is empty or has no valid lines.")
        return True

    old_stock = sm.get_stock_count(sf)
    added, dupes = sm.add_stock(sf, lines)
    cnt   = sm.get_stock_count(sf)
    if added:
        await update_posts.sendStockNotification(context.bot, db.get_product(pid), "new_stock", old_stock)

    result = (
        "FILE UPLOADED\n"
        + p["emoji"] + " " + p["name"] + "\n"
        + "File: " + fname + "\n"
        + "Lines in file:     " + str(len(lines)) + "\n"
        + "Added (unique):    " + str(added) + "\n"
        + ("Duplicates skipped: " + str(dupes) + "\n" if dupes else "")
        + "Total stock now:   " + str(cnt)
    )
    await update.message.reply_text(
        result,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("Upload Another File",   callback_data="admin_bstock_" + str(pid))],
            [InlineKeyboardButton("View Stock",            callback_data="vstk_prod_" + str(pid) + "_0")],
            [InlineKeyboardButton("Bulk Stock Menu",       callback_data="admin_bulk_stock")],
            [InlineKeyboardButton("Admin",                 callback_data="admin_back")]]))
    return True


async def handle_admin_photo(update, context):
    uid = update.effective_user.id
    if not is_staff(uid): return False

    # ── Bulk stock text input ──
    if context.user_data.get("bulk_stock_pid"):
        pid   = context.user_data.pop("bulk_stock_pid")
        p     = db.get_product(pid)
        sf    = db.set_product_auto(pid)
        lines = [l.strip() for l in update.message.text.strip().split("\n") if l.strip()]
        if lines:
            old_stock = sm.get_stock_count(sf)
            added, dupes = sm.add_stock(sf, lines)
            cnt  = sm.get_stock_count(sf)
            if added:
                await update_posts.sendStockNotification(context.bot, db.get_product(pid), "new_stock", old_stock)
            msg2 = (p["emoji"] + " " + p["name"] + "\n"
                   "Added: " + str(added) + " keys\n"
                   + ("Duplicates skipped: " + str(dupes) + "\n" if dupes else "")
                   + "Total stock now: " + str(cnt))
            await update.message.reply_text(
                msg2,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Add More",       callback_data="admin_bstock_" + str(pid))],
                    [InlineKeyboardButton("View/Del Stock", callback_data="vstk_prod_" + str(pid) + "_0")],
                    [InlineKeyboardButton("All Stock",      callback_data="admin_bulk_stock")],
                    [InlineKeyboardButton("Admin",          callback_data="admin_back")]]))
        return True

    # ── New category — step: key ──
    if context.user_data.get("admin_cat_step") == "key":
        key = update.message.text.strip().lower().replace(" ", "_")
        context.user_data["new_cat_key"]    = key
        context.user_data["admin_cat_step"] = "name"
        await update.message.reply_text(
            "Now send category name with emoji:\nExample: 🎮 Gaming Tools",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="admin_back")]]))
        return True

    # ── New category — step: name ──
    if context.user_data.get("admin_cat_step") == "name":
        name = update.message.text.strip()
        key  = context.user_data.pop("new_cat_key", "newcat")
        context.user_data.pop("admin_cat_step", None)
        emoji = "📦"
        for ch in name:
            if not ch.isalpha() and not ch.isspace() and not ch.isdigit():
                emoji = ch; break
        db.add_custom_category(key, name, emoji)
        await update.message.reply_text(
            "Category created: " + name + "\nKey: " + key + "\n\nNow assign products to it via Products → Change Category.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True

    # ── Rename category ──
    if context.user_data.get("admin_cat_step") == "rename":
        name    = update.message.text.strip()
        cat_key = context.user_data.pop("rename_cat_key", None)
        context.user_data.pop("admin_cat_step", None)
        if cat_key:
            emoji = "📦"
            for ch in name:
                if not ch.isalpha() and not ch.isspace() and not ch.isdigit():
                    emoji = ch; break
            db.rename_category(cat_key, name, emoji)
        await update.message.reply_text(
            "Renamed to: " + name,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Admin", callback_data="admin_back")]]))
        return True
    msg = update.message

    # ── QR code for payment method ──
    if context.user_data.get("pm_editing_field") == "qr":
        mid = context.user_data.pop("pm_editing_mid",None)
        context.user_data.pop("pm_editing_field",None)
        if mid:
            photo = msg.photo[-1]; f = await photo.get_file()
            os.makedirs("images",exist_ok=True)
            path = f"images/pm_{mid}_qr.jpg"; await f.download_to_drive(path)
            db.set_payment_method_qr(mid,path)
            ok = await msg.reply_text(f"✅ QR set for payment method! /admin")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Forward photo in active chat ──
    if "chat_with_uid" in context.user_data:
        t=context.user_data["chat_with_uid"]; photo=msg.photo[-1]; cap=msg.caption or ""
        try:
            await context.bot.send_photo(t,photo.file_id,caption=f"💬 Admin:\n{cap}" if cap else "💬 Admin image")
            ok=await msg.reply_text("✅ Sent.")
            asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,4))
        except: pass
        return True

    # ── Set product image ──
    if "set_image_pid" in context.user_data:
        pid=context.user_data.pop("set_image_pid"); photo=msg.photo[-1]
        f=await photo.get_file(); os.makedirs("images",exist_ok=True)
        path=f"images/product_{pid}.jpg"; await f.download_to_drive(path)
        db.update_product_image(pid,path)
        ok=await msg.reply_text("✅ Product image set! /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,8))
        return True

    # ── Promo broadcast ──
    if context.user_data.get("waiting_promo"):
        context.user_data.pop("waiting_promo"); photo=msg.photo[-1]; cap=msg.caption or ""
        users=[u for u in db.get_all_users() if u["approved"] and db.get_setting("notif_off_"+str(u["user_id"]))!="1"]; s=f=0
        for u in users:
            try: await context.bot.send_photo(u["user_id"],photo.file_id,caption=f"📣 {cap}"); s+=1
            except: f+=1
        ok=await msg.reply_text(f"✅ Promo sent to {s} /admin")
        asyncio.create_task(_autodel(msg,2)); asyncio.create_task(_autodel(ok,10))
        return True

    return False

# ══════════════════════════════════════════════════════════
# HELPER COMMANDS
# ══════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════
# REFERRAL SYSTEM ADMIN
# ══════════════════════════════════════════════════
async def _ref_settings(q, context):
    enabled    = db.get_ref_setting("enabled","1") == "1"
    pct        = db.get_ref_setting("commission_pct","10")
    min_unlock = db.get_ref_setting("min_unlock","500")
    min_wd     = db.get_ref_setting("min_withdrawal","2000")
    # Pre-assign emojis to avoid backslash-in-fstring error
    ico_on  = "🟢"  # green circle
    ico_off = "🔴"  # red circle
    ico_mon = "💰"  # money bag
    ico_lck = "🔒"  # lock
    ico_wd  = "💸"  # money wings
    ico_ch  = "📊"  # chart
    ico_bk  = "◀️"  # back arrow
    ico_ref = "🎁"  # gift
    sep     = "━" * 22
    inr     = "₹"
    status  = f"{ico_on} ON" if enabled else f"{ico_off} OFF"
    tog_lbl = f"{ico_off} Disable Program" if enabled else f"{ico_on} Enable Program"
    text = (
        f"{ico_ref} *REFER & EARN SETTINGS*\n"
        f"{sep}\n\n"
        f"Status: *{status}*\n\n"
        f"{ico_mon} Commission: *{pct}%* on every order (lifetime)\n\n"
        f"{ico_lck} Unlock after spending: *{inr}{min_unlock}*\n\n"
        f"{ico_wd} Min withdrawal: *{inr}{min_wd}*\n"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(tog_lbl, callback_data="admin_ref_toggle")],
        [InlineKeyboardButton(f"{ico_mon} Commission: {pct}%",         callback_data="admin_ref_set_commission_pct"),
         InlineKeyboardButton(f"{ico_lck} Unlock: {inr}{min_unlock}",  callback_data="admin_ref_set_min_unlock")],
        [InlineKeyboardButton(f"{ico_wd} Min Withdrawal: {inr}{min_wd}", callback_data="admin_ref_set_min_withdrawal")],
        [InlineKeyboardButton(f"{ico_ch} All Referrals",               callback_data="admin_ref_list")],
        [InlineKeyboardButton(f"{ico_wd} Pending Withdrawals",         callback_data="admin_ref_withdrawals")],
        [InlineKeyboardButton(f"{ico_bk} Admin",                       callback_data="admin_back")],
    ])
    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=kb)


async def _ref_withdrawals_admin(q):
    wds = db.get_pending_ref_withdrawals()
    if not wds:
        await q.edit_message_text("No pending withdrawal requests.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("\u25c0\ufe0f Back", callback_data="admin_ref_settings")]])); return
    text = f"\U0001f4b8 *Pending Withdrawals* ({len(wds)})\n\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
    kb = []
    for w in wds:
        text += f"\u2022 {w['first_name']} — \u20b9{w['amount']:,.2f} → `{w['upi_id']}`\n"
        kb.append([
            InlineKeyboardButton(f"\u2705 {w['first_name']} \u20b9{w['amount']:,.0f}", callback_data=f"admin_ref_wd_approve_{w['id']}"),
            InlineKeyboardButton("\u274c Reject", callback_data=f"admin_ref_wd_reject_{w['id']}"),
        ])
    kb.append([InlineKeyboardButton("\u25c0\ufe0f Back", callback_data="admin_ref_settings")])
    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb))


async def _ref_list(q):
    conn = db.get_db()
    rows = conn.execute("""\n        SELECT r.*, u1.first_name as ref_name, u2.first_name as joined_name\n        FROM referrals r\n        LEFT JOIN users u1 ON u1.user_id=r.referrer_id\n        LEFT JOIN users u2 ON u2.user_id=r.referred_id\n        ORDER BY r.created_at DESC LIMIT 30\n    """).fetchall()
    if not rows:
        await q.edit_message_text("No referrals yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="admin_ref_settings")]])); return

    total    = len(rows)
    rewarded = sum(1 for r in rows if r["status"] == "rewarded")
    text = f"📊 *ALL REFERRALS* ({total} total, {rewarded} rewarded)\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for r in rows:
        status = "✅" if r["status"] == "rewarded" else "⏳"
        text  += f"{status} {r['ref_name']} → {r['joined_name']}"
        if r["status"] == "rewarded":
            text += f" (+₹{r['bonus_referrer']})"
        text += "\n"
    await q.edit_message_text(text, parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="admin_ref_settings")]]))


async def cmd_topup(update, context):
    if not is_admin(update.effective_user.id): return
    if len(context.args)!=2: await update.message.reply_text("/topup <uid> <credits>"); return
    try: t,a=int(context.args[0]),int(context.args[1])
    except: return
    db.add_credits(t,a,update.effective_user.id)
    ok=await update.message.reply_text(f"✅ +{fmt_price(a)} to {t}")
    asyncio.create_task(_autodel(update.message,2)); asyncio.create_task(_autodel(ok,8))


async def cmd_subscription(update, context):
    """/subscription — show this rented bot's rental status + Renew / billing-portal
    buttons. Admin-only; a friendly no-op on the operator's own (standalone) deploys."""
    if not is_admin(update.effective_user.id):
        return
    try:
        import license_client
    except Exception:
        await update.message.reply_text("Subscription module unavailable.")
        return
    if not license_client.configured():
        await update.message.reply_text(
            "ℹ️ This bot isn't licence-managed — it runs standalone (no rental "
            "subscription is configured). Nothing to pay here.")
        return
    s = license_client.status() or {}
    locked = bool(s.get("locked"))
    st = str(s.get("status") or s.get("state") or "unknown")
    icon = "🟢" if st == "active" else "🟡" if st == "grace" else ("🔴" if locked else "⚪")
    lines = ["%s <b>Subscription — %s</b>" % (icon, html.escape(st.title())), ""]
    if s.get("business"): lines.append("👤 Licence: <b>%s</b>" % html.escape(str(s["business"])))
    if s.get("plan"):     lines.append("📦 Plan: <b>%s</b>" % html.escape(str(s["plan"])))
    if s.get("product"):  lines.append("🧩 Product: <b>%s</b>" % html.escape(str(s["product"])))
    if s.get("next_due"):
        due = html.escape(str(s["next_due"]))
        d = s.get("days_to_due")
        if isinstance(d, int):
            due += " (in %d days)" % d if d >= 0 else " (%d days overdue)" % (-d)
        lines.append("🗓 Next due: <b>%s</b>" % due)
    if s.get("message"):
        lines.append("\n" + html.escape(str(s["message"])))
    rows = []
    if s.get("renew_url"): rows.append([InlineKeyboardButton("💳 Pay / Renew", url=s["renew_url"])])
    portal = license_client.portal_link()
    if portal: rows.append([InlineKeyboardButton("🔗 Open billing portal", url=portal)])
    if s.get("support"):
        lines.append("\n💬 Support: %s" % html.escape(str(s["support"])))
    lines.append("\n<i>Your customer-facing bot keeps running even if a payment is "
                 "late — only admin access pauses if the subscription lapses past grace.</i>")
    await update.message.reply_text(
        "\n".join(lines), parse_mode="HTML", disable_web_page_preview=True,
        reply_markup=(InlineKeyboardMarkup(rows) if rows else None))

async def _send_broadcast(context, text):
    users = [
        u for u in db.get_all_users()
        if u["approved"] and db.get_setting("notif_off_" + str(u["user_id"])) != "1"
    ]
    sent = failed = 0
    body = "ANNOUNCEMENT\n" + ("-" * 22) + "\n\n" + text
    for u in users:
        try:
            await context.bot.send_message(u["user_id"], body)
            sent += 1
        except Exception:
            failed += 1
    return sent, failed

async def _broadcast_copy(context, src_msg):
    """Broadcast by COPYING the admin's original message to each user — preserves the
    message's formatting, links, media AND custom/premium emoji. (Rebuilding it as plain
    text, the old behaviour, stripped all of those — e.g. premium emoji became plain.)"""
    users = [u for u in db.get_all_users()
             if u["approved"] and not u["banned"]
             and db.get_setting("notif_off_" + str(u["user_id"])) != "1"]
    sent = failed = 0
    for u in users:
        try:
            await context.bot.copy_message(chat_id=u["user_id"],
                                            from_chat_id=src_msg.chat_id,
                                            message_id=src_msg.message_id)
            sent += 1
        except Exception:
            failed += 1
    return sent, failed

async def cmd_broadcast(update, context):
    if not is_admin(update.effective_user.id): return
    if not context.args:
        await update.message.reply_text("Usage: /broadcast your message here")
        return
    text=" ".join(context.args)
    sent, failed = await _send_broadcast(context, text)
    await update.message.reply_text(f"Broadcast sent to {sent} users ({failed} failed).")
    return
    for u in [u for u in db.get_all_users() if u["approved"]]:
        try: await context.bot.send_message(u["user_id"],f"📢 ANNOUNCEMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n{text}")
        except: pass

async def cmd_addstock(update, context): await update.message.reply_text("Use /admin → 📥 Stock")

async def cmd_endchat(update, context):
    if not is_staff(update.effective_user.id): return
    uid=context.user_data.pop("chat_with_uid",None)
    if uid and "active_chats" in context.bot_data: context.bot_data["active_chats"].pop(str(uid),None)
    if uid:
        try: await context.bot.send_message(uid,f"💬 Chat ended. @{ADMIN_CONTACT}")
        except: pass
    ok=await update.message.reply_text("🔴 Ended. /admin")
    asyncio.create_task(_autodel(update.message,2)); asyncio.create_task(_autodel(ok,5))

async def cmd_cancel(update, context):
    uid=context.user_data.get("chat_with_uid")
    if uid and "active_chats" in context.bot_data: context.bot_data["active_chats"].pop(str(uid),None)
    _cs(context)
    ok=await update.message.reply_text("❌ Cancelled. /admin")
    asyncio.create_task(_autodel(update.message,2)); asyncio.create_task(_autodel(ok,5))

async def _del(msg):
    try: await msg.delete()
    except: pass

async def _autodel(msg, delay):
    await asyncio.sleep(delay)
    try: await msg.delete()
    except: pass
