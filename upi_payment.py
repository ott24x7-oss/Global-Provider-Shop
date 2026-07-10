"""
upi_payment.py — Fixed v4
Fixes:
  1. Amount bug: credits are already INR — no multiplication needed
  2. UPI ID now fetched from the selected payment method (not hardcoded)
  3. No QR code — shows UPI ID in monospace (tap to copy) with all 3 IDs
  4. UPI App deep-link button only (no QR image)
"""

import asyncio
import time
from telegram import InlineKeyboardButton, Update
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import ADMIN_IDS, ADMIN_CONTACT, PUBLIC_BASE_URL
import database as db
from helpers import fmt_price, fmt_bal, track_pay_screen

TIMER_SECS = 15 * 60   # 15 minutes
UPI_NAME   = "Global Provider Shop"

# ── State keys ────────────────────────────────────────────────────────────────
UPI_STATE_KEYS = [
    "upi_step", "upi_credits", "upi_display", "upi_purpose",
    "upi_product_id", "upi_qty", "upi_method_id",
    "upi_msg_id", "upi_timer_task", "upi_started_at",
    "upi_id", "upi_inr_amount",
]


def _clear_upi_state(ctx):
    task = ctx.user_data.pop("upi_timer_task", None)
    if task and not task.done():
        task.cancel()
    for k in UPI_STATE_KEYS:
        ctx.user_data.pop(k, None)


def _keyboard(show_paid: bool = True, pay_url: str = None) -> InlineKeyboardMarkup:
    rows = []
    if pay_url:
        rows.append([InlineKeyboardButton("💸 Pay via UPI App", url=pay_url)])
    if show_paid:
        rows.append([InlineKeyboardButton("✅ I Paid", callback_data="upi_paid")])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data="upi_cancel")])
    return InlineKeyboardMarkup(rows)


def _upi_pay_url(upi_id: str, amount: float) -> str:
    """https -> upi:// redirect URL on the bot's public domain (tappable in Telegram)."""
    if not PUBLIC_BASE_URL:
        return None
    from urllib.parse import urlencode
    return PUBLIC_BASE_URL + "/upi?" + urlencode(
        {"pa": upi_id, "pn": UPI_NAME, "am": f"{amount:.2f}", "cu": "INR", "tn": "Global Provider Shop Top-Up"})


def _caption(upi_id: str, inr_amount: float, display: str, time_left: str = "10 minutes") -> str:
    return (
        f"📱 *UPI PAYMENT*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💸 *Pay EXACTLY this amount:*\n"
        f"👉  ₹ `{inr_amount:.0f}`   ⤷ tap to copy 📋\n\n"
        f"🏷 *UPI ID:*\n`{upi_id}`\n"
        f"      ⤷ tap to copy 📋\n\n"
        f"📲 *How to pay:*\n"
        f"1️⃣ Open any UPI app (GPay / PhonePe / Paytm)\n"
        f"2️⃣ Tap the UPI ID above to copy it\n"
        f"3️⃣ Send *exactly ₹{inr_amount:.0f}*\n"
        f"4️⃣ Come back and tap *✅ I Paid*\n\n"
        f"⏳ Expires in *{time_left}*"
    )


def _upi_qr(upi_id: str, name: str, amount: float):
    """BytesIO PNG QR encoding a UPI intent (payee + exact amount) for scan-to-pay."""
    from urllib.parse import quote
    import qrcode, io as _io
    payload = (f"upi://pay?pa={quote(str(upi_id))}&pn={quote(str(name))}"
               f"&am={amount:.2f}&cu=INR&tn={quote('Global Provider Shop Top-Up')}")
    buf = _io.BytesIO()
    qrcode.make(payload).save(buf, format="PNG")
    buf.seek(0)
    return buf


# ── Entry point ───────────────────────────────────────────────────────────────

async def start_upi_payment(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    method_id: int,
    credits: int,
    display: str,
    purpose: str = "wallet",
    product_id: int = None,
    qty: int = 1,
):
    """Called when user taps Pay via UPI."""
    chat_id = query.message.chat_id
    uid     = query.from_user.id

    # ── Unique INR amount: pay == credit, and IMAP can't cross-match two ₹X payers ──
    import imap_verify
    db.release_pay_amount(uid)                       # drop any stale reservation
    base_inr   = int(round(float(credits)))
    uniq_inr   = int(imap_verify.unique_amount(base_inr, "upi", db.active_pay_amounts("upi")))
    db.reserve_pay_amount(uid, "upi", uniq_inr,
                          method_id=method_id, credits=uniq_inr,
                          display=f"₹{uniq_inr}", purpose=purpose,
                          product_id=product_id, product_qty=qty)
    credits    = uniq_inr                            # 1 credit = ₹1 → pay == credit
    display    = f"₹{uniq_inr}"
    inr_amount = float(uniq_inr)

    # ── Popup the exact unique amount so the customer pays precisely this ──
    try:
        await query.answer(
            f"💸  PAY EXACTLY  💸\n\n"
            f"      🪙  ₹{uniq_inr}  🪙\n\n"
            f"✅ Pay this exact amount — it auto-verifies instantly ⚡",
            show_alert=True)
    except Exception:
        pass

    # ── UPI ID from the selected payment method ──
    pm     = db.get_payment_method(method_id)
    upi_id = pm["value"] if pm and pm.get("value") else ""

    # Tappable "Pay via UPI App" button — only when enabled on this method (admin toggle).
    pay_url = _upi_pay_url(upi_id, inr_amount) if (pm and pm.get("upi_link_on")) else None

    # Save state
    context.user_data.update({
        "upi_step":        "waiting_paid",
        "upi_credits":     credits,
        "upi_display":     display,
        "upi_purpose":     purpose,
        "upi_product_id":  product_id,
        "upi_qty":         qty,
        "upi_method_id":   method_id,
        "upi_started_at":  time.time(),
        "upi_id":          upi_id,
        "upi_inr_amount":  inr_amount,
    })

    # Delete old message
    try:
        await query.message.delete()
    except Exception:
        pass

    # ── Scan-to-pay UPI QR (encodes the payee + the exact unique amount) ──
    is_photo = False
    sent     = None
    try:
        sent = await context.bot.send_photo(
            chat_id=chat_id,
            photo=_upi_qr(upi_id, UPI_NAME, inr_amount),
            caption=_caption(upi_id, inr_amount, display),
            parse_mode="Markdown",
            reply_markup=_keyboard(pay_url=pay_url),
        )
        is_photo = True
    except Exception:
        sent = None
    if sent is None:
        try:
            sent = await context.bot.send_message(
                chat_id=chat_id,
                text=_caption(upi_id, inr_amount, display),
                parse_mode="Markdown",
                reply_markup=_keyboard(pay_url=pay_url),
            )
        except Exception as e:
            await context.bot.send_message(
                chat_id,
                f"❌ Payment setup failed: {e}\nContact admin.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🏠 Home", callback_data="user_home")]
                ])
            )
            return
    context.user_data["upi_msg_id"]   = sent.message_id
    context.user_data["upi_is_photo"] = is_photo
    track_pay_screen(context, sent)
    task = asyncio.create_task(
        _countdown(chat_id, sent.message_id, upi_id, inr_amount, display, context, is_photo, pay_url)
    )
    context.user_data["upi_timer_task"] = task


# ── Countdown ─────────────────────────────────────────────────────────────────

async def _countdown(chat_id, msg_id, upi_id, inr_amount, display, context, is_photo=False, pay_url=None):
    async def _edit(body, kb):
        if is_photo:
            await context.bot.edit_message_caption(
                chat_id=chat_id, message_id=msg_id, caption=body,
                parse_mode="Markdown", reply_markup=kb)
        else:
            await context.bot.edit_message_text(
                chat_id=chat_id, message_id=msg_id, text=body,
                parse_mode="Markdown", reply_markup=kb)
    ticks = [
        (9 * 60, "9 minutes"), (8 * 60, "8 minutes"), (7 * 60, "7 minutes"),
        (6 * 60, "6 minutes"), (5 * 60, "5 minutes"), (4 * 60, "4 minutes"),
        (3 * 60, "3 minutes"), (2 * 60, "2 minutes"), (1 * 60, "1 minute"),
    ]
    start = time.time()

    for wait_secs, label in ticks:
        sleep_for = wait_secs - (time.time() - start)
        if sleep_for > 0:
            try:
                await asyncio.sleep(sleep_for)
            except asyncio.CancelledError:
                return
        try:
            await _edit(_caption(upi_id, inr_amount, display, label), _keyboard(pay_url=pay_url))
        except asyncio.CancelledError:
            return
        except Exception:
            pass

    remaining = TIMER_SECS - (time.time() - start)
    if remaining > 0:
        try:
            await asyncio.sleep(remaining)
        except asyncio.CancelledError:
            return

    # Expired — keep the reservation (so 'verify now' can still match a late payment).
    try:
        await _edit(
            "⏱ *PAYMENT WINDOW CLOSED*\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "We stopped auto-checking this payment.\n\n"
            "If you've *already paid*, tap below and we'll check again 👇",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ I already paid — verify", callback_data="pay_verify_now")],
                [InlineKeyboardButton("🔁 New payment", callback_data="pay_topup_menu"),
                 InlineKeyboardButton("🏠 Home", callback_data="user_home")]]),
        )
    except Exception:
        pass

    context.user_data.pop("upi_step", None)
    try:
        db.mark_reservation_expired(chat_id)
    except Exception:
        pass


# ── I Paid handler ────────────────────────────────────────────────────────────

class _AutoQuery:
    """Minimal shim so payment.approve_payment can run without an admin callback query."""
    def __init__(self):
        self.from_user = type("U", (), {"id": 0})()
        self.message = type("M", (), {"photo": None})()
    async def answer(self, *a, **k):
        return None
    async def edit_message_text(self, *a, **k):
        return None
    async def edit_message_caption(self, *a, **k):
        return None


async def _auto_approve_upi(query, context, matched):
    """Payment confirmed via IMAP — create the request and approve it through the
    same path admins use (so crediting / delivery is identical)."""
    db.mark_email_used(matched["ref"])
    uid        = query.from_user.id
    credits    = context.user_data.get("upi_credits", 0)
    display    = context.user_data.get("upi_display", fmt_price(credits))
    purpose    = context.user_data.get("upi_purpose", "wallet")
    product_id = context.user_data.get("upi_product_id")
    qty        = context.user_data.get("upi_qty", 1)
    method_id  = context.user_data.get("upi_method_id")
    _clear_upi_state(context)
    db.release_pay_amount(uid)
    try:
        await query.message.delete()
    except Exception:
        pass
    rid = db.create_payment_request(
        uid=uid, method_id=method_id,
        amount_credits=credits, amount_display=display,
        purpose=purpose, product_id=product_id, product_qty=qty,
    )
    db.update_payment_request(rid, txn_id="UPI-AUTO-" + str(matched["ref"])[:24])
    import payment as pay_mod
    await pay_mod.approve_payment(_AutoQuery(), context, rid)
    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(
                aid, "⚡ AUTO-VERIFIED via IMAP — Request #" + str(rid) + "\nAmount: " + str(display))
        except Exception:
            pass


async def handle_upi_paid_button(query, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("upi_step") != "waiting_paid":
        await query.answer("❌ No active UPI payment session.", show_alert=True)
        return

    task = context.user_data.pop("upi_timer_task", None)
    if task and not task.done():
        task.cancel()

    # ── IMAP auto-verify (Gmail app password) before the manual screenshot fallback ──
    try:
        import imap_verify
    except Exception:
        imap_verify = None
    if imap_verify and imap_verify.configured():
        try:
            await query.answer("🔍 Verifying your payment…")
        except Exception:
            pass
        _inr      = context.user_data.get("upi_inr_amount", 0)
        _is_photo = context.user_data.get("upi_is_photo", False)
        _chat     = query.message.chat_id
        _mid      = query.message.message_id

        async def _status(body):
            # Live "verifying" status shown on the payment message (caption if it's
            # a QR photo, else text). No buttons, so it can't be re-tapped mid-check.
            try:
                if _is_photo:
                    await context.bot.edit_message_caption(
                        chat_id=_chat, message_id=_mid, caption=body, parse_mode="Markdown")
                else:
                    await context.bot.edit_message_text(
                        chat_id=_chat, message_id=_mid, text=body, parse_mode="Markdown")
            except Exception:
                pass

        # 4 tries, 30s apart (~2 min) before falling back to a manual screenshot.
        ATTEMPTS, WAIT = 4, 30
        _matched = None
        for _attempt in range(ATTEMPTS):
            _bar  = "🟩" * (_attempt + 1) + "⬜" * (ATTEMPTS - _attempt - 1)
            _note = "final check…" if _attempt == ATTEMPTS - 1 else f"next check in ~{WAIT}s…"
            await _status(
                f"🔍 *VERIFYING YOUR PAYMENT…*\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"💰 Amount: *₹{_inr:.0f}*\n\n"
                f"⏳ Auto-checking your bank / UPI email\n"
                f"{_bar}   ({_attempt + 1}/{ATTEMPTS})\n"
                f"{_note}\n\n"
                f"🔔 Please wait — don't close this screen.\n"
                f"_If we can't find it, we'll ask for a screenshot._"
            )
            try:
                _loop = asyncio.get_event_loop()
                _matched = await _loop.run_in_executor(
                    None, lambda: imap_verify.check_payment(_inr, "upi", 20, set(db.used_email_refs())))
            except Exception:
                _matched = None
            if _matched:
                break
            if _attempt < ATTEMPTS - 1:
                try:
                    await asyncio.sleep(WAIT)
                except asyncio.CancelledError:
                    break
        if _matched:
            await _auto_approve_upi(query, context, _matched)
            return

    context.user_data["upi_step"] = "screenshot"

    try:
        await query.answer()
    except Exception:
        pass

    chat_id = query.message.chat_id

    try:
        await query.message.delete()
    except Exception:
        pass

    upi_id     = context.user_data.get("upi_id", "")
    inr_amount = context.user_data.get("upi_inr_amount", 0)
    display    = context.user_data.get("upi_display", "")

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"📸 *SEND PAYMENT SCREENSHOT*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"✅ Great! Almost done.\n\n"
            f"Please send a *screenshot* of your completed UPI payment.\n\n"
            f"💰 Amount paid: *₹{inr_amount:.0f}* ({display})\n"
            f"🏷 UPI ID: `{upi_id}`\n\n"
            f"_Make sure the amount and UTR/reference number are clearly visible._"
        ),
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Cancel", callback_data="upi_cancel")],
        ]),
    )


# ── Screenshot handler ────────────────────────────────────────────────────────

async def handle_upi_screenshot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if context.user_data.get("upi_step") != "screenshot":
        return False

    photo = update.message.photo[-1] if update.message.photo else None
    doc   = update.message.document   if update.message.document else None
    if not photo and not doc:
        return False

    uid        = update.effective_user.id
    credits    = context.user_data.get("upi_credits", 0)
    display    = context.user_data.get("upi_display", fmt_price(credits))
    purpose    = context.user_data.get("upi_purpose", "wallet")
    product_id = context.user_data.get("upi_product_id")
    qty        = context.user_data.get("upi_qty", 1)
    method_id  = context.user_data.get("upi_method_id")
    upi_id     = context.user_data.get("upi_id", "")
    inr_amount = context.user_data.get("upi_inr_amount", credits)
    file_id    = photo.file_id if photo else doc.file_id

    if not method_id:
        return False

    rid = db.create_payment_request(
        uid=uid, method_id=method_id,
        amount_credits=credits, amount_display=display,
        purpose=purpose, product_id=product_id, product_qty=qty,
    )
    db.update_payment_request(rid, txn_id="UPI-Manual", screenshot_file_id=file_id)
    _clear_upi_state(context)
    db.release_pay_amount(uid)

    u   = db.get_user(uid)
    fn  = u["first_name"] if u else str(uid)
    un  = u.get("username", "N/A") if u else "N/A"
    purpose_label = "💳 WALLET TOP-UP" if purpose == "wallet" else "🛒 PRODUCT PAYMENT"

    # Confirm to user
    await update.message.reply_text(
        f"✅ *PAYMENT SUBMITTED!*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 Request #{rid}\n"
        f"💰 Amount: ₹{inr_amount:.0f} ({display})\n"
        f"📸 Screenshot received ✅\n\n"
        f"⏳ Admin will verify and approve shortly.\n"
        f"You will be notified once approved!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Home", callback_data="user_home")],
        ]),
    )

    # Notify admins
    admin_text = (
        f"💰 *NEW UPI PAYMENT #{rid}*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 {fn} (@{un}) — ID: {uid}\n"
        f"📋 {purpose_label}\n"
        f"💰 Amount: ₹{inr_amount:.0f} ({display})\n"
        f"🏷 UPI ID: `{upi_id}`\n\n"
        f"📸 Screenshot below ↓"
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

    for mod in db.get_all_moderators():
        if "payments" in mod.get("permissions", ""):
            try:
                if photo:
                    await context.bot.send_photo(mod["user_id"], file_id, caption=admin_text,
                                                 reply_markup=admin_kb, parse_mode="Markdown")
                else:
                    await context.bot.send_document(mod["user_id"], file_id, caption=admin_text,
                                                    reply_markup=admin_kb, parse_mode="Markdown")
            except Exception:
                pass

    return True


# ── Cancel ────────────────────────────────────────────────────────────────────

async def handle_upi_cancel(query, context: ContextTypes.DEFAULT_TYPE):
    _clear_upi_state(context)
    db.release_pay_amount(query.from_user.id)
    try:
        await query.answer("Payment cancelled.")
    except Exception:
        pass
    chat_id = query.message.chat_id
    try:
        await query.message.delete()
    except Exception:
        pass
    await context.bot.send_message(
        chat_id=chat_id,
        text="❌ UPI payment cancelled.\n\nWhat would you like to do?",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("🛒 Shop",                  callback_data="goto_shop")],
            [InlineKeyboardButton("🏠 Home",                  callback_data="user_home")],
        ]),
    )
