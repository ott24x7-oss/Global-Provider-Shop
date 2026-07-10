"""
Helpers v7 — INR-first pricing, auto-delete utilities
"""
import asyncio
from telegram import Message
import database as db
from config import AUTO_DELETE_SUCCESS_MSG, AUTO_DELETE_ERROR_MSG, AUTO_DELETE_COMMAND_MSG, INR_TO_USD, USD_PER_INR, ADMIN_IDS, ADMIN_UNLIMITED_BALANCE

def current_usd_to_inr() -> float:
    try:
        return float(db.get_setting("usd_to_inr", INR_TO_USD))
    except Exception:
        return INR_TO_USD

def current_inr_to_usd() -> float:
    try:
        rate = current_usd_to_inr()
        return round(1.0 / rate, 6)
    except Exception:
        return round(1.0 / INR_TO_USD, 6)

def inr_to_usd(inr) -> float:
    """Convert INR to USD."""
    rate = current_usd_to_inr()
    return round(float(inr) / rate, 4)

def usd_to_inr(usd: float) -> float:
    """Convert USD to INR."""
    rate = current_usd_to_inr()
    return round(float(usd) * rate, 2)

def fmt_inr(amount_inr) -> str:
    """Format INR amount — whole rupees show as ₹X, fractional as ₹X.XX"""
    amt = float(amount_inr)
    if amt == int(amt):
        return f"₹{int(amt):,}"
    return f"₹{amt:,.2f}"

def fmt_usd(amount_inr) -> str:
    """Format USD from INR amount."""
    usd = inr_to_usd(float(amount_inr))
    if usd >= 0.01:
        return f"${usd:.2f}"
    return f"${usd:.4f}"

def fmt_price(amount_inr) -> str:
    """Show price in both INR and USD — used for OTT product prices."""
    return f"{fmt_inr(amount_inr)} (≈{fmt_usd(amount_inr)})"

def fmt_inr_only(amount_inr) -> str:
    """INR only — for totals inside sentences."""
    return fmt_inr(amount_inr)

def fmt_bal(amount_inr) -> str:
    """Wallet balance — INR + USD."""
    return fmt_price(amount_inr)

# Admins keep an effectively-unlimited wallet when ADMIN_UNLIMITED_BALANCE is on.
ADMIN_UNLIMITED_CREDITS = 999999

def get_balance(uid) -> int:
    """Single source of truth for a user's wallet balance.

    Every panel must read the balance through this function so the figure can never
    diverge between screens. Admins on ADMIN_UNLIMITED_BALANCE always report the
    unlimited figure; everyone else gets their real stored credits.
    """
    if ADMIN_UNLIMITED_BALANCE and uid in ADMIN_IDS:
        return ADMIN_UNLIMITED_CREDITS
    u = db.get_user(uid)
    return u["credits"] if u else 0


# ── Single-active-payment-screen tracking ──
# Inline navigation already replaces messages in place, but a reply-keyboard or
# command re-entry (Deposit / Balance / Home …) sends a NEW message and leaves the
# open payment screen behind as a duplicate. Track the active screen so those
# entry points can delete it first.
def track_pay_screen(context, msg):
    """Remember the message id of the payment screen we just showed."""
    mid = getattr(msg, "message_id", None)
    if mid:
        context.user_data["pay_msg_id"] = mid

async def clear_pay_screen(context, chat_id):
    """Delete the user's last tracked payment-flow message, if any, so a menu/command
    re-entry doesn't leave a duplicate payment page behind."""
    prev = context.user_data.pop("pay_msg_id", None)
    if prev:
        try:
            await context.bot.delete_message(chat_id, prev)
        except Exception:
            pass

async def auto_delete(msg: Message, delay: int):
    if delay <= 0: return
    await asyncio.sleep(delay)
    try: await msg.delete()
    except: pass

async def delete_msg(msg: Message):
    try: await msg.delete()
    except: pass

async def delete_after(msg: Message, delay: int = AUTO_DELETE_COMMAND_MSG):
    if delay > 0:
        asyncio.create_task(auto_delete(msg, delay))

async def safe_edit(q, text, reply_markup=None, parse_mode=None):
    """Edit message, silently ignore MessageNotModified errors."""
    try:
        await q.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception as e:
        if "Message is not modified" in str(e) or "message is not modified" in str(e):
            pass


# ══════════════════════════════════════════════════════════
# NAVIGATION HISTORY (Back button system)
# ══════════════════════════════════════════════════════════
NAV_HISTORY_KEY = "_nav_history"
MAX_HISTORY     = 10

def nav_push(context, page: str):
    """Push current page to navigation history."""
    hist = context.user_data.setdefault(NAV_HISTORY_KEY, [])
    if not hist or hist[-1] != page:
        hist.append(page)
        if len(hist) > MAX_HISTORY:
            hist.pop(0)

def nav_back(context) -> str:
    """Pop and return the previous page callback_data. Returns 'user_home' if empty."""
    hist = context.user_data.get(NAV_HISTORY_KEY, [])
    if len(hist) > 1:
        hist.pop()                  # remove current
        return hist[-1]             # return previous
    elif hist:
        hist.pop()
    return "user_home"

def nav_clear(context):
    """Clear navigation history."""
    context.user_data.pop(NAV_HISTORY_KEY, None)

def back_button(context, label="◀ Back") -> "InlineKeyboardButton":
    """Return a back InlineKeyboardButton pointing to previous page."""
    from telegram import InlineKeyboardButton
    target = context.user_data.get(NAV_HISTORY_KEY, ["user_home"])
    prev = target[-2] if len(target) >= 2 else "user_home"
    return InlineKeyboardButton(label, callback_data=f"nav_back")

def admin_back_button(label="◀ Back") -> "InlineKeyboardButton":
    """Admin back button."""
    from telegram import InlineKeyboardButton
    return InlineKeyboardButton(label, callback_data="nav_back_admin")
