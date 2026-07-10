"""
Reseller Panel v7
Separate panel for approved resellers — same features as user panel but with reseller pricing.
"""
from telegram import Update, InlineKeyboardButton, ReplyKeyboardRemove
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup, styled_button
from config import ADMIN_IDS, ADMIN_CONTACT, CATEGORIES
import database as db
import reseller_api as rsapi
import stock_manager as sm
import supplier_client
from product_visuals import getBrandIcon, getProductEmoji
from helpers import fmt_price, fmt_bal, current_usd_to_inr, get_balance
import payment as pay_mod
import os, asyncio, html

RESELLER_KB = ReplyKeyboardRemove()

def get_reseller_kb(): return RESELLER_KB

class FreshCallback:
    def __init__(self, query, context):
        self._q = query
        self._context = context
        self._deleted = False

    def __getattr__(self, name):
        return getattr(self._q, name)

    async def _delete_source(self):
        if self._deleted:
            return
        self._deleted = True
        try:
            await self._q.message.delete()
        except Exception:
            pass

    async def edit_message_text(self, text, **kwargs):
        await self._delete_source()
        return await self._context.bot.send_message(self._q.message.chat_id, text, **kwargs)

def _get_bal(uid):
    return get_balance(uid)

def _res_price(product, reseller):
    """Get the effective reseller price for a product."""
    setting = rsapi.visible_setting(reseller["user_id"], product["id"]) if reseller else None
    return rsapi.effective_reseller_price(product, reseller, setting)

def _fmt(inr): return fmt_price(inr)

# ══════════════════════════════════════════════════════════
# RESELLER HOME
# ══════════════════════════════════════════════════════════
def _res_home_inline(uid):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛒 Reseller Shop",    callback_data="res_shop"),
         InlineKeyboardButton("📦 My Orders",        callback_data="res_orders")],
        [InlineKeyboardButton("💰 Balance & Top Up", callback_data="res_balance"),
         InlineKeyboardButton("👤 My Account",       callback_data="res_account")],
        [InlineKeyboardButton("ℹ️ Help",             callback_data="res_help")],
    ])

async def cmd_reseller_home(update, context):
    uid = update.effective_user.id
    reseller = db.get_reseller(uid)
    if (not reseller or not reseller.get("approved")) and uid in ADMIN_IDS:
        db.apply_reseller(uid)
        db.approve_reseller(uid, uid, 20)
        reseller = db.get_reseller(uid)
    if not reseller or not reseller["approved"]:
        await update.message.reply_text("❌ You are not an approved reseller.\n\nUse /start to go back to main menu.")
        return
    bal = fmt_bal(_get_bal(uid))
    disc = reseller.get("discount_pct", 20)
    asyncio.create_task(_del(update.message))
    await update.message.reply_text(
        f"🤝 RESELLER PANEL\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Welcome, {update.effective_user.first_name}!\n"
        f"💰 Balance: {bal}\n"
        f"🏷 Your Discount: {disc}% off retail price\n\n"
        f"Browse products at your exclusive prices below:",
        reply_markup=get_reseller_kb())
    await update.message.reply_text("Quick actions:", reply_markup=_res_home_inline(uid))
    await update.message.reply_text("API tools:", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("API Control Panel", callback_data="res_api")],
    ]))

# ══════════════════════════════════════════════════════════
# RESELLER CALLBACK ROUTER
# ══════════════════════════════════════════════════════════
async def reseller_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; uid = q.from_user.id; d = q.data
    await q.answer()
    q = FreshCallback(q, context)

    reseller = db.get_reseller(uid)
    if (not reseller or not reseller.get("approved")) and uid in ADMIN_IDS:
        db.apply_reseller(uid)
        db.approve_reseller(uid, uid, 20)
        reseller = db.get_reseller(uid)
    if not reseller or not reseller["approved"]:
        if d == "res_api":
            await _res_api_apply_page(q, uid)
            return
        await q.edit_message_text("❌ Not an approved reseller.")
        return

    if d == "res_home":
        bal = fmt_bal(_get_bal(uid))
        disc = reseller.get("discount_pct", 20)
        await q.edit_message_text(
            f"🤝 RESELLER PANEL\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💰 Balance: {bal}\n🏷 Discount: {disc}% off retail\n\nChoose an action:",
            reply_markup=_res_home_inline(uid))

    elif d == "res_shop":           await _res_cats(q, reseller)
    elif d.startswith("res_cat_"):  await _res_cat(q, d[8:], reseller)
    elif d.startswith("res_buy_"):  await _res_product_detail(q, context, int(d[8:]), reseller, uid)
    elif d.startswith("res_order_"):await _res_qty_select(q, context, int(d[10:]), reseller, uid)
    elif d.startswith("res_qty_"):
        parts=d.split("_"); await _res_confirm(q, context, int(parts[2]), int(parts[3]), reseller, uid)
    elif d.startswith("res_confirm_"):
        parts=d.split("_"); await _res_execute(q, context, int(parts[2]), int(parts[3]), reseller, uid)
    elif d == "res_cancel_buy":
        await q.edit_message_text("❌ Cancelled.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛒 Shop", callback_data="res_shop")]]))

    elif d.startswith("res_trackorder_"):  await _res_order_detail(q, int(d[15:]), uid)
    elif d == "res_orders":                await _res_orders(q, uid)
    elif d == "res_balance":
        bal=fmt_bal(_get_bal(uid))
        await q.edit_message_text(
            f"💰 WALLET\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 Balance: {bal}\n\n1 USD = ₹{current_usd_to_inr()}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Top Up Wallet",   callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🎟 Redeem Voucher",  callback_data="user_redeem_voucher")],
                [InlineKeyboardButton("🏠 Home",            callback_data="res_home")],
            ]))
    elif d == "res_account":        await _res_account(q, uid, reseller)
    elif d == "res_api":            await _res_api_panel(q, uid)
    elif d == "res_api_products":   await _res_api_products(q, uid)
    elif d.startswith("res_api_toggle_"):
        rsapi.toggle_product(uid, int(d[15:]))
        await _res_api_products(q, uid)
    elif d == "res_api_instructions": await _res_api_instructions(q, uid)
    elif d == "res_api_connect":    await _res_api_connect(q, uid)
    elif d == "res_api_ai":         await _res_api_ai(q, uid)
    elif d == "res_api_orders":     await _res_api_orders(q, uid, "recent")
    elif d.startswith("res_api_orders_"): await _res_api_orders(q, uid, d[15:])
    elif d == "res_api_rotate":     await _res_api_rotate(q, uid)
    elif d == "res_api_disable":    await _res_api_disable(q, uid)
    elif d == "res_help":
        disc = reseller.get("discount_pct", 20)
        await q.edit_message_text(
            f"ℹ️ RESELLER HELP\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🏷 Your discount: {disc}% off retail prices\n"
            f"🛒 Browse your exclusive prices in Reseller Shop\n"
            f"💰 Top up wallet to place orders\n"
            f"📦 Orders work same as regular users\n\n"
            f"For support: @{ADMIN_CONTACT}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"📞 Admin (@{ADMIN_CONTACT})", url=f"https://t.me/{ADMIN_CONTACT}")],
                [InlineKeyboardButton("🏠 Home", callback_data="res_home")],
            ]))

# ══════════════════════════════════════════════════════════
# SHOP
# ══════════════════════════════════════════════════════════
async def _res_api_apply_page(q, uid):
    existing = db.get_reseller(uid)
    status = "pending review" if existing else "not activated"
    text = (
        "<b>API CONTROL PANEL</b>\n"
        "----------------------\n\n"
        "<b>Status:</b> " + html.escape(status) + "\n\n"
        "Use this API to build your own website or Telegram bot using supplier products.\n\n"
        "<b>Flow:</b>\n"
        "1. Apply for API/reseller access.\n"
        "2. Admin approves and adds wallet balance.\n"
        "3. You choose products and set your profit price.\n"
        "4. Your customer orders on your bot/site.\n"
        "5. Order transfers to supplier panel.\n"
        "6. Your wallet is deducted and delivery is returned to your bot."
    )
    kb = []
    if not existing:
        kb.append([InlineKeyboardButton("Apply for API Access", callback_data="confirm_reseller_apply")])
    kb.append([InlineKeyboardButton("Main Menu", callback_data="user_home")])
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))


async def _res_api_panel(q, uid):
    summary = rsapi.reseller_summary(uid)
    text = (
        "<b>API CONTROL PANEL</b>\n"
        "----------------------\n\n"
        f"<b>Connection:</b> {html.escape(str(summary.get('token_status') or 'missing'))}\n"
        f"<b>Balance:</b> {html.escape(fmt_bal(summary.get('balance', 0)))}\n"
        f"<b>Products:</b> {summary.get('active_products', 0)}/{summary.get('total_products', 0)} visible\n"
        f"<b>Orders:</b> {summary.get('total_orders', 0)}\n"
        f"<b>Spent:</b> {html.escape(_fmt(summary.get('total_spent', 0)))}\n"
        f"<b>Token:</b> <code>{html.escape(str(summary.get('token_prefix') or 'not generated'))}</code>\n"
        f"<b>Last used:</b> {html.escape(str(summary.get('token_last_used_at') or '-'))}"
    )
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("Manage Products", callback_data="res_api_products")],
        [InlineKeyboardButton("Message for AI", callback_data="res_api_ai")],
        [InlineKeyboardButton("How to Connect", callback_data="res_api_connect")],
        [InlineKeyboardButton("Recent Orders", callback_data="res_api_orders")],
        [InlineKeyboardButton("Regenerate Key", callback_data="res_api_rotate"),
         InlineKeyboardButton("Disable API", callback_data="res_api_disable")],
        [InlineKeyboardButton("Main Menu", callback_data="user_home")],
    ]))


async def _res_api_products(q, uid):
    products = rsapi.reseller_products(uid, include_hidden=True)
    text = "<b>MANAGE API PRODUCTS</b>\n----------------------\nTap a product to show/hide it in your reseller bot.\n\n"
    kb = []
    for p in products[:40]:
        status = "✅ Visible" if p["visible"] else "❌ Hidden"
        action_type = "success" if p["visible"] else "danger"
        stock = "manual" if p.get("stock") is None else str(p.get("stock"))
        text += f"<b>{status}:</b> {html.escape(str(p['name']))} | {html.escape(fmt_price(p['price']))} | stock {html.escape(stock)}\n"
        kb.append([styled_button(f"{p['emoji']} {p['name'][:30]}", callback_data=f"res_api_toggle_{p['id']}", action_type=action_type)])
    kb.append([InlineKeyboardButton("API Panel", callback_data="res_api")])
    await q.edit_message_text(text[:3800], parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))


async def _res_api_instructions(q, uid):
    base = rsapi.public_base_url().rstrip("/")
    text = (
        "<b>INTEGRATION INSTRUCTIONS</b>\n"
        "----------------------\n\n"
        "Use your token as a Bearer token. Keep it private.\n\n"
        f"<b>Base URL:</b> <code>{html.escape(base)}</code>\n\n"
        "<b>Required endpoints:</b>\n"
        f"<code>GET {html.escape(base)}/reseller/products</code>\n"
        f"<code>GET {html.escape(base)}/reseller/balance</code>\n"
        f"<code>GET {html.escape(base)}/reseller/orders</code>\n"
        f"<code>POST {html.escape(base)}/reseller/purchase</code>\n\n"
        "<b>Header:</b>\n<code>Authorization: Bearer YOUR_TOKEN</code>"
    )
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("How to Connect", callback_data="res_api_connect")],
        [InlineKeyboardButton("API Panel", callback_data="res_api")],
    ]))


async def _res_api_ai(q, uid):
    base = rsapi.public_base_url().rstrip("/")
    text = (
        "<b>MESSAGE FOR AI</b>\n"
        "----------------------\n\n"
        "Build a Telegram bot or website that connects to my supplier API.\n\n"
        "Store connection data in the database, not hardcoded files.\n"
        "<b>Use Bearer token auth:</b>\n"
        "<code>Authorization: Bearer RESELLER_TOKEN</code>\n\n"
        "<b>Endpoints:</b>\n"
        f"<code>GET {html.escape(base)}/reseller/products</code> - fetch visible products\n"
        f"<code>GET {html.escape(base)}/reseller/balance</code> - reseller wallet balance\n"
        f"<code>GET {html.escape(base)}/reseller/orders</code> - reseller order history\n"
        f"<code>POST {html.escape(base)}/reseller/purchase</code> - buy product after customer order\n\n"
        "<b>Purchase JSON:</b>\n"
        "<code>{\"product_id\":123,\"quantity\":1,\"buyer_info\":{\"chat_id\":\"CUSTOMER_ID\"}}</code>\n\n"
        "When purchase succeeds, deliver returned delivery_payload to the customer from the reseller bot.\n"
        "Use parse_mode HTML if premium/custom emoji or formatted keys are used."
    )
    await q.edit_message_text(text[:3900], parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("How to Connect", callback_data="res_api_connect")],
        [InlineKeyboardButton("API Panel", callback_data="res_api")],
    ]))


async def _res_api_orders(q, uid, filter_name="recent"):
    api_filter = "30d" if filter_name == "recent" else filter_name
    orders = rsapi.recent_orders(uid, api_filter, 20)
    title = "RECENT API ORDERS"
    if filter_name != "recent":
        title += " - " + filter_name.upper()
    text = "<b>" + html.escape(title) + "</b>\n----------------------\n\n"
    if not orders:
        text += "No orders yet."
    else:
        for o in orders[:12]:
            text += (
                "<b>#" + html.escape(str(o.get("order_id") or o.get("id"))) + "</b> | "
                + html.escape(str(o.get("product_name") or "Product")[:28]) + "\n"
                + "<b>Qty:</b> " + html.escape(str(o.get("qty", 1)))
                + " | <b>Amount:</b> " + html.escape(_fmt(o.get("amount_charged", 0)))
                + " | <b>Status:</b> " + html.escape(str(o.get("status") or "-")) + "\n"
                + html.escape(str(o.get("created_at") or "")[:16]) + "\n\n"
            )
    await q.edit_message_text(text[:3900], parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("Recent", callback_data="res_api_orders"),
         InlineKeyboardButton("Delivered", callback_data="res_api_orders_delivered")],
        [InlineKeyboardButton("Failed", callback_data="res_api_orders_failed"),
         InlineKeyboardButton("Refunded", callback_data="res_api_orders_refunded")],
        [InlineKeyboardButton("API Panel", callback_data="res_api")],
    ]))


async def _res_api_connect(q, uid):
    text = (
        "<b>HOW TO CONNECT</b>\n"
        "----------------------\n\n"
        "1. Rotate API Key if you do not have one.\n"
        "2. Add the token to your reseller bot config/database.\n"
        "3. Your bot should fetch /reseller/products.\n"
        "4. Your bot should call /reseller/purchase when buyer pays you.\n\n"
        "Raw token is shown only once after rotation."
    )
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("Rotate API Key", callback_data="res_api_rotate")],
        [InlineKeyboardButton("API Panel", callback_data="res_api")],
    ]))


def _make_conn_code(token, base_url):
    """Bundle token + base URL into a single conn_ code (same format external
    providers use), so a reseller can connect their bot with one paste."""
    import base64 as _b64, json as _json
    raw = _json.dumps({"k": token, "u": (base_url or "").rstrip("/")}, separators=(",", ":"))
    return "conn_" + _b64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

async def _res_api_rotate(q, uid):
    token = rsapi.rotate_token(uid, created_by=uid)
    base  = rsapi.public_base_url()
    conn  = _make_conn_code(token, base)
    text = (
        "<b>NEW API KEY</b>\n"
        "----------------------\n\n"
        "<b>One-tap connect code</b> — paste this into the other bot's "
        "<i>Suppliers → Connect</i> box:\n\n"
        f"<code>{conn}</code>\n\n"
        "It bundles your token + URL. Copy it now — it is not shown again.\n\n"
        f"<b>Raw token:</b> <code>{token}</code>\n"
        f"<b>Base URL:</b> <code>{base}</code>"
    )
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("API Panel", callback_data="res_api")],
    ]))


async def _res_api_disable(q, uid):
    rsapi.disable_token(uid)
    await q.edit_message_text("<b>API token disabled.</b>\n\nRotate a new key when you want to reconnect.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("API Panel", callback_data="res_api")]]))


async def _res_cats(q, reseller):
    visible_ids = {p["id"] for p in rsapi.reseller_products(reseller["user_id"], include_hidden=False)}
    prods = [p for p in db.get_products() if p["id"] in visible_ids]
    cats = set(p["category"] for p in prods)
    disc = reseller.get("discount_pct", 20)
    text = (f"🛒 RESELLER SHOP\n━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 Balance: {fmt_bal(_get_bal(q.from_user.id))}\n"
            f"🏷 Your Discount: {disc}% off retail\n\nChoose category:")
    kb = []
    for cid, cat in CATEGORIES.items():
        if cid in cats:
            cnt = len([p for p in prods if p["category"]==cid])
            kb.append([InlineKeyboardButton(f"{cat['name']} ({cnt})", callback_data=f"res_cat_{cid}")])
    kb.append([InlineKeyboardButton("🏠 Home", callback_data="res_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _res_cat(q, cat_id, reseller):
    visible_ids = {p["id"] for p in rsapi.reseller_products(reseller["user_id"], include_hidden=False)}
    prods = [p for p in db.get_products_by_category(cat_id) if p["id"] in visible_ids]
    cat_name = CATEGORIES.get(cat_id, {}).get("name", cat_id)
    if not prods:
        await q.edit_message_text(f"No products in {cat_name}.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀ Shop", callback_data="res_shop")]])); return
    text = f"{cat_name}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb = []
    for p in prods:
        rp = _res_price(p, reseller)
        stk = f" [{sm.get_stock_count(p.get('stock_file'))} in stock]" if p["delivery_type"]=="auto" else ""
        cid, bemoji = getBrandIcon(p)            # brand custom-emoji logo / unicode override
        txt_emoji = bemoji or getProductEmoji(p)
        text += f"{txt_emoji} {p['name']} — {_fmt(rp)}{stk}\n"
        if cid:
            kb.append([InlineKeyboardButton(f"{p['name']} — {_fmt(rp)}", callback_data=f"res_buy_{p['id']}",
                                            api_kwargs={"icon_custom_emoji_id": cid})])
        else:
            kb.append([InlineKeyboardButton(f"{txt_emoji} {p['name']} — {_fmt(rp)}", callback_data=f"res_buy_{p['id']}")])
    kb.append([InlineKeyboardButton("◀ All Categories", callback_data="res_shop")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _res_product_detail(q, context, pid, reseller, uid):
    p = db.get_product(pid)
    if p and not int(rsapi.visible_setting(uid, pid).get("visible", 1)):
        await q.edit_message_text("This product is hidden in your reseller bot.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Manage Products", callback_data="res_api_products")]])); return
    if not p:
        await q.edit_message_text("❌ Not found.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀", callback_data="res_shop")]])); return
    bal = _get_bal(uid)
    rp = _res_price(p, reseller)
    stk = sm.get_stock_count(p.get("stock_file")) if p["delivery_type"]=="auto" else None
    disc = reseller.get("discount_pct", 20)
    caption = (
        f"{p['emoji']} {p['name']}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 Your Price: {_fmt(rp)}\n"
        f"🏪 Retail Price: {_fmt(p['price'])}\n"
        f"🏷 Your Saving: {disc}%\n"
    )
    if p.get("description"): caption += f"\n📋 {p['description']}\n"
    if stk is not None: caption += f"\n📦 Stock: {stk} available\n"
    caption += f"\n💳 Your Balance: {fmt_bal(bal)}"
    kb = []
    if bal >= rp:
        kb.append([InlineKeyboardButton("🛒 Order Now", callback_data=f"res_order_{pid}")])
    else:
        kb.append([InlineKeyboardButton(f"💳 Top Up Wallet", callback_data="res_balance")])
    kb.append([InlineKeyboardButton("◀ Back", callback_data=f"res_cat_{p.get('category','other')}")])

    if p.get("image_file") and os.path.exists(p["image_file"]):
        try:
            await q.message.delete()
            await context.bot.send_photo(uid, open(p["image_file"],"rb"), caption=caption, reply_markup=InlineKeyboardMarkup(kb))
            return
        except: pass
    await q.edit_message_text(caption, reply_markup=InlineKeyboardMarkup(kb))

async def _res_qty_select(q, context, pid, reseller, uid):
    p = db.get_product(pid)
    if not p: return
    bal = _get_bal(uid); rp = _res_price(p, reseller)
    if bal < rp:
        await q.edit_message_text(
            f"❌ Insufficient balance!\nYour Price: {_fmt(rp)}\nBalance: {fmt_bal(bal)}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💳 Top Up", callback_data="res_balance")]])); return
    max_total = bal // rp if rp > 0 else 99
    max_show  = min(max_total, 10)
    text = (f"📦 {p['emoji']} {p['name']}\n"
            f"💰 {_fmt(rp)} each (your price)\n"
            f"💳 Balance: {fmt_bal(bal)}\n\nQty:")
    kb = []; row = []
    for i in range(1, max_show+1):
        row.append(InlineKeyboardButton(f"{i}x — {_fmt(rp*i)}", callback_data=f"res_qty_{pid}_{i}"))
        if len(row)==2: kb.append(row); row=[]
    if row: kb.append(row)
    kb.append([InlineKeyboardButton("❌ Cancel", callback_data="res_cancel_buy")])
    try: await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
    except: await context.bot.send_message(uid, text, reply_markup=InlineKeyboardMarkup(kb))

async def _res_confirm(q, context, pid, qty, reseller, uid):
    p = db.get_product(pid)
    if not p: return
    rp = _res_price(p, reseller); total = rp * qty; bal = _get_bal(uid)
    if bal < total:
        await q.edit_message_text(f"❌ Need {_fmt(total)}, have {fmt_bal(bal)}.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💳 Top Up", callback_data="res_balance")]])); return
    text = (f"🛒 CONFIRM RESELLER ORDER\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"{p['emoji']} {p['name']}\n📦 Qty: {qty}\n"
            f"💰 Your Price: {_fmt(total)}\n💳 After: {fmt_bal(bal-total)}\n\nConfirm?")
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Place Order", callback_data=f"res_confirm_{pid}_{qty}"),
         InlineKeyboardButton("❌ Cancel",      callback_data="res_cancel_buy")]]))

async def _res_execute(q, context, pid, qty, reseller, uid):
    # Rate limit
    import time
    lk = f"_res_order_{uid}"
    if context.user_data.get(lk, 0) > time.time()-3:
        await q.answer("⏳ Wait a moment...", show_alert=True); return
    context.user_data[lk] = time.time()

    p = db.get_product(pid)
    if not p: return
    rp = _res_price(p, reseller); total = rp*qty; bal = _get_bal(uid)
    if bal < total:
        await q.edit_message_text("❌ Insufficient balance.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💳 Top Up", callback_data="res_balance")]])); return

    db.deduct_credits(uid, total, f"Reseller Order:{p['name']} x{qty}")
    delivered=0; items=[]
    if str(p.get("stock_file") or "").startswith("supplier:"):
        items = await asyncio.get_running_loop().run_in_executor(None, supplier_client.fulfill, p["stock_file"], qty); delivered=len(items)
    elif p["delivery_type"]=="auto" and p.get("stock_file"):
        items = sm.pop_stock_multi(p["stock_file"], qty); delivered=len(items)

    if delivered==qty and delivered>0:
        dtxt="\n".join(items)
        oid=db.create_order(uid,pid,p["name"],total,qty,qty,dtxt,"delivered",is_reseller=1)
        await q.edit_message_text(
            f"✅ RESELLER ORDER #{oid} DELIVERED!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"{p['emoji']} {p['name']} x{qty}\n\n"
            f"🔑 Keys:\n<code>{dtxt}</code>\n\n"
            f"💰 Balance: {fmt_bal(_get_bal(uid))}\n⚠️ Save this!",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 More", callback_data="res_shop")],
                [InlineKeyboardButton("🏠 Home", callback_data="res_home")]]))
    else:
        dtxt="\n".join(items) if items else None
        status="pending" if not items else "pending"
        oid=db.create_order(uid,pid,p["name"],total,qty,delivered,dtxt,status,is_reseller=1)
        text=(f"✅ RESELLER ORDER #{oid} PLACED!\n\n📦 {p['name']} x{qty}\n"
              f"{'✅ '+str(delivered)+' delivered, ⏳ '+str(qty-delivered)+' pending' if delivered else '👨‍💼 Admin will deliver soon.'}\n"
              f"⏱ 10min–24hrs")
        if dtxt: text+=f"\n\n🔑 Delivered:\n<code>{dtxt}</code>"
        await q.edit_message_text(text,parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📦 Track", callback_data=f"res_trackorder_{oid}")],
                [InlineKeyboardButton("🛒 More",  callback_data="res_shop")]]))

    for aid in ADMIN_IDS:
        try: await context.bot.send_message(aid,
            f"🤝 RESELLER ORDER #{oid}!\n👤 {q.from_user.first_name}\n📦 {p['name']} x{qty}\n💰 {_fmt(total)}\n/admin")
        except: pass

async def _res_order_detail(q, oid, uid):
    o = db.get_order(oid)
    if not o or o["user_id"]!=uid:
        await q.edit_message_text("❌ Not found."); return
    smap={"pending":"⏳ Pending","processing":"🔄 Processing","delivered":"✅ Delivered","cancelled":"❌ Cancelled"}
    text=(f"📦 RESELLER ORDER #{o['id']}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
          f"📦 {o['product_name']}\n📊 {o['quantity']}x | {o['delivered_qty']}/{o['quantity']}\n"
          f"💰 {_fmt(o['credits_used'])}\n{smap.get(o['status'],o['status'])}\n🕐 {o['created_at']}\n")
    if o.get("delivery_data"): text+=f"\n🔑:\n<code>{o['delivery_data']}</code>"
    await q.edit_message_text(text,parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 All Orders",callback_data="res_orders")],
            [InlineKeyboardButton("🏠 Home",callback_data="res_home")]]))

async def _res_orders(q, uid):
    orders=db.get_user_orders(uid)
    res_orders=[o for o in orders if o.get("is_reseller")]
    if not res_orders:
        await q.edit_message_text("📋 No reseller orders yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛒 Shop",callback_data="res_shop")]])); return
    smap={"pending":"⏳","processing":"🔄","delivered":"✅","cancelled":"❌"}
    text="📋 RESELLER ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb=[]
    for o in res_orders[:15]:
        qi=f" x{o.get('quantity',1)}" if o.get('quantity',1)>1 else ""
        text+=f"{smap.get(o['status'])} #{o['id']} | {o['product_name']}{qi} | {_fmt(o['credits_used'])}\n"
        kb.append([InlineKeyboardButton(f"#{o['id']} {o['product_name']}{qi}",callback_data=f"res_trackorder_{o['id']}")])
    kb.append([InlineKeyboardButton("🏠 Home",callback_data="res_home")])
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup(kb))

async def _res_account(q, uid, reseller):
    orders=db.get_user_orders(uid)
    res_orders=[o for o in orders if o.get("is_reseller")]
    delivered=len([o for o in res_orders if o["status"]=="delivered"])
    spent=sum(o["credits_used"] for o in res_orders if o["status"]=="delivered")
    disc=reseller.get("discount_pct",20)
    text=(f"👤 RESELLER ACCOUNT\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
          f"💳 Balance: {fmt_bal(_get_bal(uid))}\n"
          f"🏷 Discount: {disc}% off retail\n\n"
          f"📦 Total Reseller Orders: {len(res_orders)}\n"
          f"✅ Delivered: {delivered}\n"
          f"💰 Total Spent: {_fmt(spent)}")
    await q.edit_message_text(text,reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 My Orders",    callback_data="res_orders")],
        [InlineKeyboardButton("💳 Top Up",       callback_data="res_balance")],
        [InlineKeyboardButton("🏠 Home",         callback_data="res_home")]]))

async def _del(msg):
    try: await msg.delete()
    except: pass
