"""
referral_panel.py — Refer & Earn System
- 10% lifetime reward on every order placed by referred users
- Min withdrawal: ₹2000
- Admin can approve/reject withdrawals
"""
from telegram import InlineKeyboardButton
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import ADMIN_IDS, ADMIN_CONTACT, BRAND_NAME
import database as db
from helpers import fmt_price

REFERRAL_PCT = 10
MIN_WITHDRAW  = 2000

# ── Format helpers ──
def _fmt_bal(amt): return f"₹{amt:,}"

def _ref_link(bot_username, uid):
    return f"https://t.me/{bot_username}?start=ref_{uid}"


# ══════════════════════════════════════════════════════════
# USER — Main Referral Dashboard
# ══════════════════════════════════════════════════════════
async def show_referral_home(q, context, uid):
    bot_username = (await context.bot.get_me()).username
    wallet       = db.get_referral_wallet(uid)
    ref_count    = db.get_referral_count(uid)
    ref_link     = _ref_link(bot_username, uid)
    balance      = wallet["balance"]
    total_earned = wallet["total_earned"]
    total_withdrawn = wallet["total_withdrawn"]

    text = (
        f"🤝 REFER & EARN\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 Earn *{REFERRAL_PCT}% commission* on every order\n"
        f"your referred users place — for *lifetime!*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 YOUR STATS\n\n"
        f"👥 Total Referred: *{ref_count} users*\n"
        f"💰 Referral Balance: *{_fmt_bal(balance)}*\n"
        f"📈 Total Earned: *{_fmt_bal(total_earned)}*\n"
        f"✅ Total Withdrawn: *{_fmt_bal(total_withdrawn)}*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 YOUR REFERRAL LINK\n\n"
        f"`{ref_link}`\n\n"
        f"📌 Share this link with friends.\n"
        f"When they join & order, you earn {REFERRAL_PCT}%!\n\n"
        f"💡 Min withdrawal: {_fmt_bal(MIN_WITHDRAW)}"
    )

    kb = [
        [InlineKeyboardButton("💸 Withdraw Earnings",    callback_data="ref_withdraw")],
        [InlineKeyboardButton("📋 Earnings History",     callback_data="ref_history")],
        [InlineKeyboardButton("👥 My Referred Users",    callback_data="ref_users")],
        [InlineKeyboardButton("📋 Withdrawal History",   callback_data="ref_withdrawals")],
        [InlineKeyboardButton("🏠 Main Menu",            callback_data="user_home")],
    ]
    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb))


async def show_earnings_history(q, uid):
    earnings = db.get_referral_earnings_history(uid, limit=20)
    if not earnings:
        await q.edit_message_text(
            "📋 EARNINGS HISTORY\n\nNo earnings yet.\n\nShare your referral link to start earning!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
            ]))
        return

    text = "📋 EARNINGS HISTORY\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for e in earnings:
        name = e.get("first_name") or f"User {e['referred_id']}"
        text += (f"✅ +{_fmt_bal(e['reward_amount'])} from {name}\n"
                 f"   Order #{e['order_id']} | {_fmt_bal(e['order_amount'])}\n"
                 f"   📅 {e['created_at'][:10]}\n\n")

    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
    ]))


async def show_referred_users(q, uid):
    users = db.get_referred_users(uid)
    if not users:
        await q.edit_message_text(
            "👥 MY REFERRED USERS\n\nYou haven't referred anyone yet.\n\nShare your link to start!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
            ]))
        return

    text = f"👥 MY REFERRED USERS ({len(users)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for u in users:
        name = u.get("first_name") or f"User {u['referred_id']}"
        uname = f"@{u['username']}" if u.get("username") else "no username"
        text += f"👤 {name} ({uname})\n   Joined: {u['created_at'][:10]}\n\n"

    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
    ]))


async def show_withdrawal_history(q, uid):
    withdrawals = db.get_user_withdrawals(uid)
    if not withdrawals:
        await q.edit_message_text(
            "📋 WITHDRAWAL HISTORY\n\nNo withdrawal requests yet.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
            ]))
        return

    smap = {"pending": "⏳", "approved": "✅", "rejected": "❌"}
    text = "📋 WITHDRAWAL HISTORY\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for w in withdrawals:
        st = smap.get(w["status"], "❓")
        text += (f"{st} {_fmt_bal(w['amount'])} → `{w['upi_id']}`\n"
                 f"   📅 {w['created_at'][:10]}")
        if w.get("admin_note"):
            text += f" | Note: {w['admin_note']}"
        text += "\n\n"

    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
    ]))


async def show_withdraw_prompt(q, context, uid):
    wallet  = db.get_referral_wallet(uid)
    balance = wallet["balance"]

    if balance < MIN_WITHDRAW:
        needed = MIN_WITHDRAW - balance
        await q.edit_message_text(
            f"💸 WITHDRAW EARNINGS\n\n"
            f"❌ Insufficient balance!\n\n"
            f"💰 Your Balance: {_fmt_bal(balance)}\n"
            f"📌 Minimum: {_fmt_bal(MIN_WITHDRAW)}\n"
            f"📈 Need {_fmt_bal(needed)} more to withdraw.\n\n"
            f"Keep referring to earn more!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
            ]))
        return

    context.user_data["ref_withdraw_step"] = "upi_id"
    context.user_data["ref_withdraw_amount"] = balance
    await q.edit_message_text(
        f"💸 WITHDRAW EARNINGS\n\n"
        f"💰 Available Balance: *{_fmt_bal(balance)}*\n\n"
        f"📌 Enter your UPI ID to receive payment:\n"
        f"(e.g. yourname@upi, 9876543210@okbizaxis)\n\n"
        f"Type and send your UPI ID below:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Cancel", callback_data="ref_home")],
        ]))


async def handle_withdraw_upi_input(update, context):
    """Handle UPI ID text input for withdrawal."""
    if context.user_data.get("ref_withdraw_step") != "upi_id":
        return False

    upi_id = update.message.text.strip()
    uid    = update.effective_user.id
    amount = context.user_data.get("ref_withdraw_amount", 0)
    context.user_data.pop("ref_withdraw_step", None)
    context.user_data.pop("ref_withdraw_amount", None)

    # Basic UPI validation
    if "@" not in upi_id or len(upi_id) < 5:
        await update.message.reply_text(
            "❌ Invalid UPI ID. Please enter a valid UPI ID (e.g. name@upi)",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Try Again", callback_data="ref_withdraw")],
                [InlineKeyboardButton("◀️ Back",      callback_data="ref_home")],
            ]))
        return True

    # Re-check balance
    wallet = db.get_referral_wallet(uid)
    if wallet["balance"] < MIN_WITHDRAW:
        await update.message.reply_text(
            f"❌ Balance too low to withdraw. Minimum is {_fmt_bal(MIN_WITHDRAW)}.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data="ref_home")],
            ]))
        return True

    # Create withdrawal request
    wid = db.create_withdrawal_request(uid, amount, upi_id)

    u  = db.get_user(uid)
    fn = u["first_name"] if u else str(uid)
    un = u.get("username", "N/A") if u else "N/A"

    await update.message.reply_text(
        f"✅ WITHDRAWAL REQUEST #{wid} SUBMITTED!\n\n"
        f"💰 Amount: {_fmt_bal(amount)}\n"
        f"🏷️ UPI ID: `{upi_id}`\n\n"
        f"⏳ Admin will process within 24 hours.\n"
        f"You'll be notified once paid!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Main Menu", callback_data="user_home")],
        ]))

    # Notify admins
    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(aid,
                f"💸 WITHDRAWAL REQUEST #{wid}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"👤 {fn} (@{un}) — ID: {uid}\n"
                f"💰 Amount: {_fmt_bal(amount)}\n"
                f"🏷️ UPI ID: `{upi_id}`\n\n"
                f"/admin → 💸 Withdrawals to approve",
                parse_mode="Markdown")
        except: pass

    return True


# ══════════════════════════════════════════════════════════
# ADMIN — Withdrawal Management
# ══════════════════════════════════════════════════════════
async def admin_withdrawals(q):
    pending = db.get_pending_withdrawals()
    if not pending:
        await q.edit_message_text(
            "💸 WITHDRAWAL REQUESTS\n\nNo pending withdrawals. ✅",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 All Withdrawals",  callback_data="ref_admin_all_withdrawals")],
                [InlineKeyboardButton("◀️ Admin",            callback_data="admin_back")],
            ]))
        return

    text = f"💸 PENDING WITHDRAWALS ({len(pending)})\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb   = []
    for w in pending:
        name = w.get("first_name") or f"User {w['user_id']}"
        uname = f"@{w['username']}" if w.get("username") else ""
        text += f"#{w['id']} | {name} {uname} | {_fmt_bal(w['amount'])} → {w['upi_id']}\n"
        kb.append([
            InlineKeyboardButton(f"#{w['id']} — {_fmt_bal(w['amount'])} — {name}", callback_data=f"ref_view_withdraw_{w['id']}"),
        ])

    kb.append([InlineKeyboardButton("📋 All Withdrawals",  callback_data="ref_admin_all_withdrawals")])
    kb.append([InlineKeyboardButton("◀️ Admin",            callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def admin_view_withdrawal(q, wid):
    w = db.get_withdrawal(wid)
    if not w:
        await q.edit_message_text("❌ Not found.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="ref_admin_withdrawals")]])); return

    u    = db.get_user(w["user_id"])
    name = u["first_name"] if u else str(w["user_id"])
    un   = f"@{u.get('username','N/A')}" if u else ""
    wallet = db.get_referral_wallet(w["user_id"])

    text = (
        f"💸 WITHDRAWAL #{wid}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 User: {name} {un}\n"
        f"🔑 ID: {w['user_id']}\n"
        f"💰 Amount: {_fmt_bal(w['amount'])}\n"
        f"🏷️ UPI ID: `{w['upi_id']}`\n"
        f"📅 Requested: {w['created_at'][:16]}\n"
        f"📊 Status: {w['status'].upper()}\n\n"
        f"💳 User's Referral Balance: {_fmt_bal(wallet['balance'])}\n"
        f"📈 Total Ever Earned: {_fmt_bal(wallet['total_earned'])}"
    )

    if w["status"] == "pending":
        kb = [
            [InlineKeyboardButton("✅ Approve & Pay",  callback_data=f"ref_approve_withdraw_{wid}"),
             InlineKeyboardButton("❌ Reject",          callback_data=f"ref_reject_withdraw_{wid}")],
            [InlineKeyboardButton("◀️ Back",            callback_data="ref_admin_withdrawals")],
        ]
    else:
        kb = [[InlineKeyboardButton("◀️ Back", callback_data="ref_admin_withdrawals")]]

    await q.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb))


async def admin_approve_withdrawal(q, context, wid):
    w = db.get_withdrawal(wid)
    if not w: return
    db.approve_withdrawal(wid, q.from_user.id, "Payment sent ✅")
    await q.edit_message_text(
        f"✅ Withdrawal #{wid} APPROVED!\n\n"
        f"💰 {_fmt_bal(w['amount'])} → `{w['upi_id']}`\n\n"
        f"⚠️ Make sure you've sent the payment to the UPI ID!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("◀️ Withdrawals", callback_data="ref_admin_withdrawals")],
        ]))
    try:
        await context.bot.send_message(w["user_id"],
            f"✅ WITHDRAWAL APPROVED!\n\n"
            f"💰 {_fmt_bal(w['amount'])} has been sent to:\n"
            f"`{w['upi_id']}`\n\n"
            f"Thank you for referring users to {BRAND_NAME}! 🎉",
            parse_mode="Markdown")
    except: pass


async def admin_reject_withdrawal(q, context, wid):
    w = db.get_withdrawal(wid)
    if not w: return
    db.reject_withdrawal(wid, q.from_user.id, "Rejected by admin")
    await q.edit_message_text(
        f"❌ Withdrawal #{wid} REJECTED.\n\n"
        f"💰 {_fmt_bal(w['amount'])} has been refunded back to user's referral balance.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("◀️ Withdrawals", callback_data="ref_admin_withdrawals")],
        ]))
    try:
        await context.bot.send_message(w["user_id"],
            f"❌ WITHDRAWAL REJECTED\n\n"
            f"💰 {_fmt_bal(w['amount'])} has been refunded to your referral balance.\n\n"
            f"Contact @{ADMIN_CONTACT} for more info.")
    except: pass


async def admin_all_withdrawals(q):
    all_w = db.get_all_withdrawals(limit=30)
    if not all_w:
        await q.edit_message_text("📋 No withdrawals yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="ref_admin_withdrawals")]])); return

    smap  = {"pending": "⏳", "approved": "✅", "rejected": "❌"}
    text  = "📋 ALL WITHDRAWALS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb    = []
    for w in all_w:
        name = w.get("first_name") or str(w["user_id"])
        st   = smap.get(w["status"], "❓")
        text += f"{st} #{w['id']} | {name} | {_fmt_bal(w['amount'])}\n"
        if w["status"] == "pending":
            kb.append([InlineKeyboardButton(f"#{w['id']} — {_fmt_bal(w['amount'])} — {name}",
                                             callback_data=f"ref_view_withdraw_{w['id']}")])

    kb.append([InlineKeyboardButton("◀️ Back", callback_data="ref_admin_withdrawals")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


# ══════════════════════════════════════════════════════════
# REWARD TRIGGER — call this when an order is delivered
# ══════════════════════════════════════════════════════════
async def process_referral_reward(context, order_id, buyer_uid, order_amount):
    """
    Call this when an order is marked as delivered.
    Checks if buyer was referred, credits referrer 10%.
    """
    referrer_id = db.get_referrer(buyer_uid)
    if not referrer_id:
        return  # Not referred by anyone

    reward = db.add_referral_reward(referrer_id, buyer_uid, order_id, order_amount)

    # Notify referrer
    try:
        buyer   = db.get_user(buyer_uid)
        bname   = buyer["first_name"] if buyer else str(buyer_uid)
        wallet  = db.get_referral_wallet(referrer_id)
        await context.bot.send_message(referrer_id,
            f"🎉 REFERRAL REWARD EARNED!\n\n"
            f"💰 +{_fmt_bal(reward)} ({REFERRAL_PCT}% commission)\n"
            f"👤 From: {bname}'s order\n"
            f"📦 Order #{order_id}\n\n"
            f"💳 Referral Balance: {_fmt_bal(wallet['balance'])}\n"
            f"📌 Min withdrawal: {_fmt_bal(MIN_WITHDRAW)}\n\n"
            f"Use /refer to check your earnings!")
    except: pass
