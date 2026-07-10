"""
User Panel v6 — Beautiful UI, First-timer friendly, Category-wise shop
"""
from telegram import Update, InlineKeyboardButton, ReplyKeyboardRemove, BotCommand, WebAppInfo
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import ADMIN_IDS, ADMIN_CONTACT, CATEGORIES, REFER_ENABLED, WEBAPP_URL, BRAND_NAME

def _get_categories():
    try:
        return db.get_all_categories()
    except:
        return CATEGORIES

def _get_categories():
    try:
        return db.get_all_categories()
    except Exception:
        return CATEGORIES

def _get_categories():
    """Get all categories (built-in + custom) from DB."""
    try:
        return db.get_all_categories()
    except:
        return CATEGORIES
import database as db
import stock_manager as sm
import supplier_client
import ai_client
from helpers import fmt_price, fmt_bal, fmt_inr, inr_to_usd, usd_to_inr, nav_push, nav_back, nav_clear, get_balance, clear_pay_screen, track_pay_screen
from product_visuals import (buildProductButton, formatProductCard, formatProductLabel,
                             getProductEmoji, product_stock, brand_of, getBrandIcon, getBrandIconByKey, MS_BRAND_KEYS)
import payment as pay_mod
import upi_payment as upi_mod
import update_notifier as update_posts
import paypal_gmail as pp_mod
import os, asyncio, html, re
import appearance

_BOT_NAME = None
async def _botname(context):
    global _BOT_NAME
    if _BOT_NAME is None:
        try:
            me = await context.bot.get_me()
            _BOT_NAME = me.first_name or me.username or "our store"
        except Exception:
            _BOT_NAME = "our store"
    return _BOT_NAME

def _welcome_card(name, first_name, uid=None):
    tmpl = appearance.welcome_template()
    text = (tmpl.replace("{name}", html.escape(name))
                .replace("{first_name}", html.escape(first_name or "there")))
    if uid is not None:
        try:
            total_users = db.get_stats().get("total_users", 0)
        except Exception:
            total_users = 0
        text += (
            "\n\n"
            "🆔User ID: <code>" + str(uid) + "</code>\n"
            "👤Name: " + html.escape(first_name or "there") + "\n"
            "👥 Total Users: " + str(total_users) + "\n"
            "💵Balance: " + fmt_bal(_get_bal(uid))
        )
    return text

def _get_bal(uid):
    return get_balance(uid)

def _get_user_fast(uid, context):
    key = f"_u_{uid}"
    u = context.user_data.get(key)
    if u: return u
    u = db.get_user(uid)
    if u: context.user_data[key] = u
    return u

def _refresh_user(uid, context):
    context.user_data.pop(f"_u_{uid}", None)
    u = db.get_user(uid)
    if u: context.user_data[f"_u_{uid}"] = u
    return u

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

    async def edit_message_text(self, text, keep=False, **kwargs):
        # Edit the message IN PLACE first — this avoids the "delete then re-send" flash
        # that blanks the chat (and flashes the Start button on mobile) on every tap.
        # Only if it can't be edited in place (e.g. it's a photo message) do we fall
        # back to delete + re-send.
        try:
            sent = await self._q.edit_message_text(text, **kwargs)
            if not keep:
                try:
                    self._context.user_data["menu_msg_id"] = self._q.message.message_id
                except Exception:
                    pass
            return sent
        except Exception as e:
            if "not modified" in str(e).lower():
                return None   # already on this screen — nothing to redraw, no flash
        await self._delete_source()
        chat_id = self._q.message.chat_id
        sent = await self._context.bot.send_message(chat_id, text, **kwargs)
        if not keep:   # track as the single rolling menu so cmd_shop/cmd_start replace it
            try:
                self._context.user_data["menu_msg_id"] = sent.message_id
            except Exception:
                pass
        return sent

MENU_KB = ReplyKeyboardRemove()

def get_kb(uid):
    return MENU_KB

# Canonical command list (trigger, default menu text). Admins can override the
# text or hide a command from /admin → Settings → Bot Commands; triggers are fixed
# because they're wired to handlers.
COMMAND_DEFAULTS = [
    ("start",    "🏠 Home — Main Menu"),
    ("shop",     "🛒 Shop — Browse Products"),
    ("balance",  "💰 Balance — Wallet Balance"),
    ("recharge", "🔋 Recharge — Top Up Wallet"),
    ("myorders", "📋 My Orders — Order History"),
    ("track",    "📦 Track — Active Orders"),
    ("help",     "ℹ️ Help — Guide & Support"),
    ("reseller", "🤝 Reseller Panel"),
]

def build_command_list():
    """BotCommand list with admin overrides applied (hidden ones dropped)."""
    cmds = []
    for cmd, default_desc in COMMAND_DEFAULTS:
        if str(db.get_setting("cmd_hidden_" + cmd) or "") == "1":
            continue
        desc = (db.get_setting("cmd_desc_" + cmd) or default_desc)
        desc = str(desc).strip()[:256] or default_desc
        cmds.append(BotCommand(cmd, desc))
    return cmds

async def set_bot_commands(app):
    # Only /start is shown in the command (quick) menu. Other commands still work
    # if typed, but they're no longer suggested.
    try:
        desc = str(db.get_setting("cmd_desc_start") or "🏠 Home — Main Menu").strip()[:256] or "Home"
    except Exception:
        desc = "🏠 Home — Main Menu"
    try:
        await app.bot.set_my_commands([BotCommand("start", desc)])
    except Exception:
        await app.bot.set_my_commands([BotCommand("start", "Home")])

def _ab(key, cb):
    """Home-menu button with an optional admin-set custom-emoji icon."""
    icon = appearance.button_icon(key)
    return InlineKeyboardButton(appearance.label(key), callback_data=cb,
                                api_kwargs=({"icon_custom_emoji_id": icon} if icon else None))

def _home_inline(uid):
    rows = []
    if WEBAPP_URL:
        rows.append([InlineKeyboardButton("🛍 Open Shop App", web_app=WebAppInfo(url=WEBAPP_URL))])
    rows += [
        [_ab("shop", "goto_shop")],
        [_ab("deposit", "pay_topup_menu"),
         _ab("profile", "user_account")],
        [_ab("support", "userchat_menu")],
    ]
    if ai_client.is_enabled():
        rows.append([InlineKeyboardButton("🤖 AI Assistant", callback_data="ai_menu")])
    if REFER_ENABLED:
        rows.append([_ab("refer", "user_refer")])
    rows.append([_ab("community", "community_home")])
    rows.append([InlineKeyboardButton("API Control Panel", callback_data="res_api")])
    if uid in ADMIN_IDS:
        rows.insert(0, [InlineKeyboardButton("Admin Panel", callback_data="goto_admin")])
    return InlineKeyboardMarkup(rows)

async def cmd_webapp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not WEBAPP_URL:
        await update.message.reply_text(
            "Mini App URL is not configured.\n\n"
            "Set Railway variable:\n"
            "WEBAPP_URL=https://railwayfinal-production-c9ea.up.railway.app/webapp\n\n"
            "Then redeploy Railway."
        )
        return
    await update.message.reply_text(
        "Open the Mini App:",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🛍 Open Shop App", web_app=WebAppInfo(url=WEBAPP_URL))
        ]])
    )

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    du = db.get_or_create_user(u.id, u.username, u.first_name)
    _clear_user_state(context)
    asyncio.create_task(_trydelete(update.message))

    # ── Handle referral link (?start=ref_USERID) ──
    args = context.args
    if REFER_ENABLED and args and args[0].startswith("ref_"):
        try:
            referrer_id = int(args[0][4:])
            if referrer_id != u.id:  # can't refer yourself
                db.set_referrer(u.id, referrer_id)
        except: pass
    deep_link_pid = None
    if args and args[0].startswith("buy_"):
        try:
            deep_link_pid = int(args[0][4:])
        except Exception:
            deep_link_pid = None

    if du["banned"]:
        await update.message.reply_text(f"🚫 Your account has been banned.\n\nContact: @{ADMIN_CONTACT}"); return
    if not du["approved"]:
        db.approve_user(u.id); du = db.get_user(u.id)
        for aid in ADMIN_IDS:
            try: await context.bot.send_message(aid, f"🆕 New User Joined\n👤 {u.first_name} (@{u.username or 'N/A'})\n🔑 ID: {u.id}")
            except: pass
    name = await _botname(context)
    ready = await update.message.reply_text("Menu ready.", reply_markup=get_kb(u.id))
    asyncio.create_task(_autodel(ready, 3))
    await _replace_menu(update, context,
        _welcome_card(name, u.first_name, u.id),
        parse_mode="HTML",
        reply_markup=_home_inline(u.id),
        disable_web_page_preview=True)
    if deep_link_pid:
        await _send_deep_link_product(update.message, context, deep_link_pid, du)

def _clear_user_state(ctx):
    for k in ["waiting_voucher","custom_qty_pid","requesting_product","user_chat_type","searching_product","ai_support_q","ai_find_q"]:
        ctx.user_data.pop(k, None)

def _ai_buy_buttons(text, exclude_pid=None, limit=6):
    """Turn '#<id>' product refs in an AI reply into instant Buy buttons (open the
    product so the customer can buy in one more tap)."""
    rows, seen = [], set()
    for m in re.finditer(r"#(\d+)", text or ""):
        pid = int(m.group(1))
        if pid in seen or pid == exclude_pid:
            continue
        seen.add(pid)
        p = db.get_product(pid)
        if not p or not p.get("active", 1):
            continue
        label = "🛒 " + ((str(p.get("emoji","")) + " ") if p.get("emoji") else "") + p["name"][:26] + " — " + fmt_inr(p["price"])
        rows.append([InlineKeyboardButton(label, callback_data="buy_" + str(pid))])
        if len(rows) >= limit:
            break
    return rows
    pay_mod._clear_pay_state(ctx)

async def _keyboard_refer(update, context):
    if not REFER_ENABLED:
        await update.message.reply_text("🔒 Refer & Earn is currently unavailable.", reply_markup=get_kb(update.effective_user.id))
        return
    await update.message.reply_text(
        "🤝 REFER & EARN\n\nOpen your referral dashboard below.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🤝 Refer & Earn", callback_data="user_refer")],
            [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))

async def handle_keyboard_text(update, context):
    text = update.message.text
    if text in ("☰ Menu", "Menu"):
        await clear_pay_screen(context, update.effective_chat.id)
        await cmd_start(update, context)
        return True
    if text == "🛒 OTT Shop":
        await clear_pay_screen(context, update.effective_chat.id)
        await cmd_shop(update, context)
        return True
    t = update.message.text.strip()
    mapping = {
        "🏠 Home":          cmd_start,
        "🛒 OTT Shop":      cmd_shop,
        "🛒 Shop":          cmd_shop,
        "📋 My Orders":     cmd_myorders,
        "💰 Balance":       cmd_balance,
        "💳 Deposit":       cmd_recharge,
        "🔋 Recharge":      cmd_recharge,
        "🤝 Refer & Earn":  _keyboard_refer,
        "ℹ️ Help":          cmd_help,
        "🛒 Reseller Shop": _reseller_shop_redirect,
    }
    if t in mapping:
        await clear_pay_screen(context, update.effective_chat.id)
        await mapping[t](update, context); return True
    if t == "🛡️ Admin Panel":
        from admin_panel import admin_panel, is_staff
        if is_staff(update.effective_user.id):
            await admin_panel(update, context); return True
    return False

async def user_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; uid = q.from_user.id; d = q.data
    # Payment-method taps show a popup (show_alert) with the unique amount, so the
    # method handler must own the single allowed callback answer — don't pre-answer.
    if not d.startswith("pay_method_"):
        await q.answer()
    q = FreshCallback(q, context)
    if d == "goto_admin":
        await q.edit_message_text("🛡️ Use /admin command to open Admin Panel."); return
    du = _get_user_fast(uid, context)
    if not du: await q.answer("/start first.", show_alert=True); return
    if du["banned"]: await q.answer("🚫 You are banned.", show_alert=True); return
    if not du["approved"]: db.approve_user(uid); du = _refresh_user(uid, context)

    if d == "nav_back":
        prev = nav_back(context)
        await _nav_to(q, context, prev, uid, du); return
    if d == "noop": return

    elif d == "goto_shop":
        nav_clear(context); nav_push(context, "goto_shop"); await _brand_grid(q, du)
    elif d.startswith("brand_"):
        nav_push(context, d); await _brand_variants(q, context, du, d[6:])
    elif d.startswith("bpage_"):
        await _brand_variants(q, context, du, context.user_data.get("cur_brand", ""), int(d[6:]))
    elif d == "msgroup":
        nav_push(context, "msgroup"); await _ms_grid(q, du)
    elif d == "coming_soon":
        nav_push(context, "coming_soon"); await _coming_soon(q, du)
    elif d.startswith("coming_p_"):
        await _coming_soon(q, du, int(d[9:]))
    elif d.startswith("shop_page_"):
        await _shop_list(q, du, int(d[10:]))
    elif d.startswith("shop_refresh_"):
        await _shop_list(q, du, int(d[13:]), refresh=True)
    elif d == "shop_cats":
        await _cats(q, du)

    elif d == "shop_auto_delivery":
        nav_push(context, "shop_auto_delivery"); await _auto_delivery_page(q, du)
    elif d.startswith("autop_"):
        await _auto_delivery_page(q, du, int(d[6:]))
    elif d == "shop_manual_delivery":
        nav_push(context, "shop_manual_delivery"); await _manual_delivery_page(q, du)
    elif d.startswith("manualp_"):
        await _manual_delivery_page(q, du, int(d[8:]))
    elif d == "shop_all_products":
        nav_push(context, "shop_all_products"); await _all_products_page(q, du)
    elif d.startswith("cat_"):
        nav_push(context, d); await _cat(q, d[4:], du)
    elif d.startswith("buy_"):
        nav_push(context, d); await _product_detail(q, context, int(d[4:]), du)
    elif d.startswith("buynow_"):
        await _execute_purchase_wallet(q, context, int(d[7:]), 1, du)
    elif d.startswith("order_wallet_"):
        pid2 = int(d[13:])
        p2 = db.get_product(pid2)
        if _auto_out_of_stock(p2):
            await q.answer("Currently out of stock.", show_alert=True)
            return
        nav_push(context, d); await _qty_select(q, context, pid2, du, "wallet")
    elif d.startswith("qty_wallet_"):
        parts = d.split("_"); await _confirm_order(q, context, int(parts[2]), int(parts[3]), du, "wallet")
    elif d.startswith("confirm_wallet_"):
        parts = d.split("_"); await _execute_purchase_wallet(q, context, int(parts[2]), int(parts[3]), du)
    elif d.startswith("order_paynow_"):
        # Pay-now removed — redirect to wallet top-up
        await q.answer("Please top up your wallet first, then order.", show_alert=True)
    elif d.startswith("qty_paynow_"):
        await q.answer("Please use wallet to order.", show_alert=True)
    elif d.startswith("confirm_paynow_"):
        parts = d.split("_"); await _start_direct_pay(q, context, int(parts[2]), int(parts[3]), du)
    elif d.startswith("customqty_wallet_"):
        pid2 = int(d[17:])
        context.user_data["custom_qty_pid"]  = pid2
        context.user_data["custom_qty_mode"] = "wallet"
        p   = db.get_product(pid2)
        bal = _get_bal(du["user_id"])
        max_can = bal // p["price"] if p["price"] > 0 else 999
        stock_count = sm.get_stock_count(p.get("stock_file","")) if p.get("stock_file") else "N/A"
        await q.edit_message_text(
            f"✏️ ENTER QUANTITY\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"{p['emoji']} {p['name']}\n"
            f"💰 Price: {fmt_price(p['price'])} each\n"
            f"💳 Your Balance: {fmt_bal(bal)}\n"
            f"📦 Max you can buy: {max_can}x\n"
            f"🗃️ In Stock: {stock_count}\n\n"
            f"Type a number and send:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("1",  callback_data=f"qty_wallet_{pid2}_1"),
                 InlineKeyboardButton("2",  callback_data=f"qty_wallet_{pid2}_2"),
                 InlineKeyboardButton("5",  callback_data=f"qty_wallet_{pid2}_5")],
                [InlineKeyboardButton("10", callback_data=f"qty_wallet_{pid2}_10"),
                 InlineKeyboardButton("20", callback_data=f"qty_wallet_{pid2}_20"),
                 InlineKeyboardButton("50", callback_data=f"qty_wallet_{pid2}_50")],
                [InlineKeyboardButton("◀️ Back",  callback_data=f"order_wallet_{pid2}"),
                 InlineKeyboardButton("❌ Cancel", callback_data="cancel_buy")]]))
    elif d.startswith("customqty_paynow_"):
        context.user_data["custom_qty_pid"] = int(d[17:]); context.user_data["custom_qty_mode"] = "paynow"
        p = db.get_product(int(d[17:]))
        await q.edit_message_text(
            f"✏️ CUSTOM QUANTITY\n\n{p['emoji']} {p['name']}\n💰 {fmt_price(p['price'])} each\n\nType the quantity (e.g. 3):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="goto_shop")]]))
    elif d == "cancel_buy":
        await q.edit_message_text("❌ Order cancelled.\n\nWhat would you like to do next?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Continue Shopping", callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Main Menu",         callback_data="user_home")]]))
    elif d.startswith("reorder_"):
        await _product_detail(q, context, int(d[8:]), du)
    elif d == "pay_topup_menu":
        await pay_mod.show_topup_amounts(q, context, is_callback=True)
    elif d.startswith("pay_topup_amt_"):
        credits = int(d[14:]); display = pay_mod._amount_display(credits)
        await pay_mod.show_payment_methods(q, context, credits, display, purpose="wallet")
    elif d == "pay_topup_custom":
        context.user_data["pay_step"] = "custom_topup_amount"
        await q.edit_message_text(
            f"✏️ CUSTOM TOP UP\n\nEnter credits to add:\n📌 1 credit = ₹1\n\nType a number (e.g. 500):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="pay_topup_menu")]]))
    elif d.startswith("pay_method_"):
        _parts = d[len("pay_method_"):].split("_")
        mid = int(_parts[0]); pm = db.get_payment_method(mid)
        if len(_parts) >= 5:
            # Amount carried in the button — robust against stale/cleared session state
            credits    = int(_parts[1])
            purpose    = "wallet" if _parts[2] == "w" else "product"
            product_id = int(_parts[3]) or None
            qty        = int(_parts[4])
            context.user_data["pay_credits"]    = credits
            context.user_data["pay_purpose"]    = purpose
            context.user_data["pay_product_id"] = product_id
            context.user_data["pay_qty"]        = qty
            context.user_data["pay_display"]    = context.user_data.get("pay_display") or pay_mod._amount_display(credits)
        else:
            credits    = context.user_data.get("pay_credits", 0)
            purpose    = context.user_data.get("pay_purpose", "wallet")
            product_id = context.user_data.get("pay_product_id")
            qty        = context.user_data.get("pay_qty", 1)
        display = context.user_data.get("pay_display", fmt_price(credits))
        if not credits or credits <= 0:
            await q.edit_message_text(
                "⚠️ This payment session expired.\nPlease start your deposit again.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💳 Deposit", callback_data="pay_topup_menu")],
                    [InlineKeyboardButton("🏠 Home",    callback_data="user_home")]]))
            return
        if pm and pm.get("method_type") in ("upi_id", "upi_qr"):
            await upi_mod.start_upi_payment(q, context, mid, credits, display, purpose, product_id, qty)
        elif pm and pm.get("method_type") == "paypal":
            await pp_mod.start_paypal_payment(q, context, mid, credits, display, purpose, product_id, qty)
        else:
            await pay_mod.show_payment_details(q, context, mid)
    elif d == "upi_paid":   await upi_mod.handle_upi_paid_button(q, context)
    elif d == "pay_verify_now": await pay_mod.handle_verify_now(q, context)
    elif d == "upi_cancel": await upi_mod.handle_upi_cancel(q, context)
    elif d == "pp_paid":    await pp_mod.handle_paypal_paid(q, context)
    elif d == "pp_cancel":  await pp_mod.handle_paypal_cancel(q, context)
    elif d == "pay_cancel":
        pay_mod._clear_pay_state(context)
        db.release_pay_amount(uid)
        await q.edit_message_text("❌ Payment cancelled.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Try Another Method", callback_data="pay_change_method")],
                [InlineKeyboardButton("🛒 Shop",               callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Home",               callback_data="user_home")]]))
    elif d == "pay_change_method":
        credits = context.user_data.get("pay_credits", 0); display = context.user_data.get("pay_display", fmt_price(credits))
        purpose = context.user_data.get("pay_purpose", "wallet"); product_id = context.user_data.get("pay_product_id"); qty = context.user_data.get("pay_qty", 1)
        context.user_data.pop("pay_method_id", None); context.user_data.pop("pay_step", None); context.user_data.pop("pay_txn_id", None)
        db.release_pay_amount(uid)
        await pay_mod.show_payment_methods(q, context, credits, display, purpose, product_id, qty)
    elif d.startswith("trackorder_"):
        nav_push(context, d); await _order_detail(q, int(d[11:]), du)
    elif d.startswith("cancelorder_"):  await _cancel_confirm(q, int(d[12:]), du)
    elif d.startswith("confirmcancel_"):await _do_cancel(q, context, int(d[14:]), du)
    elif d == "user_balance":
        bal = fmt_bal(_get_bal(uid)); prs = db.get_user_payment_requests(uid, limit=3)
        pending_pays = [p for p in prs if p["status"] == "pending"]
        pending_txt = f"\n⏳ {len(pending_pays)} payment(s) awaiting approval" if pending_pays else ""
        await q.edit_message_text(
            f"💰 MY WALLET\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 Balance: {bal}{pending_txt}\n\n📌 1 credit = ₹1\n\nTap Top Up to add money:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Top Up Wallet",   callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🎟️ Redeem Voucher", callback_data="user_redeem_voucher")],
                [InlineKeyboardButton("📋 Payment History", callback_data="user_pay_history")],
                [InlineKeyboardButton("🛒 Shop Now",        callback_data="goto_shop")],
                [InlineKeyboardButton("◀️ Back",            callback_data="nav_back"),
                 InlineKeyboardButton("🏠 Home",            callback_data="user_home")]]))
    elif d == "user_orders":   await _orders_inline(q, du)
    elif d == "user_track":    await _track_inline(q, du)
    elif d == "user_recharge":
        bal = fmt_bal(_get_bal(uid))
        await q.edit_message_text(
            f"🔋 RECHARGE WALLET\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 Balance: {bal}\n📌 1 credit = ₹1\n\nChoose:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Pay & Top Up",   callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🎟️ Redeem Voucher",callback_data="user_redeem_voucher")],
                [InlineKeyboardButton(f"📞 Contact Admin", url=f"https://t.me/{ADMIN_CONTACT}")],
                [InlineKeyboardButton("🏠 Home",           callback_data="user_home")]]))
    elif d == "user_redeem_voucher":
        context.user_data["waiting_voucher"] = True
        await q.edit_message_text(
            "🎟️ REDEEM VOUCHER\n\nPaste your voucher code below:\n(e.g. CR500ABCDEFGHIJK)\n\n📌 Just type or paste the code:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back",   callback_data="nav_back")],
                [InlineKeyboardButton("❌ Cancel", callback_data="user_home")]]))
    elif (not REFER_ENABLED) and d in ("user_refer", "user_my_referrals", "user_ref_withdraw"):
        await q.answer("🔒 Refer & Earn is currently unavailable.", show_alert=True)
    elif d == "user_refer":
        await _refer_page(q, uid)
    elif d == "user_my_referrals":
        await _my_referrals_page(q, uid)
    elif d == "user_ref_withdraw":
        await _ref_withdraw_page(q, uid, context)
    elif d == "user_help":
        methods = db.get_payment_methods(active_only=True)
        pay_list = " | ".join([m['display_name'] for m in methods]) if methods else "Contact admin"
        await q.edit_message_text(
            f"ℹ️ HELP & GUIDE\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📌 HOW TO ORDER:\n1️⃣ Top up wallet → /recharge\n2️⃣ Browse shop → /shop\n3️⃣ Tap product → confirm → done!\n⚡ Auto products deliver instantly!\n\n"
            f"📋 COMMANDS:\n🏠 /start — Main menu\n🛒 /shop — Browse products\n💰 /balance — Wallet\n🔋 /recharge — Top up\n📦 /track — Active orders\n📋 /myorders — Order history\n\n"
            f"💳 PAYMENT:\n{pay_list}\n\n📌 1 credit = ₹1",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💬 Chat Support",              callback_data="userchat_menu")],
                [InlineKeyboardButton(f"📞 Admin (@{ADMIN_CONTACT})", url=f"https://t.me/{ADMIN_CONTACT}")],
                [InlineKeyboardButton("🛒 Shop Now",                  callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Home",                      callback_data="user_home")]]))
    elif d == "user_search_product":
        context.user_data["searching_product"] = True
        await q.edit_message_text(
            "🔍 SEARCH PRODUCTS\n\nType the product name:\n(e.g. ChatGPT, Netflix, Canva)\n\n📌 Send keyword below:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="goto_shop")]]))
    elif d == "user_request_product":
        context.user_data["requesting_product"] = True
        await q.edit_message_text(
            "📝 REQUEST A PRODUCT\n\nTell us what you're looking for!\nWe'll try to add it to our store.\n\n📌 Describe the product:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="user_home")]]))
    elif d == "ai_menu":
        await q.edit_message_text(
            "🤖 AI Assistant\n\nHow can I help you?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💬 Ask Support", callback_data="ai_ask_support")],
                [InlineKeyboardButton("🔎 Find a Product", callback_data="ai_find_product")],
                [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
    elif d == "ai_ask_support":
        context.user_data["ai_support_q"] = True
        await q.edit_message_text(
            "💬 Ask Support\n\nType your question below (plans, activation, payment help…):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="ai_menu")]]))
    elif d == "ai_find_product":
        context.user_data["ai_find_q"] = True
        await q.edit_message_text(
            "🔎 Find a Product\n\nDescribe what you need\n(e.g. 'cheap AI writing tool', '4K streaming'):",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="ai_menu")]]))
    elif d.startswith("ai_guide_"):
        p = db.get_product(int(d[9:]))
        if not p: await q.edit_message_text("Product not found."); return
        await q.edit_message_text("🤖 Thinking…")
        ans = await ai_client.activation_guide(p)
        await q.edit_message_text("📖 How to use " + str(p.get("emoji","")) + " " + p["name"] + "\n\n" + (ans or "Couldn't generate a guide right now — please try again later."),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Buy " + p["name"][:24] + " — " + fmt_inr(p["price"]), callback_data="buy_" + str(p["id"]))],
                [InlineKeyboardButton("⬅️ Back", callback_data="nav_back")]]))
    elif d.startswith("ai_upsell_"):
        p = db.get_product(int(d[10:]))
        if not p: await q.edit_message_text("Product not found."); return
        await q.edit_message_text("🤖 Thinking…")
        ans = await ai_client.upsell(p, db.get_products())
        await q.edit_message_text("✨ You may also like:\n\n" + (ans or "No suggestions right now."),
            reply_markup=InlineKeyboardMarkup(_ai_buy_buttons(ans, exclude_pid=p["id"]) +
                [[InlineKeyboardButton("⬅️ Back", callback_data="buy_" + str(p["id"]))]]))
    elif d == "user_blogs":   await _blogs(q)
    elif d == "user_home":
        _clear_user_state(context)
        await q.edit_message_text(_welcome_card(await _botname(context), q.from_user.first_name, uid),
                                  parse_mode="HTML", reply_markup=_home_inline(uid), disable_web_page_preview=True)
    elif d == "user_account": await _account(q, context, uid, du)
    elif d == "community_home": await _community(q)
    elif d == "notif_menu":    await _notif_menu(q, uid)
    elif d == "notif_toggle":  await _notif_toggle(q, uid)
    elif d == "devapi_menu":   await _devapi(q)
    elif d == "withdraw_menu": await _withdraw(q)
    elif d == "user_pay_history": await _pay_history(q, uid)
    elif d == "userchat_menu": await _chat_menu(q, du)
    elif d == "userchat_general":
        context.user_data["user_chat_type"] = "general"; await _start_chat(q, context, uid, "General question")
    elif d.startswith("userchat_order_"):
        oid = int(d[15:]); o = db.get_order(oid)
        topic = f"Order #{oid} — {o['product_name']}" if o else "Order inquiry"
        await _start_chat(q, context, uid, topic)
    elif d == "open_reseller":
        if db.is_approved_reseller(uid):
            await q.edit_message_text("🤝 RESELLER PANEL\n\nUse /reseller to open your panel.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        else:
            await q.edit_message_text("❌ You are not an approved reseller yet.")
    elif d == "apply_reseller": await _show_reseller_apply(q, uid)
    elif d == "reseller_status":
        await q.edit_message_text(f"⏳ RESELLER APPLICATION PENDING\n\nUnder review. Contact: @{ADMIN_CONTACT}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
    elif d == "confirm_reseller_apply": await _do_reseller_apply(q, context, uid)


async def _community(q):
    chans = db.get_force_channels(active_only=True)
    rows = []
    for ch in chans:
        if ch.get("invite_link"):
            rows.append([InlineKeyboardButton("\U0001f4e2 " + (ch["title"] or "Channel"), url=ch["invite_link"])])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="user_home")])
    if chans:
        txt = "\U0001f465 <b>Community &amp; Proofs</b>\n\nJoin our official channels and groups below:"
    else:
        txt = "\U0001f465 <b>Community &amp; Proofs</b>\n\nNo channels added yet — check back soon!"
    await q.edit_message_text(txt, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows), disable_web_page_preview=True)


async def _nav_to(q, context, target: str, uid: int, du: dict):
    if not target or target.startswith("goto_shop"): await _brand_grid(q, du)
    elif target == "msgroup": await _ms_grid(q, du)
    elif target == "coming_soon": await _coming_soon(q, du)
    elif target == "shop_auto_delivery": await _auto_delivery_page(q, du)
    elif target == "shop_manual_delivery": await _manual_delivery_page(q, du)
    elif target.startswith("brand_"): await _brand_variants(q, context, du, target[6:])
    elif target.startswith("cat_"): await _cat(q, target[4:], du)
    elif target.startswith("buy_"): await _product_detail(q, context, int(target[4:]), du)
    elif target == "shop_all_products": await _all_products_page(q, du)
    elif target == "user_orders": await _orders_inline(q, du)
    elif target.startswith("trackorder_"): await _order_detail(q, int(target[11:]), du)
    else:
        bal = fmt_bal(_get_bal(uid))
        await q.edit_message_text(f"🏠 MAIN MENU\n\n💰 Balance: {bal}", reply_markup=_home_inline(uid))


# ── Phase 2: flat paginated product list with live stock ──
SHOP_PAGE_SIZE = 10
_CAT_ICONS = {
    "design": "🎨", "creative": "🎨", "productivity": "⚡", "learning": "📚",
    "education": "📚", "automation": "🧩", "dev": "🛠", "developer": "🛠",
    "entertainment": "🎬", "streaming": "🎬", "music": "🎵", "cloud": "🗂",
    "storage": "🗂", "security": "🔐", "business": "💼", "ai": "🤖", "other": "🛍",
}
def _picon(p):
    return (p.get("emoji") or "").strip() or _CAT_ICONS.get(p.get("category", "other"), "🛒")

def _price2(inr):
    return fmt_inr(inr) + " · ~" + ("%.2f" % inr_to_usd(inr)) + " USDT"

def _auto_out_of_stock(p):
    stock = product_stock(p)
    return stock is not None and stock <= 0

def _shop_list_page(du, page=0):
    prods = db.get_products()
    total = len(prods)
    if not prods:
        return ("🛍 <b>Shop</b>\n\nNo products available yet. Please check back soon!",
                InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="user_home")]]))
    pages = (total + SHOP_PAGE_SIZE - 1) // SHOP_PAGE_SIZE
    page = max(0, min(page, pages - 1))
    chunk = prods[page * SHOP_PAGE_SIZE:(page + 1) * SHOP_PAGE_SIZE]
    text = ("🛍 <b>Choose Your Product</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            + str(total) + " item(s) available. Tap any product to see details &amp; buy.\n"
            "<i>Numbers in parentheses show the live stock count.</i>")
    if pages > 1:
        text += "\n\n📄 Page " + str(page + 1) + " / " + str(pages)
    kb = []
    for p in chunk:
        if p["delivery_type"] == "auto":
            badge = "(" + str(sm.get_stock_count(p.get("stock_file") or "")) + ")"
        else:
            badge = "📋"
        kb.append([buildProductButton(p, include_price=False)])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data="shop_page_" + str(page - 1)))
    nav.append(InlineKeyboardButton("🔄 Refresh", callback_data="shop_refresh_" + str(page)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("➡️ Next", callback_data="shop_page_" + str(page + 1)))
    kb.append(nav)
    kb.append([InlineKeyboardButton("📂 Categories", callback_data="shop_cats"),
               InlineKeyboardButton("🏠 Main Menu", callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

async def _shop_list(q, du, page=0, refresh=False):
    if refresh:
        try: db.get_products(force=True)
        except Exception: pass
        try: await q.answer("🔄 Refreshed")
        except Exception: pass
    text, kb = _shop_list_page(du, page)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass


# ── Brand-grouped shop: Available Products → brand → variants ──
# brand_of() lives in product_visuals (single source of truth); keep the old name.
_brand_of = brand_of

# MS_BRAND_KEYS is imported from product_visuals (single source of truth); it
# collapses the Microsoft family under one "Microsoft Products" button below.

def _in_stock(p):
    """Manual products are always available; auto products need stock > 0.
    Out-of-stock auto products are hidden from the brand grid — they appear in
    the Coming Soon section instead."""
    st = product_stock(p)
    return st is None or st > 0

def _grouped_brands(only_keys=None):
    """{key: {'label','products'}} of active, in-stock products (out-of-stock items
    live in Coming Soon), optionally limited to a key set."""
    groups = {}
    for p in (x for x in db.get_products() if x.get("active", 1)):
        if not _in_stock(p):
            continue
        key, label = _brand_of(p["name"])
        if only_keys is not None and key not in only_keys:
            continue
        groups.setdefault(key, {"label": label, "products": []})["products"].append(p)
    return groups

def _brand_button(key, g):
    """One brand button — custom-emoji logo icon if set, else a unicode-emoji prefix."""
    n = len(g["products"])
    logo_id, emoji = getBrandIconByKey(key, g["products"][0])
    if logo_id:
        return InlineKeyboardButton("%s (%d)" % (g["label"], n), callback_data="brand_" + key,
                                    api_kwargs={"icon_custom_emoji_id": logo_id})
    return InlineKeyboardButton("%s %s (%d)" % (emoji, g["label"], n), callback_data="brand_" + key)

def _grid_rows(groups):
    """Brand buttons, 2 per row, sorted by label."""
    kb, row = [], []
    for key, g in sorted(groups.items(), key=lambda kv: kv[1]["label"].lower()):
        row.append(_brand_button(key, g))
        if len(row) == 2:
            kb.append(row); row = []
    if row:
        kb.append(row)
    return kb

def _brand_grid_page(du):
    groups = _grouped_brands()
    if not groups:
        return ("🛍 <b>Available Products</b>\n\nNo products yet — please check back soon!",
                InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main menu", callback_data="user_home")]]))
    text = ("🛍 <b>Available Products</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Tap a brand to see all its plans &amp; live stock.")
    kb = []
    # Collapse the Microsoft family into one parent button (only when 2+ MS brands exist)
    ms_keys = [k for k in groups if k in MS_BRAND_KEYS]
    if len(ms_keys) >= 2:
        ms_count = sum(len(groups[k]["products"]) for k in ms_keys)
        try:
            ms_logo = db.get_brand_logos().get("microsoft")
        except Exception:
            ms_logo = None
        if ms_logo:
            kb.append([InlineKeyboardButton("Microsoft Products (%d) ➜" % ms_count,
                                            callback_data="msgroup",
                                            api_kwargs={"icon_custom_emoji_id": ms_logo})])
        else:
            kb.append([InlineKeyboardButton("🪟 Microsoft Products (%d) ➜" % ms_count, callback_data="msgroup")])
        for k in ms_keys:
            groups.pop(k, None)
    kb += _grid_rows(groups)
    kb.append([InlineKeyboardButton("⚡ Auto Delivery", callback_data="shop_auto_delivery"),
               InlineKeyboardButton("📋 Manual Delivery", callback_data="shop_manual_delivery")])
    kb.append([InlineKeyboardButton("🔍 Search product", callback_data="user_search_product"),
               InlineKeyboardButton("🔜 Coming Soon", callback_data="coming_soon")])
    kb.append([InlineKeyboardButton("🔄 To update", callback_data="goto_shop")])
    kb.append([InlineKeyboardButton("🏠 Main menu", callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

def _ms_grid_page(du):
    groups = _grouped_brands(only_keys=MS_BRAND_KEYS)
    if not groups:
        return _brand_grid_page(du)
    text = ("🪟 <b>Microsoft Products</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Tap a product to see all its plans &amp; live stock.")
    kb = _grid_rows(groups)
    kb.append([InlineKeyboardButton("🔍 Search product", callback_data="user_search_product")])
    kb.append([InlineKeyboardButton("◀️ All brands", callback_data="goto_shop"),
               InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

async def _brand_grid(q, du):
    text, kb = _brand_grid_page(du)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass

async def _ms_grid(q, du):
    text, kb = _ms_grid_page(du)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass

# ── Coming Soon: products that are temporarily out of stock ──
_COMING_PAGE = 30

def _out_of_stock_list():
    """Active auto-delivery products that are currently out of stock (0 left)."""
    return [p for p in db.get_products() if p.get("active", 1)
            and str(p.get("delivery_type")) == "auto" and (product_stock(p) or 0) <= 0]

def _coming_soon_page(du, page=0):
    out = _out_of_stock_list()
    if not out:
        return ("🔜 <b>Coming Soon</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "✅ Everything is in stock right now — nothing pending. Check back soon!",
                InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back to Shop", callback_data="goto_shop"),
                                       InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
    out.sort(key=lambda p: str(p.get("name") or "").lower())
    pages = (len(out) + _COMING_PAGE - 1) // _COMING_PAGE
    page = max(0, min(page, pages - 1))
    chunk = out[page * _COMING_PAGE:(page + 1) * _COMING_PAGE]
    text = ("🔜 <b>Coming Soon — Restocking</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "%d item(s) temporarily out of stock. Restocks happen often — tap one to view details." % len(out))
    if pages > 1:
        text += "\n\n<i>Page %d/%d</i>" % (page + 1, pages)
    kb = []
    for p in chunk:
        logo_id, brand_emoji = getBrandIconByKey(_brand_of(p["name"])[0], p)
        kb.append([buildProductButton(p, icon_custom_emoji_id=logo_id,
                                      emoji_override=(None if logo_id else brand_emoji))])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ Prev", callback_data="coming_p_%d" % (page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶️", callback_data="coming_p_%d" % (page + 1)))
    if nav:
        kb.append(nav)
    kb.append([InlineKeyboardButton("◀️ Back to Shop", callback_data="goto_shop"),
               InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

async def _coming_soon(q, du, page=0):
    text, kb = _coming_soon_page(du, page)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass

_BRAND_PAGE = 12

async def _brand_variants(q, context, du, key, page=0):
    prods = [p for p in db.get_products() if p.get("active", 1) and _in_stock(p) and _brand_of(p["name"])[0] == key]
    if not prods:
        await _brand_grid(q, du); return
    label = _brand_of(prods[0]["name"])[1]
    emoji = getProductEmoji(prods[0])
    def _vk(p):
        st = product_stock(p)
        return (st is not None and st <= 0, p.get("price", 0))   # in-stock first, then cheapest
    prods.sort(key=_vk)
    logo_id, brand_emoji = getBrandIconByKey(key, prods[0])
    head_emoji = brand_emoji or emoji
    try:
        context.user_data["cur_brand"] = key   # so the page buttons (bpage_N) know which brand
    except Exception:
        pass
    pages = (len(prods) + _BRAND_PAGE - 1) // _BRAND_PAGE
    page = max(0, min(page, pages - 1))
    chunk = prods[page * _BRAND_PAGE:(page + 1) * _BRAND_PAGE]
    text = ("%s <b>%s</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 <b>Choose a subscription you want to buy</b> 👇\n<i>📦 shows live stock — tap a plan to continue</i>"
            % (head_emoji, html.escape(label)))
    if pages > 1:
        text += "\n\n<i>Page %d/%d</i>" % (page + 1, pages)
    kb = [[buildProductButton(p, icon_custom_emoji_id=logo_id,
                              emoji_override=(None if logo_id else brand_emoji))] for p in chunk]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ Prev", callback_data="bpage_%d" % (page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶️", callback_data="bpage_%d" % (page + 1)))
    if nav:
        kb.append(nav)
    kb.append([InlineKeyboardButton("◀️ Back", callback_data="nav_back"),
               InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)
    except Exception:
        pass


async def _replace_menu(update, context, text, **kwargs):
    """Send a shop/menu message and delete the previously-sent one, so navigation
    menus don't pile up in the chat. Order / payment / announcement messages are
    sent elsewhere and never tracked here, so they stay."""
    old = context.user_data.get("menu_msg_id")
    if old:
        try:
            await context.bot.delete_message(update.effective_chat.id, old)
        except Exception:
            pass
    sent = await update.message.reply_text(text, **kwargs)
    try:
        context.user_data["menu_msg_id"] = sent.message_id
    except Exception:
        pass
    return sent

async def cmd_shop(update, context):
    du = _get_user_fast(update.effective_user.id, context)
    if not du: await update.message.reply_text("/start first."); return
    if du["banned"]: await update.message.reply_text(f"🚫 Banned. Contact: @{ADMIN_CONTACT}"); return
    if not du["approved"]: db.approve_user(update.effective_user.id); du = _refresh_user(update.effective_user.id, context)
    asyncio.create_task(_trydelete(update.message))
    nav_clear(context); nav_push(context, "goto_shop")   # the grid is the nav root
    text, kb = _brand_grid_page(du)
    await _replace_menu(update, context, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

def _build_shop_page(du):
    all_prods = db.get_products()
    cats = _get_categories()
    cats_with_prods = {}
    for cid in cats:
        cat_prods = [p for p in all_prods if p["category"] == cid]
        if cat_prods: cats_with_prods[cid] = cat_prods

    auto_count   = sum(1 for p in all_prods if p["delivery_type"] == "auto" and sm.get_stock_count(p.get("stock_file","")) > 0)
    manual_count = sum(1 for p in all_prods if p["delivery_type"] == "manual")

    bal  = fmt_bal(_get_bal(du["user_id"]))
    text = (f"SHOP - {BRAND_NAME} Store\n"
            f"Wallet: {bal}\n\n"
            f"Choose delivery type or browse by category:")
    kb = [
        [InlineKeyboardButton(f"⚡ Instant Delivery ({auto_count} in stock)",  callback_data="shop_auto_delivery")],
        [InlineKeyboardButton(f"📋 Manual Delivery ({manual_count} products)", callback_data="shop_manual_delivery")],
        [InlineKeyboardButton("──────────────────────", callback_data="noop")],
    ]
    for cid, prods in cats_with_prods.items():
        cat = cats.get(cid, {}); cnt = len(prods)
        em  = cat.get("emoji", "📦")
        nm  = cat.get("name", cid).replace(em + " ", "")
        kb.append([InlineKeyboardButton(f"{em} {nm} ({cnt})", callback_data=f"cat_{cid}")])
    if cats_with_prods:
        kb.append([InlineKeyboardButton("──────────────────────", callback_data="noop")])
    kb.append([InlineKeyboardButton("All Products",           callback_data="shop_all_products"),
               InlineKeyboardButton("Search",                 callback_data="user_search_product")])
    kb.append([InlineKeyboardButton("Wallet",                 callback_data="user_balance"),
               InlineKeyboardButton("Home",                   callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

# ── Auto / Manual delivery filtered lists (paginated — the catalog can be large) ──
_DELIVERY_PAGE = 20

def _delivery_products(kind):
    """Active products of one delivery type, sorted by category then name.
    Microsoft-family products are excluded — they have their own "Microsoft
    Products" button on the grid. 'auto' → in-stock only (out-of-stock auto live
    in Coming Soon); 'manual' → all active manual products."""
    out = []
    for p in db.get_products():
        if not p.get("active", 1):
            continue
        bkey = _brand_of(p["name"])[0]
        if bkey in MS_BRAND_KEYS or bkey == "microsoft":
            continue   # Microsoft family has its own "Microsoft Products" button
        is_auto = str(p.get("delivery_type")) == "auto"
        if kind == "auto":
            if is_auto and _in_stock(p):
                out.append(p)
        elif not is_auto:
            out.append(p)
    out.sort(key=lambda p: (str(p.get("category") or "other").lower(), str(p.get("name") or "").lower()))
    return out

def _delivery_page(du, kind, page=0):
    prods = _delivery_products(kind)
    if kind == "auto":
        title, sub, pref = "⚡ <b>Auto Delivery</b>", "Keys delivered automatically the moment you pay.", "autop_"
    else:
        title, sub, pref = "📋 <b>Manual Delivery</b>", "Delivered by our team, usually within 24h of payment.", "manualp_"
    if not prods:
        return (title + "\n━━━━━━━━━━━━━━━━━━━━━━\n\nNothing here right now — please check back soon!",
                InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back to Shop", callback_data="goto_shop"),
                                       InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
    pages = (len(prods) + _DELIVERY_PAGE - 1) // _DELIVERY_PAGE
    page = max(0, min(page, pages - 1))
    chunk = prods[page * _DELIVERY_PAGE:(page + 1) * _DELIVERY_PAGE]
    text = "%s\n━━━━━━━━━━━━━━━━━━━━━━\n\n%s\n\n%d product(s) — tap one to view &amp; buy." % (title, sub, len(prods))
    if pages > 1:
        text += "\n\n<i>Page %d/%d</i>" % (page + 1, pages)
    kb = []
    for p in chunk:
        logo_id, brand_emoji = getBrandIconByKey(_brand_of(p["name"])[0], p)
        kb.append([buildProductButton(p, icon_custom_emoji_id=logo_id,
                                      emoji_override=(None if logo_id else brand_emoji))])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ Prev", callback_data=pref + str(page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ▶️", callback_data=pref + str(page + 1)))
    if nav:
        kb.append(nav)
    kb.append([InlineKeyboardButton("◀️ Back to Shop", callback_data="goto_shop"),
               InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    return text, InlineKeyboardMarkup(kb)

async def _auto_delivery_page(q, du, page=0):
    """All in-stock auto-delivery products (paginated)."""
    text, kb = _delivery_page(du, "auto", page)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass

async def _manual_delivery_page(q, du, page=0):
    """All manual-delivery products (paginated)."""
    text, kb = _delivery_page(du, "manual", page)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass


async def _cats(q, du):
    text, kb = _build_shop_page(du)
    await q.edit_message_text(text, reply_markup=kb)

async def _all_products_page(q, du):
    all_prods = db.get_products()
    if not all_prods:
        await q.edit_message_text("❌ No products available yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Shop", callback_data="goto_shop")]])); return
    bal  = _get_bal(du["user_id"])
    text = (f"📦 ALL PRODUCTS\n━━━━━━━━━━━━━━━━━━━━━━\n💰 Balance: {fmt_bal(bal)}\n\n"
            f"Tap any product to view & order:\n✅ = In stock  ⚠️ = Out of stock  📋 = Manual")
    kb = []
    for cid, cat in CATEGORIES.items():
        cat_prods = [p for p in all_prods if p["category"] == cid]
        if not cat_prods: continue
        kb.append([InlineKeyboardButton(f"━━ {cat['emoji']} {cat['name'].replace(cat['emoji']+' ','')} ━━", callback_data="noop")])
        for p in cat_prods:
            stk = ""
            if p["delivery_type"] == "auto": stk = " ✅" if sm.get_stock_count(p.get("stock_file")) > 0 else " ⚠️"
            else: stk = " 📋"
            kb.append([buildProductButton(p)])
    kb.append([InlineKeyboardButton("──────────────────────", callback_data="noop")])
    kb.append([InlineKeyboardButton("◀️ Categories", callback_data="goto_shop"),
               InlineKeyboardButton("🔍 Search",     callback_data="user_search_product")])
    kb.append([InlineKeyboardButton("🏠 Main Menu",  callback_data="user_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _cat(q, cat_id, du):
    prods = db.get_products_by_category(cat_id)
    cat   = CATEGORIES.get(cat_id, {}); cat_name = cat.get("name", cat_id)
    if not prods:
        await q.edit_message_text(f"{cat_name}\n\nNo products in this category yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Shop", callback_data="goto_shop")]])); return
    bal  = _get_bal(du["user_id"])
    text = (f"{cat_name}\n━━━━━━━━━━━━━━━━━━━━━━\n💰 Wallet: {fmt_bal(bal)}\n\n"
            f"Tap a product to order:\n✅ = In stock  ⚠️ = Out  📋 = Manual delivery\n")
    kb = []
    for p in prods:
        stk = ""
        if p["delivery_type"] == "auto": cnt = sm.get_stock_count(p.get("stock_file")); stk = " ✅" if cnt > 0 else " ⚠️"
        else: stk = " 📋"
        kb.append([buildProductButton(p)])
    kb.append([InlineKeyboardButton("──────────────────────", callback_data="noop")])
    kb.append([InlineKeyboardButton("📦 All Products",   callback_data="shop_all_products")])
    kb.append([InlineKeyboardButton("◀️ Categories",     callback_data="goto_shop"),
               InlineKeyboardButton("🏠 Home",           callback_data="user_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _send_deep_link_product(message, context, pid, du):
    p = db.get_product(pid)
    if not p:
        await message.reply_text("Product is not available right now.", reply_markup=get_kb(du["user_id"]))
        return
    bal = _get_bal(du["user_id"])
    stock = product_stock(p)
    caption = formatProductCard(p, balance_text=fmt_bal(bal), price_text=_price2(p["price"]))
    kb = []
    if stock is not None and stock <= 0:
        kb.append([InlineKeyboardButton("Out of Stock - Check Again Later", callback_data="noop")])
    elif bal >= p["price"]:
        kb.append([InlineKeyboardButton("Buy Now", callback_data="order_wallet_" + str(pid))])
    else:
        kb.append([InlineKeyboardButton("Add Funds (need " + fmt_inr(p["price"] - bal) + " more)", callback_data="pay_topup_menu")])
    if p.get("activation_guide"):
        kb.append([InlineKeyboardButton("Reference", url=p["activation_guide"])])
    kb.append([InlineKeyboardButton("Back to Products", callback_data="goto_shop"),
               InlineKeyboardButton("Home", callback_data="user_home")])
    if p.get("image_file") and os.path.exists(p["image_file"]):
        try:
            with open(p["image_file"], "rb") as img:
                await message.reply_photo(img, caption=caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
            return
        except Exception:
            pass
    await message.reply_text(caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)


async def _product_detail(q, context, pid, du):
    p = db.get_product(pid)
    if not p:
        await q.edit_message_text("❌ Product not found.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back to Products", callback_data="goto_shop")]])); return
    bal  = _get_bal(du["user_id"])
    auto = p["delivery_type"] == "auto"
    stk  = sm.get_stock_count(p.get("stock_file") or "") if auto else None
    if not auto:
        stock_line = "📦 Stock: 📋 Made to order (manual)"
    elif stk and stk > 0:
        stock_line = "📦 Stock: ✅ " + str(stk) + " available"
    else:
        stock_line = "📦 Stock: ❌ Out of Stock"
    lines = ["🛒 <b>" + html.escape(_picon(p) + " " + p["name"]) + "</b>",
             "━━━━━━━━━━━━━━━━━━━━━━",
             "",
             stock_line,
             "💰 Price: <b>" + _price2(p["price"]) + "</b>",
             "💳 Your Balance: " + fmt_bal(bal)]
    if p.get("validity"):
        lines.append("⏳ Validity: " + html.escape(str(p["validity"])))
    if p.get("warranty"):
        lines.append("🛡 Warranty: " + html.escape(str(p["warranty"])))
    lines.append("⚡ Delivery: " + ("Instant (auto)" if auto else "Manual (within 24h)"))
    cat_id = p.get("category", "other")
    cat_nm = _get_categories().get(cat_id, {}).get("name", cat_id)
    lines.append("📂 Category: " + html.escape(str(cat_nm)))
    desc = p.get("short_description") or p.get("description")
    if desc:
        lines += ["", "📝 " + html.escape(str(desc))]
    caption = formatProductCard(p, balance_text=fmt_bal(bal), price_text=_price2(p["price"]))
    kb = []
    if auto and (stk is None or stk <= 0):
        kb.append([InlineKeyboardButton("Out of Stock - Check Again Later", callback_data="noop")])
    elif bal >= p["price"]:
        kb.append([InlineKeyboardButton("✅ Buy Now", callback_data="buynow_" + str(pid))])
        kb.append([InlineKeyboardButton("🔢 Buy multiple", callback_data="order_wallet_" + str(pid))])
    else:
        kb.append([InlineKeyboardButton("💳 Add Funds (need " + fmt_inr(p["price"] - bal) + " more)", callback_data="pay_topup_menu")])
    if p.get("activation_guide"):
        kb.append([InlineKeyboardButton("📖 Activation Guide", url=p["activation_guide"])])
    if ai_client.is_enabled():
        kb.append([InlineKeyboardButton("🤖 How to Use", callback_data="ai_guide_" + str(pid)),
                   InlineKeyboardButton("✨ Similar", callback_data="ai_upsell_" + str(pid))])
    kb.append([InlineKeyboardButton("⬅️ Back", callback_data="nav_back"),
               InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    if p.get("image_file") and os.path.exists(p["image_file"]):
        try:
            await q.message.delete()
            await context.bot.send_photo(q.from_user.id, open(p["image_file"], "rb"),
                                         caption=caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
            return
        except Exception:
            pass
    try:
        await q.edit_message_text(caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)
    except Exception:
        await context.bot.send_message(q.from_user.id, caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))

async def _qty_select(q, context, pid, du, mode):
    p = db.get_product(pid)
    if not p: return
    stock = product_stock(p)
    if stock is not None and stock <= 0:
        await q.answer("Currently out of stock.", show_alert=True)
        return
    bal = _get_bal(du["user_id"]); max_total = bal // p["price"] if (p["price"] > 0 and mode == "wallet") else 999
    if stock is not None:
        max_total = min(max_total, stock)
    max_show = min(max_total, 10) if mode == "wallet" else min(stock or 10, 10)
    if mode == "wallet" and bal < p["price"]:
        await q.edit_message_text(
            f"❌ INSUFFICIENT BALANCE\n\n{p['emoji']} {p['name']}\nPrice: {fmt_price(p['price'])}\nYour Balance: {fmt_bal(bal)}\nShortfall: {fmt_price(p['price']-bal)}\n\nTop up or pay directly:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Top Up Wallet",    callback_data="pay_topup_menu")],

                [InlineKeyboardButton("◀️ Back",             callback_data=f"buy_{pid}")]
            ])); return
    icon = "💳" if mode == "wallet" else "💵"
    text = (f"📦 SELECT QUANTITY\n━━━━━━━━━━━━━━━━━━━━━━\n\n{p['emoji']} {p['name']}\n"
            f"💰 {fmt_price(p['price'])} each\n{icon} {'Wallet' if mode=='wallet' else 'Pay Now'}\n"
            f"{'💳 Available: '+fmt_bal(bal) if mode=='wallet' else '💵 You pay the exact total'}\n\nHow many?")
    kb = []; row = []
    for i in range(1, max_show + 1):
        row.append(InlineKeyboardButton(f"{i}x — {fmt_price(p['price']*i)}", callback_data=f"qty_{mode}_{pid}_{i}"))
        if len(row) == 2: kb.append(row); row = []
    if row: kb.append(row)
    if max_show < 10:
        kb.append([InlineKeyboardButton("✏️ Custom Quantity", callback_data=f"customqty_{mode}_{pid}")])
    kb.append([InlineKeyboardButton("◀️ Back", callback_data=f"buy_{pid}"),
               InlineKeyboardButton("❌ Cancel", callback_data="cancel_buy")])
    try: await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
    except: await context.bot.send_message(q.from_user.id, text, reply_markup=InlineKeyboardMarkup(kb))

async def _confirm_order(q, context, pid, qty, du, mode):
    p = db.get_product(pid)
    if not p: return
    stock = product_stock(p)
    if stock is not None and stock < qty:
        await q.answer("Only " + str(stock) + " in stock right now.", show_alert=True)
        return
    total = p["price"] * qty; bal = _get_bal(du["user_id"])
    if mode == "wallet" and bal < total:
        await q.edit_message_text(
            "⚠️ <b>Insufficient Balance</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💰 Total: " + _price2(total) + "\n"
            "💳 Your Balance: " + fmt_bal(bal) + "\n"
            "🔻 Need More: " + fmt_inr(total - bal) + "\n\n"
            "Please deposit funds to continue.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Deposit Now", callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🛒 Shop", callback_data="goto_shop"),
                 InlineKeyboardButton("🏠 Home", callback_data="user_home")]])); return
    icon = "💳" if mode == "wallet" else "💵"; pay_label = "Pay from Wallet" if mode == "wallet" else "Pay Now"
    after = f"\n💳 Balance After: {fmt_price(bal-total)}" if mode == "wallet" else ""
    text = ("🧾 <b>Order Confirmation</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "🛍 Product: " + html.escape(p["emoji"] + " " + p["name"]) + "\n"
            "📦 Quantity: " + str(qty) + "\n"
            "💰 Total: " + _price2(total) + "\n"
            "💳 " + ("Wallet Balance: " + fmt_bal(bal) if mode == "wallet" else "Payment: Pay Now") + "\n\n"
            "Confirm your purchase below.")
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton(f"✅ Confirm & {pay_label}", callback_data=f"confirm_{mode}_{pid}_{qty}")],
        [InlineKeyboardButton("◀️ Change Qty", callback_data=f"order_wallet_{pid}"),
         InlineKeyboardButton("❌ Cancel",     callback_data="cancel_buy")]]))

async def _execute_purchase_wallet(q, context, pid, qty, du):
    last_order_key = f"_last_order_{du['user_id']}"
    import time; now = time.time()
    if context.user_data.get(last_order_key, 0) > now - 3:
        await q.answer("⏳ Please wait a moment...", show_alert=True); return
    context.user_data[last_order_key] = now
    p = db.get_product(pid)
    if not p: return
    stock = product_stock(p)
    if stock is not None and stock < qty:
        await q.answer("Only " + str(stock) + " in stock right now.", show_alert=True)
        return
    total = p["price"] * qty; bal = _get_bal(du["user_id"])
    if bal < total:
        await q.edit_message_text("❌ Insufficient balance.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔋 Top Up", callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🛒 Shop", callback_data="goto_shop"),
                 InlineKeyboardButton("🏠 Home", callback_data="user_home")]])); return
    db.deduct_credits(du["user_id"], total, f"Order:{p['name']} x{qty}")
    delivered = 0; items = []
    if str(p.get("stock_file") or "").startswith("supplier:"):
        items = await asyncio.get_running_loop().run_in_executor(None, supplier_client.fulfill, p["stock_file"], qty); delivered = len(items)
    elif p["delivery_type"] == "auto" and p.get("stock_file"):
        items = sm.pop_stock_multi(p["stock_file"], qty); delivered = len(items)
    remaining = qty - delivered
    # Supplier-backed products can't be fulfilled later by an admin — if the provider was
    # out of stock, refund the undelivered part now instead of leaving the buyer stuck "pending".
    if str(p.get("stock_file") or "").startswith("supplier:") and delivered < qty:
        refund = p["price"] * remaining
        db.refund_credits(du["user_id"], refund, "Out of stock: %s x%d" % (p["name"], remaining))
        new_bal = fmt_bal(_get_bal(du["user_id"]))
        if delivered == 0:
            await q.edit_message_text(
                "😔 <b>%s</b> is temporarily out of stock.\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "💰 %s has been refunded to your wallet.\n💳 Balance: %s\n\nPlease try again later." % (
                    html.escape(p["emoji"] + " " + p["name"]), fmt_price(total), new_bal),
                parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🛒 Continue Shopping", callback_data="goto_shop")],
                    [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]), keep=True)
            return
        dtxt = "\n".join(items)
        oid = db.create_order(du["user_id"], pid, p["name"], p["price"] * delivered, qty, delivered, dtxt, "delivered")
        try: db.log_sale(pid, p["name"], du["user_id"], delivered, p["price"] * delivered, "auto")
        except: pass
        await q.edit_message_text(
            "✅ ORDER #%d — %d/%d DELIVERED\n━━━━━━━━━━━━━━━━━━━━━━\n\n%s %s × %d\n\n"
            "🔑 Your Keys:\n<code>%s</code>\n\n⚠️ %d were out of stock — %s refunded.\n"
            "💳 Balance: %s\n\n⚠️ Save these keys!" % (
                oid, delivered, qty, p["emoji"], html.escape(p["name"]), delivered, dtxt,
                remaining, fmt_price(refund), new_bal),
            parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Continue Shopping", callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]), keep=True)
        return
    if delivered == qty and delivered > 0:
        dtxt = "\n".join(items); oid = db.create_order(du["user_id"], pid, p["name"], total, qty, qty, dtxt, "delivered")
        # Trigger referral commission for auto-delivered orders
        buyer = db.get_user(du["user_id"])
        if REFER_ENABLED and buyer and buyer.get("referred_by"):
            commission = db.add_referral_commission(buyer["referred_by"], du["user_id"], oid, float(total))
            if commission > 0:
                try:
                    await context.bot.send_message(
                        buyer["referred_by"],
                        f"💰 *Referral Commission!*\n\n"
                        f"Your referred user placed an order!\n"
                        f"💰 You earned *₹{commission:.2f}* commission!\n\n"
                        f"Check: /start → 🎁 Refer & Earn",
                        parse_mode="Markdown")
                except: pass
        new_bal = fmt_bal(_get_bal(du["user_id"]))
        text = (f"✅ ORDER #{oid} DELIVERED INSTANTLY!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"{p['emoji']} {p['name']} × {qty}\n\n"
                f"🔑 Your Keys / Credentials:\n<code>{dtxt}</code>\n\n"
                f"💰 Remaining Balance: {new_bal}\n\n"
                f"⚠️ Save these keys! Support: @{ADMIN_CONTACT}")
        # Log sale
        try: db.log_sale(pid, p["name"], du["user_id"], qty, total, "auto")
        except: pass
        kb = [[InlineKeyboardButton("🔄 Order Again",       callback_data=f"reorder_{pid}")],
              [InlineKeyboardButton("🛒 Continue Shopping", callback_data="goto_shop")],
              [InlineKeyboardButton("📋 My Orders",         callback_data="user_orders"),
               InlineKeyboardButton("🏠 Home",              callback_data="user_home")]]
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), keep=True)
    elif delivered > 0:
        dtxt = "\n".join(items); oid = db.create_order(du["user_id"], pid, p["name"], total, qty, delivered, dtxt, "pending")
        text = (f"📦 ORDER #{oid} — PARTIAL\n✅ {delivered}/{qty} delivered\n⏳ {remaining} pending\n\n"
                f"🔑 Delivered:\n<code>{dtxt}</code>\n\nRest: 10min–24hrs")
        kb = [[InlineKeyboardButton("📦 Track", callback_data=f"trackorder_{oid}")],
              [InlineKeyboardButton("💬 Support", callback_data=f"userchat_order_{oid}")],
              [InlineKeyboardButton("🛒 More", callback_data="goto_shop")]]
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb), keep=True)
    else:
        oid = db.create_order(du["user_id"], pid, p["name"], total, qty, 0, None, "pending")
        text = (f"✅ ORDER #{oid} PLACED!\n━━━━━━━━━━━━━━━━━━━━━━\n\n{p['emoji']} {p['name']} × {qty}\n"
                f"💰 Paid: {fmt_price(total)}\n\n👨‍💼 Admin notified.\n⏱ Delivery: 10min–24hrs\n📌 You'll receive it here in this chat.")
        kb = [[InlineKeyboardButton("📦 Track Order",  callback_data=f"trackorder_{oid}")],
              [InlineKeyboardButton("❌ Cancel Order", callback_data=f"cancelorder_{oid}")],
              [InlineKeyboardButton("💬 Chat Admin",   callback_data=f"userchat_order_{oid}")],
              [InlineKeyboardButton("🛒 More",         callback_data="goto_shop"),
               InlineKeyboardButton("🏠 Home",        callback_data="user_home")]]
        await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), keep=True)
    await update_posts.sendUpdatePost(context.bot, "purchase", {
        "product": p, "product_name": p["name"], "qty": qty,
        "amount": total, "user_id": du["user_id"],
    })
    # Only notify admin if manual delivery needed (not for fully auto-delivered orders)
    if delivered < qty:
        for aid in ADMIN_IDS:
            try:
                if delivered == 0:
                    # Full manual delivery needed
                    note = "⚡ NO STOCK — Manual delivery required!"
                else:
                    # Partial — some keys missing
                    note = f"⚠️ Partial: {delivered}/{qty} delivered — {qty-delivered} need manual delivery"
                await context.bot.send_message(
                    aid,
                    f"🛒 ORDER #{oid} — ACTION NEEDED\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"👤 {q.from_user.first_name} (@{q.from_user.username or 'N/A'})\n"
                    f"📦 {p['emoji']} {p['name']} × {qty}\n"
                    f"💰 {fmt_price(total)} (Wallet)\n"
                    f"{note}\n\n"
                    f"/admin → Pending Orders")
            except: pass
    else:
        # Fully auto-delivered — just log silently, no admin action needed
        for aid in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    aid,
                    f"✅ AUTO-DELIVERED #{oid}\n"
                    f"👤 {q.from_user.first_name} | 📦 {p['emoji']} {p['name']} × {qty}\n"
                    f"💰 {fmt_price(total)} — Keys sent automatically")
            except: pass

async def _start_direct_pay(q, context, pid, qty, du):
    p = db.get_product(pid)
    if not p: return
    total = p["price"] * qty; display = f"{fmt_price(total)} for {p['emoji']} {p['name']} × {qty}"
    await pay_mod.show_payment_methods(q, context, total, display, purpose="product", product_id=pid, qty=qty)

async def cmd_track(update, context):
    du = db.get_user(update.effective_user.id)
    if not du: await update.message.reply_text("/start first."); return
    asyncio.create_task(_trydelete(update.message))
    await _do_track(update.message, du)

async def _do_track(msg, du):
    orders = [o for o in db.get_user_orders(du["user_id"]) if o["status"] in ("pending","processing")]
    if not orders:
        await msg.reply_text("📦 NO ACTIVE ORDERS\n\nNo pending orders. Ready to shop?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Shop", callback_data="goto_shop")],
                [InlineKeyboardButton("📋 All Orders", callback_data="user_orders")]])); return
    smap = {"pending":"⏳","processing":"🔄"}; text = "📦 ACTIVE ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\nTap to track:\n\n"; kb = []
    for o in orders:
        qi = f" × {o.get('quantity',1)}" if o.get("quantity",1) > 1 else ""; st = smap.get(o["status"],"⏳")
        text += f"{st} #{o['id']} — {o['product_name']}{qi}\n"
        kb.append([InlineKeyboardButton(f"{st} #{o['id']} — {o['product_name']}{qi}", callback_data=f"trackorder_{o['id']}")])
    kb.append([InlineKeyboardButton("📋 All Orders", callback_data="user_orders"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await msg.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _track_inline(q, du):
    orders = [o for o in db.get_user_orders(du["user_id"]) if o["status"] in ("pending","processing")]
    if not orders:
        await q.edit_message_text("📦 NO ACTIVE ORDERS\n\nNo pending orders.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Shop", callback_data="goto_shop")],
                [InlineKeyboardButton("📋 All Orders", callback_data="user_orders")],
                [InlineKeyboardButton("🏠 Home", callback_data="user_home")]])); return
    smap = {"pending":"⏳","processing":"🔄"}; text = "📦 ACTIVE ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for o in orders:
        qi = f" × {o.get('quantity',1)}" if o.get("quantity",1) > 1 else ""; st = smap.get(o["status"],"⏳")
        text += f"{st} #{o['id']} — {o['product_name']}{qi}\n"
        kb.append([InlineKeyboardButton(f"{st} #{o['id']} — {o['product_name']}{qi}", callback_data=f"trackorder_{o['id']}")])
    kb.append([InlineKeyboardButton("◀️ Back", callback_data="nav_back"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _order_detail(q, oid, du):
    o = db.get_order(oid)
    if not o or o["user_id"] != du["user_id"]: await q.edit_message_text("❌ Order not found."); return
    smap = {"pending":"⏳ Pending","processing":"🔄 Processing","delivered":"✅ Delivered","cancelled":"❌ Cancelled"}
    qty = o.get("quantity",1); dlv = o.get("delivered_qty",0)
    text = (f"📦 ORDER #{o['id']}\n━━━━━━━━━━━━━━━━━━━━━━\n\n📦 Product: {o['product_name']}\n"
            f"📊 Qty: {qty} | Delivered: {dlv}/{qty}\n💰 Paid: {fmt_price(o['credits_used'])}\n"
            f"📌 Status: {smap.get(o['status'],o['status'])}\n🕐 Ordered: {o['created_at']}\n")
    if o.get("delivery_time"): text += f"⏱ ETA: {o['delivery_time']}\n"
    if o.get("delivery_data"): text += f"\n🔑 Keys / Credentials:\n<code>{o['delivery_data']}</code>\n"
    text += f"\n📞 Support: @{ADMIN_CONTACT}"
    kb = []
    if o["status"] in ("pending","processing"):
        kb.append([InlineKeyboardButton("❌ Cancel Order",  callback_data=f"cancelorder_{oid}")])
        kb.append([InlineKeyboardButton("💬 Chat Support",  callback_data=f"userchat_order_{oid}")])
    kb += [[InlineKeyboardButton("🔄 Order Again",  callback_data=f"reorder_{o['product_id']}")],
           [InlineKeyboardButton("◀️ Back",          callback_data="nav_back"),
            InlineKeyboardButton("📋 All Orders",    callback_data="user_orders")],
           [InlineKeyboardButton("🏠 Home",          callback_data="user_home")]]
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))

async def _cancel_confirm(q, oid, du):
    o = db.get_order(oid)
    if not o or o["user_id"] != du["user_id"] or o["status"] not in ("pending","processing"):
        await q.edit_message_text("❌ Cannot cancel this order.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📋 Orders", callback_data="user_orders")]])); return
    await q.edit_message_text(
        f"⚠️ CANCEL ORDER #{oid}?\n\n📦 {o['product_name']}\n💰 {fmt_price(o['credits_used'])} refunded.\n\nAre you sure?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(f"📞 Contact Admin First", url=f"https://t.me/{ADMIN_CONTACT}")],
            [InlineKeyboardButton("⚠️ Yes, Cancel Order",   callback_data=f"confirmcancel_{oid}")],
            [InlineKeyboardButton("◀️ Keep Order",           callback_data=f"trackorder_{oid}")]]))

async def _do_cancel(q, context, oid, du):
    o = db.cancel_order(oid)
    if not o: await q.edit_message_text("❌ Cancellation failed. Contact admin."); return
    await q.edit_message_text(
        f"❌ ORDER #{oid} CANCELLED\n\n💰 {fmt_price(o['credits_used'])} refunded to your wallet.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💰 Check Balance", callback_data="user_balance")],
            [InlineKeyboardButton("🛒 Shop",          callback_data="goto_shop")],
            [InlineKeyboardButton("🏠 Home",          callback_data="user_home")]]))
    for aid in ADMIN_IDS:
        try: await context.bot.send_message(aid, f"❌ Order #{oid} cancelled\n{o['product_name']}\n{fmt_price(o['credits_used'])} refunded")
        except: pass

async def _orders_inline(q, du):
    orders = db.get_user_orders(du["user_id"])
    if not orders:
        await q.edit_message_text("📋 NO ORDERS YET\n\nYou haven't ordered anything yet.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Browse Shop", callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Home",        callback_data="user_home")]])); return
    smap = {"pending":"⏳","processing":"🔄","delivered":"✅","cancelled":"❌"}
    text = "📋 MY ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for o in orders[:20]:
        qi = f" × {o.get('quantity',1)}" if o.get("quantity",1) > 1 else ""; st = smap.get(o["status"],"❓")
        text += f"{st} #{o['id']} | {o['product_name']}{qi} | {fmt_price(o['credits_used'])}\n"
        kb.append([InlineKeyboardButton(f"{st} #{o['id']} — {o['product_name']}{qi}", callback_data=f"trackorder_{o['id']}")])
    kb.append([InlineKeyboardButton("📦 Track Active", callback_data="user_track")])
    kb.append([InlineKeyboardButton("◀️ Back", callback_data="nav_back"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def cmd_blogs(update, context):
    asyncio.create_task(_trydelete(update.message))
    blogs = db.get_blogs()
    if not blogs:
        await update.message.reply_text("📚 No guides available yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]])); return
    text = "📚 ACTIVATION GUIDES\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for b in blogs:
        if b.get("link"): kb.append([InlineKeyboardButton(f"📖 {b['title']}", url=b["link"])])
        elif b.get("content"): text += f"📖 {b['title']}\n{b['content'][:200]}\n\n"
    kb.append([InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _blogs(q):
    blogs = db.get_blogs()
    if not blogs:
        await q.edit_message_text("📚 No guides yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]])); return
    text = "📚 ACTIVATION GUIDES\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for b in blogs:
        if b.get("link"): kb.append([InlineKeyboardButton(f"📖 {b['title']}", url=b["link"])])
        elif b.get("content"): text += f"📖 {b['title']}\n{b['content'][:200]}\n\n"
    kb.append([InlineKeyboardButton("◀️ Back", callback_data="nav_back"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def _chat_menu(q, du):
    orders = [o for o in db.get_user_orders(du["user_id"]) if o["status"] in ("pending","processing")]
    kb = []
    if orders:
        kb.append([InlineKeyboardButton("─── About an Order ───", callback_data="noop")])
        for o in orders[:5]: kb.append([InlineKeyboardButton(f"📦 Order #{o['id']} — {o['product_name']}", callback_data=f"userchat_order_{o['id']}")])
    kb.append([InlineKeyboardButton("💬 General Question",           callback_data="userchat_general")])
    kb.append([InlineKeyboardButton(f"📞 @{ADMIN_CONTACT} (Direct)", url=f"https://t.me/{ADMIN_CONTACT}")])
    kb.append([InlineKeyboardButton("◀️ Back", callback_data="user_home")])
    await q.edit_message_text("💬 CHAT SUPPORT\n\nChoose a topic:\n(Admin will join shortly)", reply_markup=InlineKeyboardMarkup(kb))

async def _start_chat(q, context, uid, topic):
    rid = db.create_chat_request(uid, topic)
    await q.edit_message_text(
        f"💬 CHAT REQUEST #{rid} SENT!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📋 Topic: {topic}\n\n⏳ Waiting for admin...\n📌 Type your message now — it'll be sent once accepted.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="user_home")]]))
    for aid in ADMIN_IDS:
        try: await context.bot.send_message(aid, f"📩 CHAT REQUEST #{rid}\n👤 {q.from_user.first_name} (@{q.from_user.username or 'N/A'})\n📋 {topic}\n\n/admin → 📩 Chat Requests")
        except: pass
    for m in db.get_all_moderators():
        if "chat" in m.get("permissions",""):
            try: await context.bot.send_message(m["user_id"], f"📩 Chat #{rid} from {q.from_user.first_name}: {topic}")
            except: pass

async def cmd_balance(update, context):
    du = _get_user_fast(update.effective_user.id, context)
    if not du: await update.message.reply_text("/start first."); return
    asyncio.create_task(_trydelete(update.message))
    await clear_pay_screen(context, update.effective_chat.id)
    bal = fmt_bal(_get_bal(update.effective_user.id))
    prs = db.get_user_payment_requests(update.effective_user.id, limit=3)
    pending = [p for p in prs if p["status"] == "pending"]
    pending_txt = f"\n⏳ {len(pending)} payment(s) awaiting approval" if pending else ""
    await update.message.reply_text(
        f"💰 MY WALLET\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 Balance: {bal}{pending_txt}\n\n📌 1 credit = ₹1",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Top Up Wallet",   callback_data="pay_topup_menu")],
            [InlineKeyboardButton("🎟️ Redeem Voucher", callback_data="user_redeem_voucher")],
            [InlineKeyboardButton("📋 Payment History", callback_data="user_pay_history")],
            [InlineKeyboardButton("🛒 Shop Now",        callback_data="goto_shop")]]))

async def cmd_recharge(update, context):
    du = _get_user_fast(update.effective_user.id, context)
    if not du: await update.message.reply_text("/start first."); return
    asyncio.create_task(_trydelete(update.message))
    await clear_pay_screen(context, update.effective_chat.id)
    bal = fmt_bal(_get_bal(update.effective_user.id))
    await update.message.reply_text(
        f"🔋 RECHARGE WALLET\n━━━━━━━━━━━━━━━━━━━━━━\n\n💳 Balance: {bal}\n📌 1 credit = ₹1\n\nChoose:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Pay & Top Up",      callback_data="pay_topup_menu")],
            [InlineKeyboardButton("🎟️ Redeem Voucher",  callback_data="user_redeem_voucher")],
            [InlineKeyboardButton(f"📞 Contact Admin",    url=f"https://t.me/{ADMIN_CONTACT}")]]))

async def cmd_myorders(update, context):
    du = db.get_user(update.effective_user.id)
    if not du: return
    asyncio.create_task(_trydelete(update.message))
    orders = db.get_user_orders(du["user_id"])
    if not orders:
        await update.message.reply_text("📋 No orders yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛒 Shop", callback_data="goto_shop")]])); return
    smap = {"pending":"⏳","processing":"🔄","delivered":"✅","cancelled":"❌"}
    text = "📋 MY ORDERS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
    for o in orders[:20]:
        qi = f" × {o.get('quantity',1)}" if o.get("quantity",1) > 1 else ""; st = smap.get(o["status"],"❓")
        text += f"{st} #{o['id']} | {o['product_name']}{qi} | {fmt_price(o['credits_used'])}\n"
        kb.append([InlineKeyboardButton(f"{st} #{o['id']} — {o['product_name']}{qi}", callback_data=f"trackorder_{o['id']}")])
    kb.append([InlineKeyboardButton("📦 Track Active", callback_data="user_track"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def _refer_page(q, uid):
    """Refer & Earn page — matches design with commission model."""
    enabled = db.get_ref_setting("enabled","1") == "1"
    if not enabled:
        await q.edit_message_text(
            "\U0001f381 *Refer & Earn*\n\n\u23f8\ufe0f Program is currently paused. Check back soon!",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("\U0001f3e0 Home", callback_data="user_home")]]))
        return

    commission_pct = db.get_ref_setting("commission_pct","10")
    min_unlock     = db.get_ref_setting("min_unlock","500")
    min_wd         = db.get_ref_setting("min_withdrawal","2000")
    stats          = db.get_ref_stats(uid)
    unlocked       = db.is_ref_unlocked(uid)

    text = (
        f"\U0001f91d *REFER & EARN*\n"
        f"\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
        f"\U0001f4b0 Earn *{commission_pct}% commission* on every order\n"
        f"your referred users place \u2014 for *lifetime!*\n\n"
        f"\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
        f"\U0001f4ca *YOUR STATS*\n\n"
        f"\U0001f465 Total Referred: *{stats['total_referred']} users*\n"
        f"\U0001f4b0 Referral Balance: *\u20b9{stats['ref_balance']:,.2f}*\n"
        f"\U0001f4cb Total Earned: *\u20b9{stats['total_earned']:,.2f}*\n"
        f"\u2705 Total Withdrawn: *\u20b9{stats['total_withdrawn']:,.2f}*\n\n"
        f"\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
        f"\U0001f517 *YOUR REFERRAL LINK*\n\n"
    )

    kb = []
    if unlocked:
        bot_info = await q.get_bot().get_me()
        ref_link = f"https://t.me/{bot_info.username}?start=ref_{uid}"
        text += f"`{ref_link}`\n\n"
        text += f"\U0001f4cc Share this link with friends.\nWhen they join & order, you earn {commission_pct}%!\n\n"
        text += f"\U0001f4a1 Min withdrawal: \u20b9{float(min_wd):,.0f}"
        kb.append([InlineKeyboardButton("\U0001f465 My Referrals",     callback_data="user_my_referrals")])
        if float(stats["ref_balance"]) >= float(min_wd):
            kb.append([InlineKeyboardButton("\U0001f4b8 Withdraw Earnings",  callback_data="user_ref_withdraw")])
        else:
            kb.append([InlineKeyboardButton(f"\U0001f512 Withdraw (min \u20b9{float(min_wd):,.0f})", callback_data="noop")])
    else:
        text += f"\U0001f512 *Locked*\n\n"
        text += f"Recharge or spend *\u20b9{min_unlock}* to unlock your referral link!\n\n"
        text += f"\U0001f4a1 Min withdrawal: \u20b9{float(min_wd):,.0f}"
        kb.append([InlineKeyboardButton("\U0001f4b3 Recharge Now", callback_data="pay_topup_menu")])

    kb.append([InlineKeyboardButton("\U0001f3e0 Home", callback_data="user_home")])
    await q.edit_message_text(text, parse_mode="Markdown",
                               reply_markup=InlineKeyboardMarkup(kb))


async def _my_referrals_page(q, uid):
    """List all referred users."""
    refs = db.get_my_referrals(uid)
    if not refs:
        await q.edit_message_text(
            "\U0001f465 *My Referrals*\n\nNo referrals yet!\nShare your link to start earning.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("\U0001f91d Refer & Earn", callback_data="user_refer")]])); return

    text = f"\U0001f465 *My Referrals* ({len(refs)} total)\n\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n\n"
    for r in refs[:20]:
        name = r.get("first_name","User")
        un   = f"@{r['username']}" if r.get("username") else f"#{r['referred_id']}"
        text += f"\u2022 {name} ({un})\n"
    await q.edit_message_text(text, parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("\U0001f91d Refer & Earn", callback_data="user_refer")],
            [InlineKeyboardButton("\U0001f3e0 Home",         callback_data="user_home")]]))


async def _ref_withdraw_page(q, uid, context):
    """Request withdrawal page."""
    min_wd = float(db.get_ref_setting("min_withdrawal","2000"))
    stats  = db.get_ref_stats(uid)
    if float(stats["ref_balance"]) < min_wd:
        await q.answer(f"\u274c Min withdrawal is \u20b9{min_wd:,.0f}", show_alert=True); return

    context.user_data["ref_withdraw_step"] = "upi"
    await q.edit_message_text(
        f"\U0001f4b8 *WITHDRAW EARNINGS*\n\n"
        f"Available: *\u20b9{stats['ref_balance']:,.2f}*\n"
        f"Min withdrawal: \u20b9{min_wd:,.0f}\n\n"
        f"Enter your *UPI ID* to receive payment:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("\u274c Cancel", callback_data="user_refer")]]))


async def cmd_help(update, context):
    asyncio.create_task(_trydelete(update.message))
    methods = db.get_payment_methods(active_only=True)
    pay_list = " | ".join([m['display_name'] for m in methods]) if methods else "Contact admin"
    await update.message.reply_text(
        f"ℹ️ HELP & GUIDE\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📌 HOW TO ORDER:\n1️⃣ Top up wallet → /recharge\n2️⃣ Browse shop → /shop → pick category\n"
        f"3️⃣ Tap product → choose qty → confirm\n⚡ Auto products = instant delivery!\n\n"
        f"📋 COMMANDS:\n🏠 /start 🛒 /shop 💰 /balance\n🔋 /recharge 📦 /track 📋 /myorders\n\n"
        f"💳 PAYMENT METHODS:\n{pay_list}\n\n📌 1 credit = ₹1",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🛒 Shop Now",              callback_data="goto_shop")],
            [InlineKeyboardButton("💬 Chat Support",          callback_data="userchat_menu")],
            [InlineKeyboardButton(f"📞 Admin (@{ADMIN_CONTACT})", url=f"https://t.me/{ADMIN_CONTACT}")],
            [InlineKeyboardButton("🏠 Main Menu",             callback_data="user_home")]]))

async def handle_user_text(update, context):
    uid = update.effective_user.id; msg = update.message; text = msg.text.strip()
    if context.user_data.get("pay_step") == "txn":
        return await pay_mod.handle_payment_txn_id(update, context)
    if context.user_data.get("pay_step") == "custom_topup_amount":
        context.user_data.pop("pay_step")
        try: credits = int(text); assert credits > 0
        except:
            err = await msg.reply_text("❌ Enter a valid number (e.g. 500)."); asyncio.create_task(_autodel(err,5)); return True
        display = pay_mod._amount_display(credits); asyncio.create_task(_trydelete(msg))
        methods = db.get_payment_methods(active_only=True)
        if not methods: await msg.reply_text("❌ No payment methods available."); return True
        _sent = await msg.reply_text(f"💳 TOP UP: {display}\n\nChoose payment method:",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(f"{pay_mod._method_emoji(m)} {m['display_name']}", callback_data=f"pay_method_{m['id']}_{int(credits)}_w_0_1")] for m in methods] +
                [[InlineKeyboardButton("❌ Cancel", callback_data="user_home")]]))
        context.user_data["pay_credits"] = credits; context.user_data["pay_display"] = display; context.user_data["pay_purpose"] = "wallet"
        track_pay_screen(context, _sent)
        return True
    if "custom_qty_pid" in context.user_data:
        pid = context.user_data.pop("custom_qty_pid"); mode = context.user_data.pop("custom_qty_mode","wallet")
        try: qty = int(text); assert qty > 0
        except:
            err = await msg.reply_text(
                "❌ Invalid! Send a whole number like: 3\n\nHow many do you want?",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="cancel_buy")]]))
            # Re-set so they can try again
            context.user_data["custom_qty_pid"]  = pid
            context.user_data["custom_qty_mode"] = mode
            asyncio.create_task(_autodel(err, 8)); return True
        p = db.get_product(pid); bal = _get_bal(uid)
        if not p: return True
        total = p["price"] * qty
        if mode == "wallet" and bal < total:
            mx = bal // p["price"]
            err = await msg.reply_text(f"❌ Not enough balance!\nMax: {mx}x | Balance: {fmt_bal(bal)}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔋 Top Up", callback_data="pay_topup_menu")],
                    [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
            asyncio.create_task(_autodel(err,8)); return True
        asyncio.create_task(_trydelete(msg))
        after = f"\n💳 After: {fmt_price(bal-total)}" if mode == "wallet" else ""
        await msg.reply_text(
            f"🛒 CONFIRM\n\n{p['emoji']} {p['name']}\n📦 Qty: {qty}\n💰 Total: {fmt_price(total)}{after}\n\nConfirm?",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Confirm Order", callback_data=f"confirm_{mode}_{pid}_{qty}"),
                 InlineKeyboardButton("❌ Cancel",        callback_data="cancel_buy")],
                [InlineKeyboardButton("◀️ Back",          callback_data="nav_back")]]))
        return True
    if context.user_data.get("searching_product"):
        context.user_data.pop("searching_product"); query = text.strip().lower()
        all_prods = [p for p in db.get_products() if p.get("active", 1)]
        results = [p for p in all_prods if query in p["name"].lower() or query in (p.get("description") or "").lower()]
        similar = False
        if not results and query:
            # No exact/substring hit → show closest "similar" products (fuzzy match)
            import difflib
            def _sim(p):
                nl = p["name"].lower()
                best = difflib.SequenceMatcher(None, query, nl).ratio()
                for w in nl.split():
                    best = max(best, difflib.SequenceMatcher(None, query, w).ratio())
                return best
            ranked = sorted(((_sim(p), p) for p in all_prods), key=lambda t: -t[0])
            results = [p for s, p in ranked if s >= 0.45][:10]
            similar = bool(results)
        asyncio.create_task(_trydelete(msg))
        if not results:
            await msg.reply_text(f"🔍 No results for \"{text}\"\n\nTry a different keyword or browse the shop.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🛒 Browse Shop",         callback_data="goto_shop")],
                    [InlineKeyboardButton("📝 Request This Product", callback_data="user_request_product")]]))
        else:
            head = (f"🔍 NO EXACT MATCH FOR \"{text}\"\nShowing similar products:" if similar
                    else f"🔍 RESULTS FOR \"{text}\"")
            result_text = head + "\n━━━━━━━━━━━━━━━━━━━━━━\n\n"; kb = []
            for p in results[:10]:
                result_text += f"{getProductEmoji(p)} {p['name']} — {fmt_price(p['price'])}\n"
                kb.append([buildProductButton(p)])
            kb.append([InlineKeyboardButton("◀️ Shop", callback_data="goto_shop"), InlineKeyboardButton("🏠 Home", callback_data="user_home")])
            await msg.reply_text(result_text, reply_markup=InlineKeyboardMarkup(kb))
        return True
    # ── Referral withdrawal UPI ──
    if context.user_data.get("ref_withdraw_step") == "upi":
        context.user_data.pop("ref_withdraw_step")
        upi_id = update.message.text.strip()
        stats  = db.get_ref_stats(uid)
        min_wd = float(db.get_ref_setting("min_withdrawal","2000"))
        amount = stats["ref_balance"]
        ok, msg = db.request_ref_withdrawal(uid, amount, upi_id)
        if ok:
            # Notify admin
            for aid in ADMIN_IDS:
                try:
                    await context.bot.send_message(aid,
                        f"\U0001f4b8 *Referral Withdrawal Request*\n\n"
                        f"\U0001f464 {update.effective_user.first_name} (#{uid})\n"
                        f"\U0001f4b0 Amount: *\u20b9{amount:,.2f}*\n"
                        f"\U0001f4b3 UPI: `{upi_id}`",
                        parse_mode="Markdown",
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("\u2705 Approve", callback_data=f"ref_wd_approve_{uid}_{amount}"),
                             InlineKeyboardButton("\u274c Reject",  callback_data=f"ref_wd_reject_{uid}")]]))
                except: pass
            await update.message.reply_text(
                f"\u2705 *Withdrawal request submitted!*\n\n"
                f"\U0001f4b0 Amount: *\u20b9{amount:,.2f}*\n"
                f"\U0001f4b3 UPI: `{upi_id}`\n\n"
                f"Admin will process within 24-48 hours.",
                parse_mode="Markdown")
        else:
            await update.message.reply_text(f"\u274c {msg}")
        return

    if context.user_data.get("waiting_voucher"):
        context.user_data.pop("waiting_voucher"); code = text
        ok2, rmsg, cr = db.redeem_voucher(code, uid); asyncio.create_task(_trydelete(msg))
        if ok2:
            await msg.reply_text(f"✅ VOUCHER REDEEMED!\n\n💰 +{fmt_price(cr)} added!\n💳 Balance: {fmt_bal(_get_bal(uid))}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛒 Shop", callback_data="goto_shop")],[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        else:
            await msg.reply_text(f"❌ {rmsg}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎟️ Try Again", callback_data="user_redeem_voucher")],[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        return True
    if context.user_data.get("requesting_product"):
        context.user_data.pop("requesting_product"); db.create_product_request(uid, text); asyncio.create_task(_trydelete(msg))
        await msg.reply_text("✅ PRODUCT REQUEST SUBMITTED!\n\nThank you! We'll notify you when available.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛒 Shop", callback_data="goto_shop")],[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        for aid in ADMIN_IDS:
            try: await context.bot.send_message(aid, f"📝 PRODUCT REQUEST\n👤 {update.effective_user.first_name} (@{update.effective_user.username or 'N/A'})\n📋 {text}\n\n/admin → Requests")
            except: pass
        return True
    chat_admins = context.bot_data.get("active_chats",{})
    if str(uid) in chat_admins:
        admin_id = chat_admins[str(uid)]
        try:
            await context.bot.send_message(admin_id, f"💬 {update.effective_user.first_name}:\n\n{text}")
            sent = await msg.reply_text("✅ Message sent to support."); asyncio.create_task(_autodel(sent,4))
        except: pass
        return True
    if context.user_data.get("ai_support_q"):
        context.user_data.pop("ai_support_q", None)
        asyncio.create_task(_trydelete(msg))
        wait = await msg.reply_text("🤖 Thinking…")
        ans = await ai_client.support_answer(text, db.get_products())
        kb = InlineKeyboardMarkup(_ai_buy_buttons(ans) +
                [[InlineKeyboardButton("💬 Ask again", callback_data="ai_ask_support"),
                  InlineKeyboardButton("🏠 Home", callback_data="user_home")]])
        try: await wait.edit_text("🤖 " + (ans or "Sorry, I couldn't answer that — please contact support."), reply_markup=kb)
        except: await msg.reply_text("🤖 " + (ans or "Sorry, I couldn't answer that."), reply_markup=kb)
        return True
    if context.user_data.get("ai_find_q"):
        context.user_data.pop("ai_find_q", None)
        asyncio.create_task(_trydelete(msg))
        wait = await msg.reply_text("🔎 Searching…")
        ans = await ai_client.find_products(text, db.get_products())
        kb = InlineKeyboardMarkup(_ai_buy_buttons(ans) +
                [[InlineKeyboardButton("🛒 Shop", callback_data="goto_shop"),
                  InlineKeyboardButton("🏠 Home", callback_data="user_home")]])
        try: await wait.edit_text("🔎 " + (ans or "No matches — try browsing the Shop."), reply_markup=kb)
        except: await msg.reply_text("🔎 " + (ans or "No matches found."), reply_markup=kb)
        return True
    if uid in ADMIN_IDS: return False
    asyncio.create_task(_trydelete(msg))
    await msg.reply_text("❓ Use the buttons below:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🛒 Shop",          callback_data="goto_shop"),
             InlineKeyboardButton("💰 Balance",        callback_data="user_balance")],
            [InlineKeyboardButton("💳 Top Up Wallet", callback_data="pay_topup_menu")],
            [InlineKeyboardButton("💬 Support",        callback_data="userchat_menu")],
            [InlineKeyboardButton("🏠 Main Menu",      callback_data="user_home")]]))
    return True

async def handle_user_photo(update, context):
    uid = update.effective_user.id
    if context.user_data.get("upi_step") == "screenshot": return await upi_mod.handle_upi_screenshot(update, context)
    if context.user_data.get("pp_step") == "screenshot": return await pp_mod.handle_paypal_screenshot(update, context)
    if context.user_data.get("pay_step") == "screenshot": return await pay_mod.handle_payment_screenshot(update, context)
    if uid in ADMIN_IDS: return False
    chat_admins = context.bot_data.get("active_chats",{})
    if str(uid) in chat_admins:
        admin_id = chat_admins[str(uid)]; photo = update.message.photo[-1]; cap = update.message.caption or ""
        try:
            await context.bot.send_photo(admin_id, photo.file_id, caption=f"💬 {update.effective_user.first_name}: {cap}" if cap else f"💬 {update.effective_user.first_name} sent a photo")
            sent = await update.message.reply_text("✅ Photo sent."); asyncio.create_task(_autodel(sent,4))
        except: pass
        return True
    return False

async def _account(q, context, uid, du):
    orders = db.get_user_orders(uid, limit=50)
    total_orders = len(orders); delivered = len([o for o in orders if o["status"] == "delivered"])
    total_spent = sum(o["credits_used"] for o in orders if o["status"] == "delivered")
    active = len([o for o in orders if o["status"] in ("pending", "processing")]); bal = _get_bal(uid)
    text = ("👤 <b>My Profile</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "🆔 ID: <code>" + str(uid) + "</code>\n"
            "👤 " + html.escape(du.get("first_name", "?") or "?") + " · @" + html.escape(du.get("username") or "not set") + "\n\n"
            "💰 Balance: <b>" + fmt_bal(bal) + "</b>\n\n"
            "📦 Orders: " + str(total_orders) + "  (✅ " + str(delivered) + " · ⏳ " + str(active) + ")\n"
            "💸 Total Spent: " + fmt_price(total_spent))
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("🔔 Notifications", callback_data="notif_menu"),
         InlineKeyboardButton("📦 My Orders",     callback_data="user_orders")],
        [InlineKeyboardButton("💳 Top Up Wallet",  callback_data="pay_topup_menu"),
         InlineKeyboardButton("💸 Withdraw",       callback_data="withdraw_menu")],
        [InlineKeyboardButton("🛠 Developer API",  callback_data="devapi_menu"),
         InlineKeyboardButton("📋 Payment History", callback_data="user_pay_history")],
        [InlineKeyboardButton("⬅️ Back",           callback_data="user_home")]]))

async def _notif_menu(q, uid):
    on = db.get_setting("notif_off_" + str(uid)) != "1"
    text = ("🔔 <b>Notifications</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Status: " + ("✅ ON" if on else "❌ OFF") + "\n\n"
            "When ON, you'll receive order updates, deposit confirmations, and announcements.")
    btn = "✅ Enabled — tap to disable" if on else "❌ Disabled — tap to enable"
    await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton(btn, callback_data="notif_toggle")],
        [InlineKeyboardButton("⬅️ Back", callback_data="user_account")]]))

async def _notif_toggle(q, uid):
    on = db.get_setting("notif_off_" + str(uid)) != "1"
    if on:
        db.set_setting("notif_off_" + str(uid), "1")
    else:
        db.delete_setting("notif_off_" + str(uid))
    await _notif_menu(q, uid)

async def _devapi(q):
    await q.edit_message_text(
        "🛠 <b>Developer API</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "Programmatic access (check stock &amp; place orders via API) is <b>coming soon</b>.\n\n"
        "Want early access? Reach out to support.",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 Contact Support", url="https://t.me/" + ADMIN_CONTACT)],
            [InlineKeyboardButton("⬅️ Back", callback_data="user_account")]]))

async def _withdraw(q):
    await q.edit_message_text(
        "💸 <b>Withdraw</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "To withdraw your balance or referral earnings, please contact support and our team will help you.",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 Contact Support", url="https://t.me/" + ADMIN_CONTACT)],
            [InlineKeyboardButton("⬅️ Back", callback_data="user_account")]]))

async def _pay_history(q, uid):
    prs = db.get_user_payment_requests(uid, limit=10)
    if not prs:
        await q.edit_message_text("📋 PAYMENT HISTORY\n━━━━━━━━━━━━━━━━━━━━━━\n\nNo payments yet.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💳 Top Up Now", callback_data="pay_topup_menu")],
                [InlineKeyboardButton("🏠 Home",       callback_data="user_home")]])); return
    smap = {"pending":"⏳ Pending","approved":"✅ Approved","rejected":"❌ Rejected"}
    text = "📋 PAYMENT HISTORY\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for pr in prs:
        pm = db.get_payment_method(pr["method_id"]); method = pm["display_name"] if pm else "?"
        purpose = "💳 Top-up" if pr["purpose"] == "wallet" else "🛒 Product"
        text += f"{smap.get(pr['status'],'?')} | {purpose} | {pr['amount_display']} via {method}\n"
        if pr.get("txn_id"): text += f"   🔖 TXN: {pr['txn_id']}\n"
        text += f"   🕐 {pr['created_at'][:16]}\n\n"
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("💳 Top Up Again",  callback_data="pay_topup_menu")],
        [InlineKeyboardButton("👤 My Account",    callback_data="user_account")],
        [InlineKeyboardButton("🏠 Home",          callback_data="user_home")]]))

async def _reseller_shop_redirect(update, context):
    from reseller_panel import cmd_reseller_home
    await cmd_reseller_home(update, context)

async def _show_reseller_apply(q, uid):
    await q.edit_message_text(
        "🤝 BECOME A RESELLER\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "As a reseller you get:\n✅ Discounted prices\n✅ Reseller panel\n✅ Bulk ordering\n✅ Priority support\n\n"
        "Apply for reseller access?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Yes, Apply Now", callback_data="confirm_reseller_apply")],
            [InlineKeyboardButton("❌ Cancel",          callback_data="user_home")]]))

async def _do_reseller_apply(q, context, uid):
    existing = db.get_reseller(uid)
    if existing:
        if existing["approved"]: await q.edit_message_text("✅ Already an approved reseller! Use /reseller.")
        else: await q.edit_message_text("⏳ Application already pending. Admin will review soon.")
        return
    db.apply_reseller(uid); u = db.get_user(uid); fn = u["first_name"] if u else "?"; un = u.get("username","N/A") if u else "N/A"
    await q.edit_message_text(
        "✅ RESELLER APPLICATION SUBMITTED!\n━━━━━━━━━━━━━━━━━━━━━━\n\nUnder review. You'll be notified.\n\n"
        f"Contact: @{ADMIN_CONTACT}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
    for aid in ADMIN_IDS:
        try: await context.bot.send_message(aid, f"🤝 NEW RESELLER APPLICATION\n👤 {fn} (@{un})\n🔑 ID: {uid}\n\n/admin → 🤝 Resellers to approve.")
        except: pass

async def _trydelete(msg):
    try: await msg.delete()
    except: pass

async def _autodel(msg, delay):
    await asyncio.sleep(delay)
    try: await msg.delete()
    except: pass
