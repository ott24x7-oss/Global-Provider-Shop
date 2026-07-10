"""
paypal_gmail.py — Fixed & Hardcoded
Auto-detect PayPal payments via Gmail API.

Flow:
  User selects PayPal → Bot shows your PayPal email + amount
  → User pays → taps "✅ I Paid"
  → Bot checks Gmail for PayPal "You received" email matching amount
  → If found → auto-approves order
  → If not found → asks for manual screenshot
"""

import re
import base64
import asyncio
import time
import os
import logging
from telegram import InlineKeyboardButton
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import ADMIN_IDS, ADMIN_CONTACT
import database as db
import stock_manager as sm
from helpers import fmt_price, fmt_bal, current_usd_to_inr

logger = logging.getLogger(__name__)

# ── YOUR DETAILS (hardcoded) ──────────────────────────────────────────────────
PAYPAL_EMAIL  = os.environ.get("PAYPAL_EMAIL", "").strip()   # Your PayPal receiving email (set in Railway)
PAYPAL_GMAIL  = os.environ.get("PAYPAL_GMAIL", "").strip()   # Gmail that receives PayPal notifications
SEARCH_WINDOW = 15 * 60                      # Search emails from last 15 minutes
PAYPAL_TAX    = 0.10                         # 7% PayPal tax added on top

# ── Gmail Service (lazy-loaded) ───────────────────────────────────────────────
_gmail_service = None

def _get_gmail():
    global _gmail_service
    if _gmail_service:
        return _gmail_service
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
        creds = None
        if os.path.exists("token.json"):
            creds = Credentials.from_authorized_user_file("token.json", SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
                creds = flow.run_local_server(port=0)
            with open("token.json", "w") as f:
                f.write(creds.to_json())
        _gmail_service = build("gmail", "v1", credentials=creds)
        return _gmail_service
    except Exception as e:
        logger.error("Gmail auth failed: %s", e)
        return None


def _extract_body(payload: dict) -> str:
    mime = payload.get("mimeType", "")
    data = payload.get("body", {}).get("data", "")
    if mime == "text/plain" and data:
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    if mime == "text/html" and data:
        html = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
        return re.sub(r"<[^>]+>", " ", html)
    for part in payload.get("parts", []):
        result = _extract_body(part)
        if result:
            return result
    return ""


def check_paypal_payment(expected_amount: float):
    """Search Gmail for PayPal received email matching expected_amount."""
    service = _get_gmail()
    if not service:
        return None
    try:
        result = service.users().messages().list(
            userId="me",
            q='from:service@paypal.com subject:"You received"',
            maxResults=10,
        ).execute()
    except Exception as e:
        logger.error("Gmail search error: %s", e)
        return None

    messages = result.get("messages", [])
    if not messages:
        return None

    now = time.time()
    for msg_ref in messages:
        try:
            msg = service.users().messages().get(
                userId="me", id=msg_ref["id"], format="full"
            ).execute()
        except Exception:
            continue

        msg_ts = int(msg.get("internalDate", 0)) / 1000
        if (now - msg_ts) > SEARCH_WINDOW:
            continue

        headers = {h["name"]: h["value"] for h in msg["payload"].get("headers", [])}
        subject = headers.get("Subject", "")
        body    = _extract_body(msg["payload"])
        full    = subject + " " + body

        patterns = [
            rf"\${expected_amount:.2f}",
            rf"\${expected_amount:.0f}\.00",
            rf"{expected_amount:.2f}\s*USD",
        ]
        if any(re.search(p, full) for p in patterns):
            return {
                "subject": subject,
                "amount":  expected_amount,
                "msg_id":  msg_ref["id"],
                "ts":      msg_ts,
            }
    return None


# ── State keys ────────────────────────────────────────────────────────────────
PP_STATE_KEYS = [
    "pp_step", "pp_credits", "pp_display", "pp_purpose",
    "pp_product_id", "pp_qty", "pp_method_id",
]

def _clear_pp_state(ctx):
    for k in PP_STATE_KEYS:
        ctx.user_data.pop(k, None)


# ── Flow ──────────────────────────────────────────────────────────────────────

async def start_paypal_payment(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    method_id: int,
    credits: int,
    display: str,
    purpose: str = "wallet",
    product_id: int = None,
    qty: int = 1,
):
    context.user_data.update({
        "pp_step":       "waiting_paid",
        "pp_credits":    credits,
        "pp_display":    display,
        "pp_purpose":    purpose,
        "pp_product_id": product_id,
        "pp_qty":        qty,
        "pp_method_id":  method_id,
    })

    try:
        await query.answer()
    except Exception:
        pass

    # credits is in INR — convert to USD first
    usd_base     = round(credits / current_usd_to_inr(), 2)
    usd_tax      = round(usd_base * PAYPAL_TAX, 2)
    taxed_amount = round(usd_base * (1 + PAYPAL_TAX), 2)

    # Store taxed amount so Gmail check matches what user actually sends
    context.user_data["pp_taxed_amount"] = taxed_amount

    await query.edit_message_text(
        f"💙 *PAYPAL PAYMENT*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📦 Order: {display}\n"
        f"💰 Base Amount: ${usd_base:.2f} USD\n"
        f"🧾 PayPal Tax (7%): +${usd_tax:.2f} USD\n"
        f"💵 *Total to Pay: ${taxed_amount:.2f} USD*\n"
        f"📧 Send to: `{PAYPAL_EMAIL}`\n\n"
        f"*Steps:*\n"
        f"1️⃣ Open PayPal → Send Money\n"
        f"2️⃣ Enter `{PAYPAL_EMAIL}`\n"
        f"3️⃣ Send exactly *${taxed_amount:.2f}*\n"
        f"4️⃣ Tap *✅ I Paid* below\n\n"
        f"⚡ Payment verified automatically via Gmail!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ I Paid",                callback_data="pp_paid")],
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pp_cancel")],
        ]),
    )


async def handle_paypal_paid(query, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("pp_step") != "waiting_paid":
        await query.answer("❌ No active PayPal session.", show_alert=True)
        return

    uid     = query.from_user.id
    credits = context.user_data.get("pp_credits", 0)
    display = context.user_data.get("pp_display", fmt_price(credits))

    taxed_amount = context.user_data.get("pp_taxed_amount", round((float(credits)/current_usd_to_inr()) * (1 + PAYPAL_TAX), 2))
    await query.edit_message_text(
        f"🔍 *Checking Gmail for your PayPal payment...*\n\n"
        f"Searching for ${taxed_amount:.2f} received in last 15 minutes...\n\n"
        f"Please wait ⏳",
        parse_mode="Markdown",
    )

    # Use taxed amount for Gmail verification (user sends credits + 7% tax)
    taxed_amount = context.user_data.get("pp_taxed_amount", round((float(credits)/current_usd_to_inr()) * (1 + PAYPAL_TAX), 2))
    import imap_verify
    loop   = asyncio.get_event_loop()
    used   = set(db.used_email_refs())
    result = await loop.run_in_executor(None, lambda: imap_verify.check_payment(taxed_amount, "paypal", 20, used))

    if result:
        db.mark_email_used(result["ref"])
        result["msg_id"] = str(result.get("ref", "PP"))
        await _auto_approve(query, context, result)
    else:
        await _fallback_screenshot(query, context)


async def _auto_approve(query, context: ContextTypes.DEFAULT_TYPE, email_data: dict):
    uid        = query.from_user.id
    credits    = context.user_data.get("pp_credits", 0)
    display    = context.user_data.get("pp_display", fmt_price(credits))
    purpose    = context.user_data.get("pp_purpose", "wallet")
    product_id = context.user_data.get("pp_product_id")
    qty        = context.user_data.get("pp_qty", 1)
    method_id  = context.user_data.get("pp_method_id")

    rid = db.create_payment_request(
        uid=uid, method_id=method_id,
        amount_credits=credits, amount_display=display,
        purpose=purpose, product_id=product_id, product_qty=qty,
    )
    db.update_payment_request(
        rid, txn_id=f"PAYPAL-AUTO-{email_data['msg_id'][:8]}",
        status="approved", handled_by=0,
    )
    _clear_pp_state(context)

    if purpose == "wallet":
        db.add_credits(uid, credits, 0, reason=f"PayPal auto-approved #{rid}")
        u = db.get_user(uid)
        await query.edit_message_text(
            f"✅ *PAYPAL VERIFIED & APPROVED!*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💙 PayPal payment detected automatically!\n"
            f"💰 +{display} added to your wallet!\n"
            f"💳 New Balance: {fmt_bal(db.get_user(uid)['credits'])}\n\n"
            f"🛒 Use /shop to order now!",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 Shop Now", callback_data="goto_shop")],
                [InlineKeyboardButton("🏠 Home",     callback_data="user_home")],
            ]),
        )
    else:
        p = db.get_product(product_id) if product_id else None
        if not p:
            await query.edit_message_text("❌ Product not found. Contact admin.")
            return

        db.add_credits(uid, credits, 0, reason=f"PayPal #{rid}")
        total     = p["price"] * qty
        items     = []
        delivered = 0

        if p["delivery_type"] == "auto" and p.get("stock_file"):
            items     = sm.pop_stock_multi(p["stock_file"], qty)
            delivered = len(items)

        db.deduct_credits(uid, total, f"Order:{p['name']} x{qty}")

        if delivered == qty and delivered > 0:
            dtxt = "\n".join(items)
            oid  = db.create_order(uid, product_id, p["name"], total, qty, qty, dtxt, "delivered", payment_request_id=rid)
            msg  = (
                f"✅ *ORDER #{oid} DELIVERED!*\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"💙 PayPal verified automatically!\n"
                f"📦 {p['emoji']} {p['name']} x{qty}\n\n"
                f"🔑 *Keys/Credentials:*\n<code>{dtxt}</code>\n\n"
                f"⚠️ Save this! Contact @{ADMIN_CONTACT} for help."
            )
        elif delivered > 0:
            dtxt = "\n".join(items)
            oid  = db.create_order(uid, product_id, p["name"], total, qty, delivered, dtxt, "pending", payment_request_id=rid)
            msg  = (
                f"✅ *PAYMENT VERIFIED — ORDER #{oid}*\n\n"
                f"📦 {p['emoji']} {p['name']} x{qty}\n"
                f"✅ {delivered}/{qty} delivered\n\n"
                f"🔑 *Delivered Keys:*\n<code>{dtxt}</code>\n\n"
                f"⏳ Remaining items: 10min–24hrs"
            )
        else:
            oid = db.create_order(uid, product_id, p["name"], total, qty, 0, None, "pending", payment_request_id=rid)
            msg = (
                f"✅ *PAYMENT VERIFIED — ORDER #{oid} PLACED!*\n\n"
                f"📦 {p['emoji']} {p['name']} x{qty}\n"
                f"👨‍💼 Admin will deliver soon.\n⏱ Delivery: 10min–24hrs"
            )

        await query.edit_message_text(
            msg, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"📦 Track #{oid}", callback_data=f"trackorder_{oid}")],
                [InlineKeyboardButton("🛒 More",         callback_data="goto_shop")],
            ]),
        )

        u  = db.get_user(uid)
        fn = u["first_name"] if u else str(uid)
        for aid in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    aid,
                    f"💙 PayPal AUTO-APPROVED #{rid}\n"
                    f"👤 {fn} | {display}\n"
                    f"📦 {p['name']} x{qty} | Order #{oid}",
                )
            except Exception:
                pass


async def _fallback_screenshot(query, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["pp_step"] = "screenshot"
    await query.edit_message_text(
        "⚠️ *Could not auto-verify payment.*\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "This can happen if:\n"
        "• Payment is still processing\n"
        "• Amount was different\n\n"
        "📸 Please send a *screenshot* of your PayPal payment for manual review:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Cancel", callback_data="pp_cancel")],
        ]),
    )


async def handle_paypal_screenshot(update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if context.user_data.get("pp_step") != "screenshot":
        return False

    photo = update.message.photo[-1] if update.message.photo else None
    doc   = update.message.document   if update.message.document else None
    if not photo and not doc:
        return False

    uid        = update.effective_user.id
    credits    = context.user_data.get("pp_credits", 0)
    display    = context.user_data.get("pp_display", fmt_price(credits))
    purpose    = context.user_data.get("pp_purpose", "wallet")
    product_id = context.user_data.get("pp_product_id")
    qty        = context.user_data.get("pp_qty", 1)
    method_id  = context.user_data.get("pp_method_id")
    file_id    = photo.file_id if photo else doc.file_id

    rid = db.create_payment_request(
        uid=uid, method_id=method_id,
        amount_credits=credits, amount_display=display,
        purpose=purpose, product_id=product_id, product_qty=qty,
    )
    db.update_payment_request(rid, txn_id="PAYPAL-Screenshot", screenshot_file_id=file_id)
    _clear_pp_state(context)

    u  = db.get_user(uid)
    fn = u["first_name"] if u else str(uid)
    un = u.get("username", "N/A") if u else "N/A"
    pm = db.get_payment_method(method_id)

    await update.message.reply_text(
        f"✅ *Screenshot received!*\n\n"
        f"Request #{rid} sent to admin for manual review.\n"
        f"You will be notified once approved.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Home", callback_data="user_home")],
        ]),
    )

    admin_text = (
        f"💙 *PAYPAL PAYMENT (Manual) #{rid}*\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 {fn} (@{un}) — ID: {uid}\n"
        f"💰 Amount: {display}\n"
        f"📧 PayPal: {PAYPAL_EMAIL}\n"
        f"⚠️ Auto-verify failed — screenshot attached"
    )
    admin_kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"✅ Approve #{rid}", callback_data=f"payapprove_{rid}"),
        InlineKeyboardButton(f"❌ Reject #{rid}",  callback_data=f"payreject_{rid}"),
    ]])
    for aid in ADMIN_IDS:
        try:
            if photo:
                await context.bot.send_photo(aid, file_id, caption=admin_text,
                                             reply_markup=admin_kb, parse_mode="Markdown")
            else:
                await context.bot.send_document(aid, file_id, caption=admin_text,
                                                reply_markup=admin_kb, parse_mode="Markdown")
        except Exception:
            pass

    return True


async def handle_paypal_cancel(query, context: ContextTypes.DEFAULT_TYPE):
    _clear_pp_state(context)
    await query.answer("Cancelled.")
    await query.edit_message_text(
        "\u274c PayPal payment cancelled.\n\nWhat would you like to do?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("🛒 Shop",                  callback_data="goto_shop")],
            [InlineKeyboardButton("🏠 Home",                  callback_data="user_home")],
        ]),
    )
