"""
force_join.py — Force users to join channel(s) before they can use the bot.

Flow (matches the "Access Verification" UX):
  • Admin adds channels from Admin Panel → 📢 Force-Join Channels
  • A global guard (handler group -1) blocks any non-member, non-staff user and
    shows an Access Verification screen with Join button(s) + a Continue button.
  • Pressing Continue re-checks membership live via Telegram getChatMember.
  • Once the user is a member of ALL active channels, they can use the bot.

IMPORTANT: the bot MUST be an admin (or member) of each channel for membership
verification to work. If the bot cannot read a channel (mis-config), that channel
is treated as "passed" so paying customers are never locked out — and a warning is
logged. The add-channel flow validates access and warns the admin to fix it.
"""
import re, time, html, logging
from telegram import InlineKeyboardButton
from telegram.ext import ApplicationHandlerStop
from button_styles import StyledInlineKeyboardMarkup as InlineKeyboardMarkup
from telegram.constants import ChatMemberStatus
import database as db
from config import ADMIN_IDS

logger = logging.getLogger(__name__)

ADD_STEP = "fj_add_step"          # user_data flag for the add-channel flow
_ok_cache = {}                    # uid -> expiry ts (verified users, to skip re-checks)
_CACHE_TTL = 180
_bot_name = None


def _is_staff(uid):
    return uid in ADMIN_IDS or db.get_moderator(uid) is not None

def _ref(chat_id):
    """int id for numeric chat_ids ('-100…'), else the '@username' string."""
    s = str(chat_id).strip()
    return int(s) if re.fullmatch(r"-?\d+", s) else s

def _public_ref_from_link(link):
    link = str(link or "").strip()
    if "t.me/" not in link.lower():
        return None
    slug = link.split("t.me/", 1)[-1].strip().strip("/")
    slug = slug.split("?", 1)[0].split("/", 1)[0]
    if not slug or slug.startswith("+") or slug.lower().startswith("joinchat"):
        return None
    return "@" + slug

def _candidate_refs(ch):
    refs = []
    primary = str(ch.get("chat_id") or "").strip()
    if primary:
        refs.append(primary)
    public_ref = _public_ref_from_link(ch.get("invite_link"))
    if public_ref and public_ref not in refs:
        refs.append(public_ref)
    return refs

def _esc(s):
    return html.escape(str(s if s is not None else ""))

def invalidate():
    """Drop the verified-user cache (call when the channel list changes)."""
    _ok_cache.clear()

def _save_channel_ref(row_id, chat_ref, invite_link=None):
    try:
        conn = db.get_db()
        if invite_link:
            conn.execute("UPDATE force_channels SET chat_id=?, invite_link=? WHERE id=?", (chat_ref, invite_link, row_id))
        else:
            conn.execute("UPDATE force_channels SET chat_id=? WHERE id=?", (chat_ref, row_id))
        conn.commit()
        invalidate()
    except Exception as e:
        logger.warning("force-join: could not save normalized channel ref: %s", e)

async def _resolve_channel_refs(bot, ch):
    refs = _candidate_refs(ch)
    for ref in list(refs):
        try:
            chat = await bot.get_chat(_ref(ref))
            if getattr(chat, "username", None):
                public_ref = "@" + chat.username
                if public_ref not in refs:
                    refs.append(public_ref)
                if str(ch.get("chat_id") or "") != public_ref:
                    _save_channel_ref(ch["id"], public_ref, "https://t.me/" + chat.username)
        except Exception as e:
            logger.warning("force-join: cannot resolve channel '%s': %s", ref, e)
    return refs


# ── membership check ──────────────────────────────────────────────────────────
async def _member_status(bot, chat_id, uid):
    try:
        m = await bot.get_chat_member(_ref(chat_id), uid)
        if m.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
            return False
        return True
    except Exception as e:
        logger.warning("force-join: cannot verify '%s' for user %s: %s", chat_id, uid, e)
        return None

async def check(bot, uid):
    """Return (ok, joined_ids:set) across all active force channels."""
    chans = db.get_force_channels(active_only=True)
    if not chans:
        return True, set()
    joined, ok = set(), True
    for ch in chans:
        is_joined = False
        verified_any_ref = False
        for ref in await _resolve_channel_refs(bot, ch):
            status = await _member_status(bot, ref, uid)
            if status is None:
                continue
            verified_any_ref = True
            if status:
                is_joined = True
                break
        if is_joined:
            joined.add(ch["id"])
        elif not verified_any_ref:
            logger.warning("force-join: channel '%s' could not be verified; allowing user %s to avoid lockout", ch.get("chat_id"), uid)
            joined.add(ch["id"])
        else:
            ok = False
    return ok, joined


# ── gate rendering ────────────────────────────────────────────────────────────
async def _botname(bot):
    global _bot_name
    if _bot_name is None:
        try:
            me = await bot.get_me()
            _bot_name = me.first_name or me.username or "this bot"
        except Exception:
            _bot_name = "this bot"
    return _bot_name

def _gate_text(name, chans, joined, failed=False):
    L = []
    if failed:
        L.append("❌ <b>You still need to join the channel.</b>\n")
    L.append("🔒 <b>Access Verification</b>\n")
    L.append(f"To use <b>{_esc(name)}</b>, complete this quick step:\n")
    for ch in chans:
        mark = "✅" if ch["id"] in joined else "⬜"
        L.append(f"{mark} Join <b>{_esc(ch['title'] or 'our channel')}</b>")
    L.append("\n👉 Complete the step(s) above, then press <b>Continue</b>.")
    L.append("<i>Your progress is marked automatically with green checkmarks.</i>")
    return "\n".join(L)

def _gate_kb(chans, joined):
    rows = []
    for ch in chans:
        if ch["id"] not in joined and ch.get("invite_link"):
            rows.append([InlineKeyboardButton("📢 Join " + (ch["title"] or "Channel"),
                                              url=ch["invite_link"])])
    rows.append([InlineKeyboardButton("✅ I've Joined — Continue 🚀", callback_data="fj_check")])
    return InlineKeyboardMarkup(rows)

async def _show_gate(update, context, joined=None, failed=False):
    bot = context.bot
    uid = update.effective_user.id
    chans = db.get_force_channels(active_only=True)
    if joined is None:
        _, joined = await check(bot, uid)
    text = _gate_text(await _botname(bot), chans, joined, failed=failed)
    kb = _gate_kb(chans, joined)
    q = update.callback_query
    if q:
        try:
            await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb,
                                      disable_web_page_preview=True)
            return
        except Exception:
            pass
    await bot.send_message(uid, text, parse_mode="HTML", reply_markup=kb,
                           disable_web_page_preview=True)


# ── global guard: handler group -1 (runs before all normal handlers) ──────────
async def guard(update, context):
    try:
        user = update.effective_user
        if user is None:
            return
        uid = user.id
        if _is_staff(uid):
            return                                  # staff bypass entirely
        q = update.callback_query
        if q and q.data == "fj_check":
            return                                  # let the verify handler run
        exp = _ok_cache.get(uid)
        if exp and time.time() < exp:
            return                                  # recently verified
        ok, joined = await check(context.bot, uid)
        if ok:
            _ok_cache[uid] = time.time() + _CACHE_TTL
            return
        if q:
            try: await q.answer()
            except Exception: pass
        await _show_gate(update, context, joined=joined)
        raise ApplicationHandlerStop
    except ApplicationHandlerStop:
        raise
    except Exception as e:                           # never let the gate brick the bot
        logger.error("force-join guard error: %s", e)
        return


# ── user: 'Continue / I've joined' button ─────────────────────────────────────
async def verify_callback(update, context):
    q = update.callback_query
    uid = q.from_user.id
    ok, joined = await check(context.bot, uid)
    if ok:
        _ok_cache[uid] = time.time() + _CACHE_TTL
        try: await q.answer("✅ Verified!")
        except Exception: pass
        try:
            from user_panel import _home_inline
            await q.edit_message_text(
                "✅ <b>Access granted!</b> Welcome 🎉\n\nYou can now use the bot.",
                parse_mode="HTML", reply_markup=_home_inline(uid))
        except Exception:
            pass
        try:
            from user_panel import get_kb
            await context.bot.send_message(uid, "🏠 Use the menu below 👇", reply_markup=get_kb(uid))
        except Exception:
            pass
    else:
        try: await q.answer("❌ You still need to join the channel.", show_alert=True)
        except Exception: pass
        await _show_gate(update, context, joined=joined, failed=True)


# ── admin: manage channels ────────────────────────────────────────────────────
def _menu_text(chans):
    if not chans:
        body = ("No force-join channels yet.\n\nTap <b>➕ Add Channel</b> to require users "
                "to join a channel before they can use the bot.")
    else:
        body = "\n".join(
            ("🟢 ON " if c["active"] else "🔴 OFF") + f" — <b>{_esc(c['title'] or c['chat_id'])}</b>\n"
            f"   <code>{_esc(c['chat_id'])}</code>"
            for c in chans)
    return ("📢 <b>FORCE-JOIN CHANNELS</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n" + body +
            "\n\n⚠️ The bot must be an <b>admin</b> in each channel to verify membership.")

def _menu_kb(chans):
    rows = []
    for c in chans:
        rows.append([InlineKeyboardButton(("🟢 " if c["active"] else "🔴 ") + (c["title"] or c["chat_id"]),
                                          callback_data="noop")])
        rows.append([
            InlineKeyboardButton("🔁 Toggle", callback_data=f"fja_tog_{c['id']}"),
            InlineKeyboardButton("🗑 Delete", callback_data=f"fja_del_{c['id']}"),
        ])
    rows.append([InlineKeyboardButton("➕ Add Channel", callback_data="fja_add")])
    rows.append([InlineKeyboardButton("🔙 Back", callback_data="admin_back")])
    return InlineKeyboardMarkup(rows)

async def _render_menu(q):
    chans = db.get_force_channels()
    await q.edit_message_text(_menu_text(chans), parse_mode="HTML", reply_markup=_menu_kb(chans))

async def admin_callback(update, context):
    q = update.callback_query
    uid = q.from_user.id
    if not _is_staff(uid):
        await q.answer("⛔", show_alert=True); return
    d = q.data
    await q.answer()
    if d == "fja_menu":
        await _render_menu(q)
    elif d == "fja_add":
        context.user_data[ADD_STEP] = 1
        await q.edit_message_text(
            "➕ <b>Add Force-Join Channel</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "1️⃣ First add <b>this bot as an admin</b> in your channel.\n"
            "2️⃣ Then send the channel in one of these formats:\n\n"
            "• <b>Public:</b>  <code>@yourchannel</code>\n"
            "• <b>Public + name:</b>  <code>@yourchannel | My Channel</code>\n"
            "• <b>Private:</b>  <code>-1001234567890 | https://t.me/+InviteHash | My Channel</code>\n\n"
            "<i>(Private channels need the numeric ID for verification AND an invite link for the Join button.)</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="fja_menu")]]))
    elif d.startswith("fja_tog_"):
        db.toggle_force_channel(int(d[8:])); invalidate(); await _render_menu(q)
    elif d.startswith("fja_del_"):
        db.delete_force_channel(int(d[8:])); invalidate(); await _render_menu(q)


def _parse_channel(text):
    """Return (chat_ref, invite_link, title) or None. chat_ref = '@username' or '-100…'."""
    parts = [p.strip() for p in text.split("|") if p.strip()]
    if not parts:
        return None
    ident = parts[0]
    rest = parts[1:]
    link = next((p for p in rest if p.lower().startswith("http")), None)
    title = next((p for p in rest if not p.lower().startswith("http")), None)
    if "t.me/" in ident.lower():
        slug = ident.split("t.me/")[-1].strip("/")
        if slug.startswith("+") or slug.lower().startswith("joinchat"):
            return None                              # private invite link can't be verified w/o numeric id
        ident = "@" + slug
        link = link or ("https://t.me/" + slug)
    if ident.startswith("@"):
        if not re.fullmatch(r"@[A-Za-z0-9_]{3,}", ident):
            return None
        return ident, link, title
    if re.fullmatch(r"-?\d+", ident):
        if not link:
            return None                              # numeric channel needs a join link
        return ident, link, title
    return None

async def handle_admin_text(update, context):
    """Capture the add-channel text step. Returns True if handled."""
    if not context.user_data.get(ADD_STEP):
        return False
    uid = update.effective_user.id
    if not _is_staff(uid):
        context.user_data.pop(ADD_STEP, None)
        return False
    context.user_data.pop(ADD_STEP, None)
    parsed = _parse_channel((update.message.text or "").strip())
    if not parsed:
        await update.message.reply_text(
            "❌ Couldn't read that. Send <code>@channel</code> or "
            "<code>-100123 | https://t.me/+hash | Title</code>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data="fja_menu")]]))
        return True

    chat_ref, invite_link, title = parsed
    warn = ""
    try:
        chat = await context.bot.get_chat(_ref(chat_ref))
        if not title:
            title = chat.title
        if not invite_link:
            if getattr(chat, "username", None):
                invite_link = "https://t.me/" + chat.username
            else:
                try: invite_link = await context.bot.export_chat_invite_link(_ref(chat_ref))
                except Exception: pass
        try:
            me = await context.bot.get_me()
            mm = await context.bot.get_chat_member(_ref(chat_ref), me.id)
            if mm.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
                warn = "\n\n⚠️ I'm not an <b>admin</b> in that channel yet — make me an admin so I can verify members."
        except Exception:
            warn = "\n\n⚠️ I couldn't confirm I'm an admin there. Add me as <b>admin</b>, or verification will be skipped."
    except Exception as e:
        warn = ("\n\n⚠️ I couldn't access that channel (<code>" + _esc(str(e)[:90]) + "</code>). "
                "Check the ID/username and add me as <b>admin</b>. Saved anyway — fix it and it'll start working.")

    if not invite_link and str(chat_ref).startswith("@"):
        invite_link = "https://t.me/" + str(chat_ref)[1:]
    if not title:
        title = str(chat_ref)

    db.add_force_channel(chat_ref, title, invite_link or "")
    invalidate()
    await update.message.reply_text(
        "✅ Added force-join channel: <b>" + _esc(title) + "</b>\n<code>" + _esc(chat_ref) + "</code>" + warn,
        parse_mode="HTML", reply_markup=_menu_kb(db.get_force_channels()))
    return True
