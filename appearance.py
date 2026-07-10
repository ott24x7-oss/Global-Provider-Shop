"""
appearance.py — Admin-editable bot appearance.

Telegram Bot API 9.4+ supports limited semantic button styles: primary, success,
and danger. This module still controls admin-editable text labels; semantic
button styling is centralized in button_styles.py.
"""
import logging
from telegram import InlineKeyboardButton, MessageEntity
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
import database as db
from config import ADMIN_IDS

logger = logging.getLogger(__name__)


def _text_with_custom_emoji(msg) -> str:
    """Message text with custom/animated-emoji entities rewritten as <tg-emoji> tags
    so they render animated. Any literal HTML the admin typed is preserved as-is."""
    text = msg.text or ""
    ents = sorted([e for e in (msg.entities or []) if getattr(e, "type", None) == MessageEntity.CUSTOM_EMOJI],
                  key=lambda e: e.offset)
    if not ents:
        return text
    u16 = text.encode("utf-16-le")
    out, prev = [], 0
    for e in ents:
        out.append(u16[prev * 2:e.offset * 2].decode("utf-16-le", "ignore"))
        fallback = u16[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le", "ignore")
        out.append('<tg-emoji emoji-id="%s">%s</tg-emoji>' % (e.custom_emoji_id, fallback))
        prev = e.offset + e.length
    out.append(u16[prev * 2:].decode("utf-16-le", "ignore"))
    return "".join(out)

STEP = "appr_step"   # user_data flag: "welcome" or "label:<key>"

DEFAULT_LABELS = {
    "shop":      "🛍 Shop",
    "deposit":   "💳 Deposit",
    "profile":   "👤 My Profile",
    "support":   "🤝 Support",
    "refer":     "🌟 Refer & Earn",
    "community": "👥 Community & Proofs",
}
LABEL_ORDER = ["shop", "deposit", "profile", "support", "refer", "community"]

DEFAULT_WELCOME = """✨ <b>Welcome to {name}!</b>

Hey, {first_name} 👋

We offer digital products at the best prices.
Fast, secure, and simple delivery.

<blockquote>🛍 <b>Shop</b> — Browse &amp; buy products
💳 <b>Deposit</b> — Add funds to your wallet
👤 <b>My Profile</b> — Balance, orders &amp; settings
🤝 <b>Support</b> — Get help
🌟 <b>Refer &amp; Earn</b> — Invite friends &amp; earn rewards</blockquote>

Choose an option below to continue! 👇"""


def label(key):
    """Admin-overridden button label, else the default."""
    return db.get_setting("lbl_" + key) or DEFAULT_LABELS.get(key, key)

def button_icon(key):
    """Admin-set custom-emoji icon id for a menu button (icon_custom_emoji_id), or None."""
    return db.get_setting("btnicon_" + key) or None

def _entity_text(msg, e):
    u16 = (msg.text or "").encode("utf-16-le")
    return u16[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le", "ignore")

def _strip_custom_emojis(msg):
    """Message text with custom-emoji fallback chars removed (clean label)."""
    text = msg.text or ""
    ce = sorted([e for e in (msg.entities or []) if getattr(e, "type", None) == MessageEntity.CUSTOM_EMOJI],
                key=lambda e: e.offset)
    if not ce:
        return text.strip()
    u16 = text.encode("utf-16-le")
    out, prev = [], 0
    for e in ce:
        out.append(u16[prev * 2:e.offset * 2].decode("utf-16-le", "ignore"))
        prev = e.offset + e.length
    out.append(u16[prev * 2:].decode("utf-16-le", "ignore"))
    return "".join(out).strip()

def welcome_template():
    """Admin-overridden welcome text (HTML, with {name}/{first_name}), else default."""
    text = db.get_setting("welcome_text") or DEFAULT_WELCOME
    if "┌────────────────────" in text and "└────────────────────" in text:
        text = text.replace("┌────────────────────\n", "<blockquote>")
        text = text.replace("\n└────────────────────", "</blockquote>")
    return text


def _is_staff(uid):
    return uid in ADMIN_IDS or db.get_moderator(uid) is not None

def _esc(s):
    import html
    return html.escape(str(s if s is not None else ""))


# ── admin UI ──────────────────────────────────────────────────────────────────
def _menu_text():
    custom = "✅ Custom" if db.get_setting("welcome_text") else "Default"
    return ("🎨 <b>APPEARANCE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📝 Welcome message: <b>{custom}</b>\n"
            "🔘 Menu buttons: tap any to rename / change emoji\n\n"
            "ℹ️ <i>Telegram doesn't let bots set button colors — that's the viewer's own "
            "app theme. You can fully customize the text &amp; emoji here.</i>")

def _menu_kb():
    rows = [[InlineKeyboardButton("📝 Edit Welcome Message", callback_data="appr_welcome")]]
    for k in LABEL_ORDER:
        rows.append([InlineKeyboardButton(f"🔘 {label(k)}", callback_data="appr_lbl_" + k)])
    rows.append([InlineKeyboardButton("♻️ Reset to Default", callback_data="appr_reset")])
    rows.append([InlineKeyboardButton("🔙 Back", callback_data="admin_back")])
    return InlineKeyboardMarkup(rows)

async def _render_menu(q):
    await q.edit_message_text(_menu_text(), parse_mode="HTML", reply_markup=_menu_kb())

async def admin_callback(update, context):
    q = update.callback_query
    uid = q.from_user.id
    if not _is_staff(uid):
        await q.answer("⛔", show_alert=True); return
    d = q.data
    await q.answer()
    if d == "appr_menu":
        await _render_menu(q)
    elif d == "appr_welcome":
        context.user_data[STEP] = "welcome"
        await q.edit_message_text(
            "📝 <b>Edit Welcome Message</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Send the new welcome text. Placeholders:\n"
            "• <code>{name}</code> — your bot's name\n"
            "• <code>{first_name}</code> — the customer's name\n\n"
            "HTML allowed: <code>&lt;b&gt;bold&lt;/b&gt;</code> <code>&lt;i&gt;italic&lt;/i&gt;</code>\n\n"
            "<b>Current message:</b>\n"
            "<code>" + _esc(welcome_template()) + "</code>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="appr_menu")]]))
    elif d.startswith("appr_lbl_"):
        key = d[9:]
        context.user_data[STEP] = "label:" + key
        await q.edit_message_text(
            f"🔘 <b>Edit button:</b> <code>{_esc(key)}</code>\n\n"
            f"Current: <b>{_esc(label(key))}</b>\n\n"
            "Send the new button text. 💡 Tip: include a <b>custom/animated emoji</b> (from your pack) "
            "and it becomes the button's <b>icon</b> — like pro bots. A normal emoji stays in the text.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="appr_menu")]]))
    elif d == "appr_reset":
        db.delete_setting("welcome_text")
        for k in LABEL_ORDER:
            db.delete_setting("lbl_" + k)
            db.delete_setting("btnicon_" + k)
        await q.edit_message_text("♻️ Appearance reset to defaults.", parse_mode="HTML", reply_markup=_menu_kb())


async def handle_admin_text(update, context):
    """Capture appearance edit text. Returns True if handled."""
    step = context.user_data.get(STEP)
    if not step:
        return False
    uid = update.effective_user.id
    if not _is_staff(uid):
        context.user_data.pop(STEP, None)
        return False
    context.user_data.pop(STEP, None)
    text = (update.message.text or "").strip()

    if step == "welcome":
        text = _text_with_custom_emoji(update.message).strip()   # keep animated/custom emojis as <tg-emoji>
        if not text:
            await update.message.reply_text("❌ Empty text — not saved.", reply_markup=_menu_kb())
            return True
        # Validate HTML by previewing before we store it (protects /start for everyone)
        preview = (text.replace("{name}", "Bot")
                       .replace("{first_name}", _esc(update.effective_user.first_name or "there")))
        try:
            await update.message.reply_text(preview, parse_mode="HTML")
        except Exception as e:
            await update.message.reply_text(
                f"❌ That text has invalid HTML formatting and was NOT saved.\n\nError: {e}",
                reply_markup=_menu_kb())
            return True
        db.set_setting("welcome_text", text)
        await update.message.reply_text("✅ Welcome message updated! (Preview above.) Send /start to see it.",
                                        reply_markup=_menu_kb())
        return True

    if step.startswith("label:"):
        key = step[6:]
        msg = update.message
        ce = [e for e in (msg.entities or []) if getattr(e, "type", None) == MessageEntity.CUSTOM_EMOJI]
        if ce:
            emoji_id = ce[0].custom_emoji_id
            fallback = _entity_text(msg, ce[0]) or "•"
            clean = _strip_custom_emojis(msg) or DEFAULT_LABELS.get(key, key)
            # Validate the bot can actually use this custom emoji before saving (protects /start)
            try:
                await msg.reply_text('Preview: <tg-emoji emoji-id="%s">%s</tg-emoji> %s'
                                     % (emoji_id, fallback, _esc(clean)), parse_mode="HTML")
            except Exception as e:
                await msg.reply_text("❌ The bot can't use that custom emoji (needs Premium + a usable "
                                     "emoji) — not saved.\n\n%s" % e, reply_markup=_menu_kb())
                return True
            db.set_setting("btnicon_" + key, str(emoji_id))
            db.set_setting("lbl_" + key, clean)
            await msg.reply_text("✅ '%s' now uses a custom-emoji icon. Send /start to see it." % key,
                                 reply_markup=_menu_kb())
            return True
        if not text:
            await update.message.reply_text("❌ Empty label — not saved.", reply_markup=_menu_kb())
            return True
        db.set_setting("lbl_" + key, text)
        db.delete_setting("btnicon_" + key)   # plain text label → drop any custom-emoji icon
        await update.message.reply_text(f"✅ Button '{key}' is now: {text}", reply_markup=_menu_kb())
        return True
    return True
