"""
Payment Module v8
- UPI deep links: GPay / PhonePe / Paytm / BHIM open directly
- Wallet top-up and direct product payment
- Admin approve/reject with screenshot
"""
from telegram import Update, InlineKeyboardButton
from telegram.ext import ContextTypes
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from config import (ADMIN_IDS, ADMIN_CONTACT,
                    PAYMENT_METHOD_TYPES, PAY_PENDING, PAY_APPROVED, PAY_REJECTED, REFER_ENABLED,
                    BINANCE_PAY_LINK)
import database as db
import stock_manager as sm
import supplier_client
import update_notifier as update_posts
from helpers import fmt_price, fmt_bal, inr_to_usd, current_usd_to_inr, get_balance, track_pay_screen
import os, asyncio, html
from urllib.parse import quote

# ── State keys ──
PAY_STATE_KEYS = [
    "pay_req_id", "pay_method_id", "pay_credits", "pay_display",
    "pay_purpose", "pay_product_id", "pay_qty",
    "pay_step", "pay_txn_id",
    "pay_grant_credits", "pay_pay_display", "pay_match_amount",
]

def _clear_pay_state(ctx):
    for k in PAY_STATE_KEYS:
        ctx.user_data.pop(k, None)

# ══════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════
def _method_emoji(pm):
    t = pm.get("method_type", "custom")
    return PAYMENT_METHOD_TYPES.get(t, {}).get("emoji", "💰")

def _amount_display(credits_inr: int) -> str:
    usd = inr_to_usd(credits_inr)
    return f"₹{credits_inr} (${usd})"

def _upi_link(upi_id: str, name: str, amount_inr: int, note: str = "Global Provider Shop Payment") -> str:
    """Build standard UPI deep link that opens any UPI app."""
    pa = quote(upi_id)
    pn = quote(name)
    tn = quote(note)
    return f"upi://pay?pa={pa}&pn={pn}&am={amount_inr:.2f}&cu=INR&tn={tn}"

def _gpay_link(upi_id: str, name: str, amount_inr: int) -> str:
    """GPay intent link — opens Google Pay directly."""
    return _upi_link(upi_id, name, amount_inr)

def _phonepe_link(upi_id: str, name: str, amount_inr: int) -> str:
    """PhonePe intent link."""
    return _upi_link(upi_id, name, amount_inr)

def _paytm_link(upi_id: str, name: str, amount_inr: int) -> str:
    """Paytm UPI intent link."""
    return _upi_link(upi_id, name, amount_inr)

_BINANCE_QR_CACHE = {}
def _binance_pay_qr(link: str):
    """BytesIO PNG QR code for the Binance Pay uni-qr link (cached per link)."""
    png = _BINANCE_QR_CACHE.get(link)
    if png is None:
        import qrcode, io as _io
        buf = _io.BytesIO()
        qrcode.make(link).save(buf, format="PNG")
        png = buf.getvalue()
        _BINANCE_QR_CACHE[link] = png
    import io as _io
    return _io.BytesIO(png)

# ══════════════════════════════════════════════════════════
# STEP 1 — TOP-UP AMOUNT SELECTION
# ══════════════════════════════════════════════════════════
async def show_topup_amounts(query_or_msg, context, is_callback=True):
    presets = [100, 200, 500, 1000, 2000, 5000]
    try:
        bal = get_balance(query_or_msg.from_user.id)
    except Exception:
        bal = 0
    kb = [
        [InlineKeyboardButton("₹" + str(x), callback_data="pay_topup_amt_" + str(x)) for x in presets[:3]],
        [InlineKeyboardButton("₹" + str(x), callback_data="pay_topup_amt_" + str(x)) for x in presets[3:]],
        [InlineKeyboardButton("✏️ Custom Amount", callback_data="pay_topup_custom")],
        [InlineKeyboardButton("🎟️ Redeem Voucher", callback_data="user_redeem_voucher")],
        [InlineKeyboardButton("⬅️ Back", callback_data="user_home")],
    ]
    text = ("💳 <b>Deposit</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💰 Wallet balance: " + fmt_bal(bal) + "\n\n"
            "Choose an amount to add to your wallet:\n"
            "<i>1 USD ≈ ₹" + str(current_usd_to_inr()) + " · pay via UPI or crypto</i>")
    if is_callback:
        sent = await query_or_msg.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
    else:
        sent = await query_or_msg.reply_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
    track_pay_screen(context, sent)


# ══════════════════════════════════════════════════════════
# STEP 2 — SELECT PAYMENT METHOD
# ══════════════════════════════════════════════════════════
async def show_payment_methods(q, context, credits, display,
                                purpose="wallet", product_id=None, qty=1):
    """Show available payment methods."""
    methods = db.get_payment_methods(active_only=True)
    if not methods:
        await q.edit_message_text(
            "⚠️ No payment methods configured.\n\nContact admin to add credits manually.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"📞 Contact Admin", url=f"https://t.me/{ADMIN_CONTACT}")],
                [InlineKeyboardButton("◀ Back", callback_data="user_home")],
            ]))
        return

    context.user_data["pay_credits"]    = credits
    context.user_data["pay_display"]    = display
    context.user_data["pay_purpose"]    = purpose
    context.user_data["pay_product_id"] = product_id
    context.user_data["pay_qty"]        = qty

    purpose_label = "Wallet Top-Up" if purpose == "wallet" else "Product Payment"
    text = ("💳 <b>How would you like to pay?</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💰 Amount: <b>" + html.escape(str(display)) + "</b>\n"
            "📋 Purpose: " + purpose_label + "\n\n"
            "Pick a method below 👇")
    kb = []
    import imap_verify
    _p = "w" if purpose == "wallet" else "p"
    for m in methods:
        emoji = _method_emoji(m)
        _tag = " (Auto)" if imap_verify.provider_for(m.get("method_type")) else " (Manual)"
        # Carry the amount in the callback so a tap is self-contained even when the
        # session state was cleared or replaced (prevents the ₹0 → 0.01 USDT bug).
        kb.append([InlineKeyboardButton(
            f"{emoji} {m['display_name']}{_tag}",
            callback_data=f"pay_method_{m['id']}_{int(credits)}_{_p}_{product_id or 0}_{qty}")])
    kb.append([
        InlineKeyboardButton("⬅️ Back", callback_data="user_recharge" if purpose == "wallet" else "goto_shop"),
        InlineKeyboardButton("🏠 Home", callback_data="user_home")])
    sent = await q.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(kb))
    track_pay_screen(context, sent)


# ══════════════════════════════════════════════════════════
# STEP 3 — SHOW PAYMENT DETAILS + UPI DEEP LINKS
# ══════════════════════════════════════════════════════════
async def show_payment_details(q, context, method_id):
    """Show payment address with UPI deep links / copy text."""
    pm = db.get_payment_method(method_id)
    if not pm:
        await q.edit_message_text("❌ Payment method not found.")
        return

    context.user_data["pay_method_id"] = method_id
    context.user_data["pay_step"]      = "txn"

    credits     = context.user_data.get("pay_credits", 0)
    display     = context.user_data.get("pay_display", fmt_price(credits))
    method_type = pm.get("method_type", "custom")
    value       = pm.get("value", "")
    extra_note  = f"\n\n⚠️ {pm['extra_note']}" if pm.get("extra_note") else ""
    emoji       = _method_emoji(pm)

    # ── Unique USDT amount (Binance / USDT BEP20 / TRC20): pay == credit, and IMAP
    #    can't cross-match two senders of the same value. Popup the exact figure.
    #    (user_callback no longer pre-answers pay_method_ taps, so we answer here.) ──
    import imap_verify
    uid = q.from_user.id
    if imap_verify.provider_for(method_type) == "binance":
        rate     = current_usd_to_inr() or 1
        db.release_pay_amount(uid)
        usd_base = round(float(credits) / rate, 2)
        usd_uniq = imap_verify.unique_amount(usd_base, "binance", db.active_pay_amounts("binance"))
        grant    = int(round(usd_uniq * rate))                 # pay == credit
        display  = f"{usd_uniq:.2f} USDT (≈₹{grant})"          # shown on this screen only
        # Keep pay_credits / pay_display as the untouched base so "Change Method"
        # never compounds the offset; the verify/credit step reads the keys below.
        context.user_data["pay_grant_credits"] = grant
        context.user_data["pay_pay_display"]   = display
        context.user_data["pay_match_amount"]  = usd_uniq      # exact amount IMAP looks for
        copy_amt = f"{usd_uniq:.2f}"
        db.reserve_pay_amount(uid, "binance", usd_uniq,
                              method_id=context.user_data.get("pay_method_id"),
                              credits=grant, display=display,
                              purpose=context.user_data.get("pay_purpose", "wallet"),
                              product_id=context.user_data.get("pay_product_id"),
                              product_qty=context.user_data.get("pay_qty", 1))
        try:
            await q.answer(
                f"💸  SEND EXACTLY  💸\n\n"
                f"      🪙  {usd_uniq:.2f} USDT  🪙\n\n"
                f"✅ Send this exact amount — it auto-verifies instantly ⚡",
                show_alert=True)
        except Exception:
            pass
    else:
        copy_amt = None
        context.user_data["pay_grant_credits"] = credits
        context.user_data["pay_pay_display"]   = display
        context.user_data.pop("pay_match_amount", None)
        try:
            await q.answer()
        except Exception:
            pass

    # Build text + buttons based on method type
    if method_type in ("upi_id", "upi_qr"):
        # ── UPI Payment ──
        upi_id   = value
        upi_name = pm["display_name"].replace("UPI — ", "").replace("UPI - ", "").strip()
        amount   = credits  # credits = INR amount

        upi_deep = _upi_link(upi_id, upi_name, amount)

        text = (
            f"💳 UPI PAYMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💰 Amount: {display}\n"
            f"📱 UPI ID: `{upi_id}`\n"
            f"👤 Name: {upi_name}{extra_note}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👇 Open your UPI app and pay:\n"
            f"(Buttons open app directly on mobile)\n\n"
            f"After paying, type your *UTR/TXN ID* below:"
        )
        kb = [
            # UPI deep links — open app directly on mobile
            [InlineKeyboardButton("💚 Open GPay",     url=upi_deep),
             InlineKeyboardButton("💜 Open PhonePe",  url=upi_deep)],
            [InlineKeyboardButton("🔵 Open Paytm",    url=upi_deep),
             InlineKeyboardButton("🟠 Open BHIM",     url=upi_deep)],
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pay_cancel")],
        ]
        # Send as photo if QR image exists
        if method_type == "upi_qr" and pm.get("image_file") and os.path.exists(pm["image_file"]):
            try:
                await q.message.delete()
                await context.bot.send_photo(
                    q.from_user.id,
                    open(pm["image_file"], "rb"),
                    caption=text,
                    reply_markup=InlineKeyboardMarkup(kb),
                    parse_mode="Markdown")
                return
            except:
                pass
        try:
            await q.edit_message_text(
                text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
        except:
            await context.bot.send_message(
                q.from_user.id, text,
                reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

    elif method_type == "binance":
        # ── Binance Pay ──
        text = (
            f"🟡 *BINANCE PAY*\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💸 *Send EXACTLY this amount:*\n"
            f"👉  `{usd_uniq:.2f}`  USDT   (≈ ₹{grant})\n"
            f"      ⤷ tap the amount to copy 📋\n\n"
            f"🆔 *Binance Pay ID:*\n`{value}`{extra_note}\n"
            f"      ⤷ tap to copy 📋\n\n"
            f"📲 *Steps:*\n"
            f"1️⃣ Open Binance → Pay → Send\n"
            f"2️⃣ Enter the Pay ID above\n"
            f"3️⃣ Send *exactly* `{usd_uniq:.2f}` USDT\n\n"
            f"⚡ Auto-verifies in seconds.\n"
            f"After paying, type your *Order/TXN ID* below:"
        )
        # Per-method pay link (admin panel) takes priority over the BINANCE_PAY_LINK env var.
        _pay_link = (pm.get("pay_link") or "").strip() or BINANCE_PAY_LINK
        kb = []
        if _pay_link:
            kb.append([InlineKeyboardButton("💳 Open Binance App", url=_pay_link)])
        kb += [
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pay_cancel")],
        ]
        # Scan-to-pay photo: an admin-uploaded QR image takes priority; otherwise a
        # QR generated from the pay link. Falls back to text on any error.
        _img_file   = pm.get("image_file")
        _has_upload = bool(_img_file and os.path.exists(_img_file))
        if _has_upload or _pay_link:
            try:
                await q.message.delete()
            except Exception:
                pass
            try:
                if _has_upload:
                    with open(_img_file, "rb") as _f:
                        sent = await context.bot.send_photo(
                            q.from_user.id, _f, caption=text,
                            reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
                else:
                    sent = await context.bot.send_photo(
                        q.from_user.id, _binance_pay_qr(_pay_link),
                        caption=text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
                track_pay_screen(context, sent)
                return
            except Exception:
                pass
        try:
            sent = await q.edit_message_text(
                text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
            track_pay_screen(context, sent)
        except:
            sent = await context.bot.send_message(
                q.from_user.id, text,
                reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
            track_pay_screen(context, sent)

    elif method_type in ("usdt_bep20", "usdt_trc20", "btc", "ltc", "eth"):
        # ── Crypto wallet ──
        network_warn = {
            "usdt_bep20": "⚠️ BNB Smart Chain (BEP20) ONLY",
            "usdt_trc20": "⚠️ TRON (TRC20) ONLY",
            "btc":        "⚠️ Bitcoin network ONLY",
            "ltc":        "⚠️ Litecoin network ONLY",
            "eth":        "⚠️ Ethereum network ONLY",
        }.get(method_type, "")

        text = (
            f"{emoji} *CRYPTO PAYMENT*\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💸 *Send EXACTLY:*  {display}\n"
            + (f"👉  `{copy_amt}`  USDT — ⤷ tap to copy 📋\n\n" if copy_amt else "\n")
            + f"💳 Method: {pm['display_name']}\n\n"
            f"📋 *Wallet Address:*\n`{value}`\n"
            f"      ⤷ tap to copy 📋\n\n"
            f"{network_warn}{extra_note}\n\n"
            f"📲 *Steps:*\n"
            f"1️⃣ Copy the wallet address above\n"
            f"2️⃣ Open your wallet / exchange\n"
            f"3️⃣ Send the *exact* amount\n\n"
            f"⚡ After sending, type your *TXN/Hash ID* below:"
        )
        kb = [
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pay_cancel")],
        ]

        # Show QR if set
        if pm.get("image_file") and os.path.exists(pm["image_file"]):
            try:
                await q.message.delete()
                await context.bot.send_photo(
                    q.from_user.id,
                    open(pm["image_file"], "rb"),
                    caption=text,
                    reply_markup=InlineKeyboardMarkup(kb),
                    parse_mode="Markdown")
                return
            except:
                pass
        try:
            await q.edit_message_text(
                text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
        except:
            await context.bot.send_message(
                q.from_user.id, text,
                reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")

    elif method_type == "paypal":
        # ── PayPal ──
        paypal_url = value if value.startswith("http") else f"https://{value}"
        text = (
            f"💙 PAYPAL PAYMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💰 Amount: {display}\n\n"
            f"Steps:\n"
            f"1️⃣ Tap 'Open PayPal' below\n"
            f"2️⃣ Send the amount as Friends & Family\n"
            f"   (avoids extra fees)\n"
            f"3️⃣ Add note: Global Provider Shop Payment{extra_note}\n\n"
            f"After paying, type your *PayPal Order ID* below:"
        )
        kb = [
            [InlineKeyboardButton("💙 Open PayPal",           url=paypal_url)],
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pay_cancel")],
        ]
        try:
            await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
        except:
            await context.bot.send_message(
                q.from_user.id, text, reply_markup=InlineKeyboardMarkup(kb))

    else:
        # ── Generic / Custom ──
        text = (
            f"{emoji} PAYMENT\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💰 Amount: {display}\n"
            f"💳 Method: {pm['display_name']}\n\n"
            f"{value}{extra_note}\n\n"
            f"After paying, type your *TXN/Reference ID* below:"
        )
        kb = [
            [InlineKeyboardButton("🔄 Choose Another Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("❌ Cancel",                callback_data="pay_cancel")],
        ]
        try:
            await q.edit_message_text(
                text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")
        except:
            await context.bot.send_message(
                q.from_user.id, text,
                reply_markup=InlineKeyboardMarkup(kb), parse_mode="Markdown")


# ══════════════════════════════════════════════════════════
# STEP 4 — TXN ID
# ══════════════════════════════════════════════════════════
async def handle_payment_txn_id(update, context):
    """User sent TXN ID → ask for screenshot."""
    txn = update.message.text.strip()
    if not txn:
        await update.message.reply_text("❌ Please send a valid transaction ID.")
        return True

    context.user_data["pay_txn_id"] = txn

    # ── IMAP auto-verify (Binance / USDT BEP20 / USDT TRC20) ──
    import imap_verify
    _mid = context.user_data.get("pay_method_id")
    _pm = db.get_payment_method(_mid) if _mid else None
    _mtype = _pm.get("method_type") if _pm else None
    if imap_verify.provider_for(_mtype) == "binance" and imap_verify.configured():
        _exp = context.user_data.get("pay_match_amount") or imap_verify.expected_amount(_mtype, context.user_data.get("pay_credits", 0))
        try: await update.message.reply_text("🔍 Verifying your payment…")
        except Exception: pass
        try:
            _loop = asyncio.get_event_loop()
            _used = set(db.used_email_refs())
            _matched = await _loop.run_in_executor(None, lambda: imap_verify.check_payment(_exp, "binance", 20, _used))
        except Exception:
            _matched = None
        if _matched:
            db.mark_email_used(_matched["ref"])
            _credits = context.user_data.get("pay_grant_credits", context.user_data.get("pay_credits", 0))
            _display = context.user_data.get("pay_pay_display", context.user_data.get("pay_display", fmt_price(_credits)))
            _purpose = context.user_data.get("pay_purpose", "wallet")
            _pid = context.user_data.get("pay_product_id")
            _qty = context.user_data.get("pay_qty", 1)
            _rid = db.create_payment_request(uid=update.effective_user.id, method_id=_mid,
                amount_credits=_credits, amount_display=_display, purpose=_purpose,
                product_id=_pid, product_qty=_qty)
            db.update_payment_request(_rid, txn_id="AUTO-" + str(_matched["ref"])[:24])
            _clear_pay_state(context)
            db.release_pay_amount(update.effective_user.id)
            asyncio.create_task(_del(update.message))
            await auto_approve(context, _rid)   # owner alert sent centrally from approve_payment
            return True

    context.user_data["pay_step"]   = "screenshot"

    asyncio.create_task(_del(update.message))
    await update.message.reply_text(
        f"✅ TXN ID received: `{txn}`\n\n"
        f"📸 Now send a *screenshot* of your payment as proof:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("\U0001f504 Change Method", callback_data="pay_change_method")],
            [InlineKeyboardButton("\u274c Cancel",            callback_data="pay_cancel")]]))
    return True


# ══════════════════════════════════════════════════════════
# STEP 5 — SCREENSHOT → SUBMIT TO ADMIN
# ══════════════════════════════════════════════════════════
async def handle_payment_screenshot(update, context):
    """User sent screenshot → create payment request → notify admin."""
    uid   = update.effective_user.id
    photo = update.message.photo[-1] if update.message.photo else None
    doc   = update.message.document   if update.message.document else None

    if not photo and not doc:
        return False
    if context.user_data.get("pay_step") != "screenshot":
        return False

    credits    = context.user_data.get("pay_grant_credits", context.user_data.get("pay_credits", 0))
    display    = context.user_data.get("pay_pay_display", context.user_data.get("pay_display", fmt_price(credits)))
    purpose    = context.user_data.get("pay_purpose", "wallet")
    product_id = context.user_data.get("pay_product_id")
    qty        = context.user_data.get("pay_qty", 1)
    method_id  = context.user_data.get("pay_method_id")
    txn_id     = context.user_data.get("pay_txn_id", "—")

    if not method_id:
        return False

    file_id = photo.file_id if photo else doc.file_id

    rid = db.create_payment_request(
        uid=uid, method_id=method_id,
        amount_credits=credits, amount_display=display,
        purpose=purpose, product_id=product_id, product_qty=qty)
    db.update_payment_request(rid, txn_id=txn_id, screenshot_file_id=file_id)
    _clear_pay_state(context)
    db.release_pay_amount(uid)

    asyncio.create_task(_del(update.message))
    u = db.get_user(uid)

    await update.message.reply_text(
        f"✅ PAYMENT SUBMITTED!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 Request #{rid}\n"
        f"💰 Amount: {display}\n"
        f"🔖 TXN ID: {txn_id}\n"
        f"📸 Screenshot: Received ✅\n\n"
        f"⏳ Admin will verify and approve shortly.\n"
        f"You'll be notified once approved!",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))

    # Notify admins + mods
    pm   = db.get_payment_method(method_id)
    fn   = u["first_name"] if u else "?"
    un   = u.get("username","N/A") if u else "N/A"
    plbl = "💳 WALLET TOP-UP" if purpose == "wallet" else "🛒 PRODUCT PAYMENT"
    admin_text = (
        f"💰 NEW PAYMENT #{rid}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 {fn} (@{un}) — ID:{uid}\n"
        f"📋 {plbl}\n"
        f"💰 Amount: {display}\n"
        f"💳 Method: {pm['display_name'] if pm else '?'}\n"
        f"🔖 TXN: {txn_id}\n\n"
        f"/admin → 💰 Payments to approve"
    )
    admin_kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"✅ Approve #{rid}", callback_data=f"payapprove_{rid}"),
        InlineKeyboardButton(f"❌ Reject #{rid}",  callback_data=f"payreject_{rid}"),
    ]])

    for aid in ADMIN_IDS:
        try:
            if photo:
                await context.bot.send_photo(aid, file_id, caption=admin_text, reply_markup=admin_kb)
            else:
                await context.bot.send_document(aid, file_id, caption=admin_text, reply_markup=admin_kb)
        except: pass

    for m in db.get_all_moderators():
        if "payments" in m.get("permissions",""):
            try:
                if photo:
                    await context.bot.send_photo(m["user_id"], file_id, caption=admin_text, reply_markup=admin_kb)
                else:
                    await context.bot.send_document(m["user_id"], file_id, caption=admin_text, reply_markup=admin_kb)
            except: pass

    return True


# ══════════════════════════════════════════════════════════
# ADMIN: APPROVE PAYMENT
# ══════════════════════════════════════════════════════════
class _AutoQ:
    """Minimal shim so approve_payment can run without an admin callback query."""
    def __init__(self):
        self.from_user = type("U", (), {"id": 0})()
        self.message = type("M", (), {"photo": None})()
    async def answer(self, *a, **k):
        return None
    async def edit_message_text(self, *a, **k):
        return None
    async def edit_message_caption(self, *a, **k):
        return None


async def auto_approve(context, rid):
    """Approve a payment request without an admin query (IMAP auto-verify)."""
    await approve_payment(_AutoQ(), context, rid)


async def payment_autoverify_job(context):
    """Background safety net (runs every ~60s): verify in-flight payments whose
    customer paid but never tapped 'I Paid' / typed the TXN. Re-checks each
    reservation against the Binance/UPI emails and auto-approves on match — exactly
    what the 'I Paid' path does. De-duped via claim_email_ref so it can never
    double-credit, even racing a late tap."""
    import imap_verify, logging
    _log = logging.getLogger("payment.autoverify")
    if not imap_verify.configured():
        return
    try:
        rows = db.get_verifiable_payments(window_min=15)
    except Exception:
        rows = []
    loop = asyncio.get_event_loop()
    used = set(db.used_email_refs())
    for r in rows:
        provider = r.get("provider")
        if provider not in ("binance", "upi"):
            continue
        expected = r.get("amount")
        try:
            matched = await loop.run_in_executor(
                None, lambda exp=expected, prov=provider, u=set(used):
                    imap_verify.check_payment(exp, prov, 20, u))
        except Exception:
            matched = None
        if not matched:
            continue
        ref = matched.get("ref")
        if not ref or not db.claim_email_ref(ref):   # already credited elsewhere → skip
            continue
        used.add(ref)
        uid = r["user_id"]
        try:
            rid = db.create_payment_request(
                uid=uid, method_id=r.get("method_id"),
                amount_credits=r.get("credits"),
                amount_display=r.get("display") or fmt_price(r.get("credits") or 0),
                purpose=r.get("purpose") or "wallet",
                product_id=r.get("product_id"), product_qty=r.get("product_qty") or 1)
            db.update_payment_request(rid, txn_id="AUTO-BG-" + str(ref)[:20])
            db.release_pay_amount(uid)
            await auto_approve(context, rid)
            _log.info("background auto-verify: uid=%s rid=%s amount=%s provider=%s", uid, rid, expected, provider)
        except Exception as e:
            _log.error("background auto-verify failed for uid=%s: %s", uid, e)
            continue
        # owner alert (💰 Payment received / 🛒 New order) is sent centrally from approve_payment

    # ── Expiry: reservations past the 15-min window, still unpaid → notify the customer
    # ONCE with a 'verify now' option and stop auto-checking. The reservation is kept
    # (≈1 day) so a later 'verify now' / manual check can still match the exact amount. ──
    try:
        stale = db.get_expirable_payments(min_age_min=15)
    except Exception:
        stale = []
    for r in stale:
        uid = r["user_id"]
        try:
            db.mark_reservation_expired(uid)
            await context.bot.send_message(
                uid,
                "⏱ <b>Payment window closed</b>\n\nWe stopped auto-checking this payment.\n"
                "If you've <b>already paid</b>, tap below and we'll check again 👇",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ I already paid — verify", callback_data="pay_verify_now")],
                    [InlineKeyboardButton("🔁 New payment", callback_data="pay_topup_menu")]]))
        except Exception as e:
            _log.error("expiry notice failed for uid=%s: %s", uid, e)


async def handle_verify_now(query, context):
    """'I already paid — verify' tapped after the window closed. Re-checks the
    reservation against the payment emails with a wider lookback; credits on match,
    else asks the customer to contact support (never auto-credit an unconfirmed pay)."""
    uid = query.from_user.id
    res = db.get_reservation(uid)
    if not res or res.get("credits") is None:
        try:
            await query.edit_message_text(
                "No pending payment to verify.\nIf you've paid, contact @%s with your TXN ID." % ADMIN_CONTACT,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        except Exception:
            try: await query.answer("No pending payment found.", show_alert=True)
            except Exception: pass
        return
    import imap_verify
    if not imap_verify.configured():
        try: await query.answer("Please contact support to verify.", show_alert=True)
        except Exception: pass
        return
    try: await query.answer("🔍 Checking your payment…")
    except Exception: pass
    loop = asyncio.get_event_loop()
    used = set(db.used_email_refs())
    try:
        matched = await loop.run_in_executor(
            None, lambda: imap_verify.check_payment(res["amount"], res["provider"], 45, used))
    except Exception:
        matched = None
    if matched and db.claim_email_ref(matched.get("ref")):
        rid = db.create_payment_request(
            uid=uid, method_id=res.get("method_id"), amount_credits=res.get("credits"),
            amount_display=res.get("display") or fmt_price(res.get("credits") or 0),
            purpose=res.get("purpose") or "wallet",
            product_id=res.get("product_id"), product_qty=res.get("product_qty") or 1)
        db.update_payment_request(rid, txn_id="VERIFY-" + str(matched.get("ref"))[:20])
        db.release_pay_amount(uid)
        await auto_approve(context, rid)
        try:
            await query.edit_message_text(
                "✅ Payment verified — your wallet/order has been updated. Thank you!",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        except Exception:
            pass
        # owner alert sent centrally from approve_payment
    else:
        try:
            await query.edit_message_text(
                "⏳ We haven't detected your payment yet.\n\nIf you've already paid, please contact @%s with your TXN ID and we'll add it manually." % ADMIN_CONTACT,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="user_home")]]))
        except Exception:
            pass


async def approve_payment(query, context, rid):
    pr = db.get_payment_request(rid)
    if not pr:
        await query.answer("❌ Not found.", show_alert=True); return
    if pr["status"] != "pending":
        await query.answer(f"Already {pr['status']}.", show_alert=True); return

    uid     = pr["user_id"]
    credits = pr["amount_credits"]
    purpose = pr["purpose"]
    admin   = query.from_user.id

    db.update_payment_request(rid, status="approved", handled_by=admin)

    def _edit(txt):
        _bk = InlineKeyboardMarkup([[InlineKeyboardButton("◀ Payments", callback_data="admin_payments"),
                                     InlineKeyboardButton("🏠 Admin", callback_data="admin_back")]])
        try:
            if query.message.photo:
                return query.edit_message_caption(txt, reply_markup=_bk)
            return query.edit_message_text(txt, reply_markup=_bk)
        except:
            pass

    if purpose == "wallet":
        db.add_credits(uid, credits, admin, reason=f"Payment #{rid} approved")
        u  = db.get_user(uid)
        fn = u["first_name"] if u else uid
        await update_posts.sendUpdatePost(context.bot, "deposit", {"user_id": uid, "amount": credits, "status": "approved"})
        await _edit(f"✅ Payment #{rid} APPROVED\n+{fmt_price(credits)} → {fn}\nBalance: {fmt_bal(u['credits'])}")
        try:
            import notifier, html as _h
            notifier.notify_admins("💰 <b>Payment received</b>\n+%s → %s\n💳 Balance: %s"
                                   % (fmt_price(credits), _h.escape(str(fn)), fmt_bal(u['credits'])))
        except Exception:
            pass

        # ── Trigger referral reward on first recharge ──
        ref_result = db.try_reward_referral(uid) if REFER_ENABLED else None
        if ref_result:
            ref_bonus    = ref_result["ref_bonus"]
            joined_bonus = ref_result["joined_bonus"]
            referrer_id  = ref_result["referrer_id"]
            # Notify referrer
            try:
                await context.bot.send_message(
                    referrer_id,
                    f"🎁 *Referral Bonus!*\n\n"
                    f"Your friend joined and recharged!\n"
                    f"💰 *+₹{ref_bonus} credits* added to your wallet!\n\n"
                    f"Keep sharing and keep earning! 🚀",
                    parse_mode="Markdown")
            except: pass

        try:
            bonus_line = f"\n🎁 *+₹{ref_result['joined_bonus']} referral welcome bonus included!*" if ref_result else ""
            await context.bot.send_message(
                uid,
                f"✅ PAYMENT APPROVED!\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"💰 +{fmt_price(credits)} added to your wallet!{bonus_line}\n"
                f"💳 New Balance: {fmt_bal(db.get_user(uid)['credits'])}\n\n"
                f"🛒 Use /shop to order now!",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🛒 Shop Now", callback_data="goto_shop")]]))
        except: pass

    else:
        # ── DIRECT PRODUCT PAYMENT → INSTANT AUTO-DELIVERY ──
        product_id = pr.get("product_id")
        qty        = pr.get("product_qty", 1)
        p          = db.get_product(product_id) if product_id else None
        if not p:
            await query.answer("❌ Product not found.", show_alert=True); return

        u     = db.get_user(uid)
        total = p["price"] * qty
        delivered = 0; items = []

        # Try auto-delivery first
        if str(p.get("stock_file") or "").startswith("supplier:"):
            items     = await asyncio.get_running_loop().run_in_executor(None, supplier_client.fulfill, p["stock_file"], qty)
            delivered = len(items)
        elif p["delivery_type"] == "auto" and p.get("stock_file"):
            items     = sm.pop_stock_multi(p["stock_file"], qty)
            delivered = len(items)

        # Direct product (pay-now) payments are settled EXTERNALLY — do NOT deduct the
        # wallet here (that would double-charge); the approved payment request is the payment.

        if delivered == qty and delivered > 0:
            # ✅ FULL INSTANT DELIVERY
            dtxt = "\n".join(items)
            oid  = db.create_order(uid, product_id, p["name"], total, qty, qty, dtxt, "delivered", payment_request_id=rid)
            db.update_payment_request(rid, order_id=oid)
            # Log sale
            try: db.log_sale(product_id, p["name"], uid, qty, total, "auto")
            except: pass
            order_msg = (
                f"✅ ORDER #{oid} DELIVERED INSTANTLY!\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"{p['emoji']} {p['name']} × {qty}\n\n"
                f"🔑 Your Keys/Credentials:\n<code>{dtxt}</code>\n\n"
                f"⚠️ Save these keys!\n📞 Support: @{ADMIN_CONTACT}"
            )
            await _edit(f"✅ Payment #{rid} APPROVED + DELIVERED\n{p['emoji']} {p['name']} × {qty}\n🔑 Keys sent to user!")

        elif delivered > 0:
            # Partial delivery
            dtxt = "\n".join(items)
            oid  = db.create_order(uid, product_id, p["name"], total, qty, delivered, dtxt, "pending", payment_request_id=rid)
            db.update_payment_request(rid, order_id=oid)
            try: db.log_sale(product_id, p["name"], uid, delivered, total, "partial")
            except: pass
            order_msg = (
                f"⚠️ ORDER #{oid} — PARTIAL DELIVERY\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"{p['emoji']} {p['name']} × {qty}\n"
                f"✅ {delivered}/{qty} delivered\n\n"
                f"🔑 Delivered:\n<code>{dtxt}</code>\n\n"
                f"⏳ Remaining {qty-delivered} will be delivered soon.\n"
                f"📞 Support: @{ADMIN_CONTACT}"
            )
            await _edit(f"⚠️ Payment #{rid} — Partial delivery: {delivered}/{qty}")

        else:
            # No stock — create pending order, admin delivers manually
            oid = db.create_order(uid, product_id, p["name"], total, qty, 0, None, "pending", payment_request_id=rid)
            db.update_payment_request(rid, order_id=oid)
            try: db.log_sale(product_id, p["name"], uid, qty, total, "pending")
            except: pass
            order_msg = (
                f"✅ ORDER #{oid} PLACED!\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"{p['emoji']} {p['name']} × {qty}\n"
                f"💰 Paid: {fmt_price(total)}\n\n"
                f"⚠️ Out of stock — Admin will deliver shortly.\n"
                f"📞 Support: @{ADMIN_CONTACT}"
            )
            await _edit(f"✅ Payment #{rid} approved. ⚠️ No stock — order #{oid} pending manual delivery!")

async def show_payment_detail_admin(q, context, rid):
    pr = db.get_payment_request(rid)
    if not pr:
        await edit_admin_alert(q, "❌ Not found."); return
    u  = db.get_user(pr["user_id"])
    fn = f"{u['first_name']} (@{u.get('username','?')})" if u else "?"
    pm = db.get_payment_method(pr["method_id"])
    mn = pm["display_name"] if pm else "?"
    pl = "💳 Wallet Top-up" if pr["purpose"] == "wallet" else "🛒 Product Payment"
    text = (
        f"💰 PAYMENT #{rid}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 {fn}\n"
        f"📋 {pl}\n"
        f"💰 {pr['amount_display']}\n"
        f"💳 {mn}\n"
        f"🔖 TXN: {pr.get('txn_id') or '—'}\n"
        f"📊 {pr['status'].upper()}\n"
        f"🕐 {pr['created_at']}\n"
    )
    if pr.get("product_id"):
        p = db.get_product(pr["product_id"])
        if p: text += f"📦 {p['emoji']} {p['name']} x{pr.get('product_qty',1)}\n"
    kb = []
    if pr["status"] == "pending":
        kb.append([
            InlineKeyboardButton("✅ Approve", callback_data=f"payapprove_{rid}"),
            InlineKeyboardButton("❌ Reject",  callback_data=f"payreject_{rid}"),
        ])
        if pr.get("screenshot_file_id"):
            kb.append([InlineKeyboardButton("📸 View Screenshot", callback_data=f"viewscreenshot_{rid}")])
    kb.append([InlineKeyboardButton("◀ Payments", callback_data="admin_payments")])
    kb.append([InlineKeyboardButton("◀ Admin",    callback_data="admin_back")])
    await edit_admin_alert(q, text, InlineKeyboardMarkup(kb))


async def show_admin_payments(q):
    reqs = db.get_pending_payment_requests()
    if not reqs:
        await q.edit_message_text(
            "💳 No pending payments at the moment.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀ Admin", callback_data="admin_back")],
                [InlineKeyboardButton("📋 All Payments", callback_data="admin_payments_all")],
            ])
        )
        return

    text = "💳 PENDING PAYMENTS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    rows = []
    for r in reqs[:25]:
        pm = db.get_payment_method(r["method_id"])
        mn = pm["display_name"] if pm else "?"
        text += f"#{r['id']} — {r['amount_display']} ({mn}) — {r['status'].capitalize()}\n"
        rows.append([InlineKeyboardButton(f"View #{r['id']}", callback_data=f"viewpayment_{r['id']}")])
    text += "\nSelect a payment to review:"
    rows.append([InlineKeyboardButton("📋 All Payments", callback_data="admin_payments_all")])
    rows.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))


async def show_all_payments_admin(q):
    reqs = db.get_all_payment_requests(30)
    smap = {"pending":"⏳","approved":"✅","rejected":"❌"}
    if not reqs:
        await q.edit_message_text("No payments yet.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀",callback_data="admin_back")]])); return
    text = "📋 ALL PAYMENTS (last 30)\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for r in reqs:
        ic = "💳" if r["purpose"]=="wallet" else "🛒"
        text += f"{smap.get(r['status'],'?')} {ic} #{r['id']} — {r['amount_display']}\n"
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("◀ Admin", callback_data="admin_back")]]))


# ══════════════════════════════════════════════════════════
# ADMIN: PAYMENT METHODS MANAGEMENT
# ══════════════════════════════════════════════════════════
async def show_payment_methods_admin(q):
    methods = db.get_payment_methods(active_only=False)
    text = "💳 PAYMENT METHODS\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    kb   = []
    if not methods:
        text += "No payment methods yet.\n"
    for m in methods:
        st    = "🟢" if m["active"] else "🔴"
        emoji = _method_emoji(m)
        val   = m['value'][:35] + ("…" if len(m['value'])>35 else "")
        text += f"{st} {emoji} {m['display_name']}: {val}\n"
        kb.append([InlineKeyboardButton(f"{st} {emoji} {m['display_name']}", callback_data=f"pm_view_{m['id']}")])
    kb.append([InlineKeyboardButton("➕ Add Payment Method", callback_data="pm_add_start")])
    kb.append([InlineKeyboardButton("◀ Admin", callback_data="admin_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def show_method_detail_admin(q, mid):
    m = db.get_payment_method(mid)
    if not m:
        await q.edit_message_text("❌ Not found."); return
    emoji = _method_emoji(m)
    st    = "🟢 Active" if m["active"] else "🔴 Inactive"
    text  = (
        f"💳 {emoji} {m['display_name']}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📋 Type: {m['method_type']}\n"
        f"💰 Value: {m['value']}\n"
        f"📝 Note: {m.get('extra_note') or '—'}\n"
        f"🖼 QR: {'✅ Set' if m.get('image_file') else '❌ Not set'}\n"
        f"🔗 Pay Link: {m.get('pay_link') or '—'}\n"
        f"📊 Status: {st}\n"
    )
    _is_upi = m["method_type"] in ("upi_id", "upi_qr")
    if _is_upi:
        text += f"⚡ UPI Pay Button: {'🟢 ON' if m.get('upi_link_on') else '🔴 OFF'}\n"
    toggle_label = "🔴 Disable" if m["active"] else "🟢 Enable"
    kb = [
        [InlineKeyboardButton("✏️ Edit Value",    callback_data=f"pm_editval_{mid}"),
         InlineKeyboardButton("📝 Edit Note",     callback_data=f"pm_editnote_{mid}")],
        [InlineKeyboardButton("🖼 Set QR Image",  callback_data=f"pm_setqr_{mid}"),
         InlineKeyboardButton("🔗 Set Pay Link",  callback_data=f"pm_editlink_{mid}")],
    ]
    if _is_upi:
        kb.append([InlineKeyboardButton(
            "🔴 Disable UPI Pay Button" if m.get("upi_link_on") else "⚡ Enable UPI Pay Button",
            callback_data=f"pm_upilink_{mid}")])
    kb += [
        [InlineKeyboardButton(toggle_label,       callback_data=f"pm_toggle_{mid}"),
         InlineKeyboardButton("🗑 Delete",         callback_data=f"pm_delete_{mid}")],
        [InlineKeyboardButton("◀ Methods",        callback_data="admin_paymethods")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))


async def edit_admin_alert(q, text, reply_markup=None):
    """Edit an admin payment alert in place. These alerts are sent as a photo/
    document with the details in the CAPTION (see upi_payment / paypal_gmail), so a
    plain edit_message_text() raises 'no text in the message to edit' on them. Edit
    the caption for media messages and the text for plain ones, falling back to just
    swapping the buttons if the edit is rejected."""
    try:
        if getattr(q, "message", None) is not None and q.message.text is None:
            return await q.edit_message_caption(caption=text, reply_markup=reply_markup)
        return await q.edit_message_text(text, reply_markup=reply_markup)
    except Exception:
        try:
            return await q.edit_message_reply_markup(reply_markup=reply_markup)
        except Exception:
            return None


async def prompt_reject_reason(q, context, rid):
    context.user_data["rejecting_payment_rid"] = rid
    await edit_admin_alert(q,
        f"❌ REJECT PAYMENT #{rid}\n\nSelect reason or type custom:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⚡ Wrong TXN ID",       callback_data=f"payreject_reason_{rid}_txn")],
            [InlineKeyboardButton("⚡ Amount Mismatch",    callback_data=f"payreject_reason_{rid}_amount")],
            [InlineKeyboardButton("⚡ Unclear Screenshot", callback_data=f"payreject_reason_{rid}_screenshot")],
            [InlineKeyboardButton("✏️ Custom Reason",      callback_data=f"payreject_reason_{rid}_custom")],
            [InlineKeyboardButton("◀ Cancel",             callback_data=f"viewpayment_{rid}")],
        ]))


async def reject_payment(query, context, rid, reason):
    """Reject a pending payment request (the preset-reason path from the admin alert).
    Mirrors the inline custom-reason rejection in admin_panel: mark the request
    rejected with the reason as the admin note and DM the user. The admin alert is a
    photo/document caption, so edit it via edit_admin_alert (not edit_message_text)."""
    pr = db.get_payment_request(rid)
    if not pr:
        await query.answer("❌ Not found.", show_alert=True); return
    if pr["status"] != PAY_PENDING:
        await query.answer(f"Already {pr['status']}.", show_alert=True); return

    admin = query.from_user.id
    db.update_payment_request(rid, status=PAY_REJECTED, handled_by=admin, admin_note=reason)
    context.user_data.pop("rejecting_payment_rid", None)

    u  = db.get_user(pr["user_id"])
    fn = u["first_name"] if u else pr["user_id"]
    await edit_admin_alert(query, f"❌ Payment #{rid} REJECTED\nReason: {reason}\n{fn} notified.",
        InlineKeyboardMarkup([[InlineKeyboardButton("◀ Payments", callback_data="admin_payments"),
                               InlineKeyboardButton("🏠 Admin", callback_data="admin_back")]]))
    try:
        await context.bot.send_message(
            pr["user_id"],
            f"❌ PAYMENT #{rid} REJECTED\n\nReason: {reason}\n\nContact @{ADMIN_CONTACT} for help.")
    except Exception:
        pass


# ══════════════════════════════════════════════════════════
# INTERNAL
# ══════════════════════════════════════════════════════════
async def _del(msg):
    await asyncio.sleep(1)
    try: await msg.delete()
    except: pass
