"""Product text, emoji, and stock-aware button helpers."""
from __future__ import annotations

import re
import html
from typing import Any

from telegram import InlineKeyboardButton

import stock_manager as sm
import database as db
from button_styles import getProductButtonStyle
from helpers import fmt_price

# Known 2-word brands (else the first word is the brand). Single source of truth —
# user_panel / admin_panel / reseller_panel all import brand_of() from here.
TWO_WORD_BRANDS = {
    "amazon prime", "prime video", "kling ai", "hama vpn",
    "disney hotstar", "apple music", "apple tv",
}


def brand_of(name):
    """(key, label) for grouping — first word, or a known 2-word brand."""
    words = str(name or "").split()
    if not words:
        return ("other", "Other")
    two = " ".join(words[:2])
    label = two if (len(words) >= 2 and two.lower() in TWO_WORD_BRANDS) else words[0]
    key = "".join(c for c in label.lower() if c.isalnum()) or "other"
    return (key, label)


# Microsoft-family brand keys — used by the bot's brand grid to COLLAPSE the MS
# family under one "Microsoft Products" button (it groups products by first-word
# brand key, so a coarse set is fine there). Single source of truth: user_panel
# imports this for grouping; the storefront uses is_ms_product() below.
MS_BRAND_KEYS = {
    "office", "outlook", "excel", "word", "powerpoint", "onenote",
    "access", "project", "visio", "ms", "win", "windows",
    "power", "visual", "sql", "microsoft",
}

# Per-product Microsoft classifier for the storefront / Mini App / admin grouping.
# Primary signal is the first-word brand key (MS_BRAND_KEYS above): in this catalog
# "Office / Windows / Win / MS / Access / Visual / SQL / Power / Project / Outlook ..."
# are all Microsoft, and no non-Microsoft product starts with those words. The phrase
# list adds coverage for MS products whose FIRST word isn't a key (OneDrive, Copilot,
# "MS 365", Power BI, SharePoint, ...). Caveat: like the bot's brand grid, a non-MS
# product whose first word happens to be a generic key (e.g. "Power Director") would be
# mis-flagged — rename it, or drop that key, if such a product is ever added.
_MS_SIGNALS = (
    "onedrive", "sharepoint", "power bi", "power automate", "power apps",
    "microsoft 365", "office 365", "ms 365", "m365", "copilot", "dynamics 365",
    "win 10", "win 11", "win10", "win11",
)


def is_ms_product(name):
    """True if `name` is a Microsoft product (first-word brand in MS_BRAND_KEYS,
    or one of the multi-word Microsoft signals anywhere in the name)."""
    if brand_of(name)[0] in MS_BRAND_KEYS:
        return True
    low = str(name or "").lower()
    return any(sig in low for sig in _MS_SIGNALS)


def getBrandIconByKey(brand_key: str, sample_product: dict | None = None):
    """Resolve a brand's icon: (custom_emoji_id, unicode_emoji).

    Priority: admin custom-emoji logo → admin unicode override → auto emoji map.
    Exactly one of the two return values is meaningful (custom id wins).
    """
    try:
        # Custom (premium) emoji only render when the bot is a Business/Premium bot that
        # owns the pack; a NORMAL bot's <tg-emoji> / icon_custom_emoji_id is rejected by
        # Telegram, which makes the whole channel post fail (blank / missing). So custom
        # emoji logos are OFF by default — set 'enable_custom_emoji' = 1 only if this bot
        # is a Business bot. When off we fall through to the unicode override / auto emoji.
        if str(db.get_setting("enable_custom_emoji", "0") or "0").strip().lower() in ("1", "true", "yes", "on"):
            logos = db.get_brand_logos()       # {key: emoji_id}   (custom-emoji logos)
            if brand_key in logos:
                return (logos[brand_key], None)
        emojis = db.get_brand_emojis()          # {key: emoji char} (unicode overrides)
        if brand_key in emojis:
            return (None, emojis[brand_key])
    except Exception:
        pass
    return (None, getProductEmoji(sample_product))


def getBrandIcon(product: dict | None):
    """(custom_emoji_id, unicode_emoji) for a product's brand."""
    key = brand_of((product or {}).get("name"))[0]
    return getBrandIconByKey(key, product)

# Brand → icon. Matched as a substring of the lowercased name, FIRST match wins,
# so multi-word / more-specific keys MUST come before their shorter forms
# (e.g. "win server" before "win ", "google one" before "google").
PRODUCT_EMOJI_MAP = {
    # ── specific multi-word (before their shorter forms) ──
    "win server": "🖥️", "windows server": "🖥️",
    "visual studio": "💻",
    "sql server": "🗄️",
    "power bi": "📈",
    "google gemini": "💎", "google one": "☁️",
    "amazon prime": "🎬", "apple tv": "🍎", "apple music": "🎵",
    "microsoft 365": "☁️", "ms 365": "☁️",
    "beautiful ai": "🤖", "notegpt": "🤖", "iask": "🤖",
    # ── AI / chat ──
    "chatgpt": "🤖", "openai": "🤖", "claude": "🤖", "grok": "🤖",
    "gemini": "💎", "perplexity": "🤖", "headspace": "🧘",
    # ── writing ──
    "grammarly": "✍️", "quillbot": "✍️",
    # ── design / media ──
    "canva": "🎨", "figma": "🎨", "adobe": "🎨", "picsart": "🎨",
    "coreldraw": "🎨", "corel": "🎨", "openart": "🎨",
    "capcut": "🎬", "kling": "🎬", "elevenlab": "🎙️", "miro": "🧩",
    # ── streaming / OTT ──
    "netflix": "🎬", "youtube": "▶️", "sonyliv": "🎬", "zee5": "🎬",
    "hotstar": "🎬", "osn": "🎬",
    # ── microsoft office apps (before generic "office") ──
    "powerpoint": "📈", "outlook": "📧", "onenote": "📓",
    "excel": "📊", "word": "📝", "access": "🗃️", "visio": "📐",
    "project": "📋", "office": "📊",
    # ── dev / data ──
    "sql": "🗄️", "github": "🐙",
    # ── learning ──
    "coursera": "🎓", "edx": "🎓", "udemy": "🎓", "skillshare": "🎓",
    "linkedin": "💼",
    # ── notes / productivity ──
    "notion": "📝",
    # ── vpn / security ──
    "nordvpn": "🔒", "nord vpn": "🔒", "expressvpn": "🔒",
    "mcafee": "🛡️", "hama": "🔒",
    # ── misc / accounts ──
    "google": "🔵", "gmail": "📧", "telegram": "💬", "telegam": "💬",
    "autodesk": "📐", "spotify": "🎵", "fortnite": "🎮", "xbox": "🎮",
    "nitro": "🎮", "discord": "💬", "lovable": "💜", "amazon": "🛒",
    # ── windows (generic — AFTER "win server") ──
    "windows": "🪟", "win 1": "🪟", "win 7": "🪟", "win 8": "🪟", "win 9": "🪟",
}


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def getProductEmoji(product: dict[str, Any] | None) -> str:
    if not product:
        return "📦"
    custom = str(product.get("custom_logo_emoji") or "").strip()
    if custom:
        return custom
    name = _norm(product.get("name"))
    for key, emoji in PRODUCT_EMOJI_MAP.items():
        if key in name:
            return emoji
    return str(product.get("emoji") or "").strip() or "📦"


def product_stock(product: dict[str, Any] | None) -> int | None:
    if not product or str(product.get("delivery_type") or "").lower() != "auto":
        return None
    return sm.get_stock_count(product.get("stock_file") or "")


def formatProductLabel(product: dict[str, Any], include_price: bool = True, include_emoji: bool = True, emoji_override: str | None = None) -> str:
    name = str(product.get("name") or "Product")
    stock = product_stock(product)
    parts = [emoji_override or getProductEmoji(product), name] if include_emoji else [name]
    if include_price:
        parts.append("— " + fmt_price(product.get("price", 0)))
    if stock is None:
        parts.append("| 📋 Manual")
    elif stock > 0:
        parts.append("| 📦 " + str(stock))
    else:
        parts.append("| ❌ Stock 0")
    return " ".join(parts)


def buildProductButton(product: dict[str, Any], callback_data: str | None = None, include_price: bool = True, icon_custom_emoji_id: str | None = None, emoji_override: str | None = None) -> InlineKeyboardButton:
    data = callback_data or ("buy_" + str(product["id"]))
    style = getProductButtonStyle(product)
    api_kwargs: dict[str, Any] = {}
    if style:
        api_kwargs["style"] = style
    if icon_custom_emoji_id:
        api_kwargs["icon_custom_emoji_id"] = icon_custom_emoji_id
    # When a custom-emoji logo is the icon, drop the unicode emoji prefix (no double icon)
    label = formatProductLabel(product, include_price=include_price,
                               include_emoji=not icon_custom_emoji_id, emoji_override=emoji_override)
    return InlineKeyboardButton(label, callback_data=data, api_kwargs=api_kwargs or None)


def formatProductCard(product: dict[str, Any], balance_text: str | None = None, price_text: str | None = None) -> str:
    emoji = getProductEmoji(product)
    name = html.escape(str(product.get("name") or "Product"))
    desc = product.get("short_description") or product.get("description") or ""
    stock = product_stock(product)
    if stock is None:
        stock_line = "📦 Stock: Manual delivery"
    elif stock > 0:
        stock_line = "📦 Stock: " + str(stock) + " pcs"
    else:
        stock_line = "📦 Stock: 0 pcs - out of stock"
    delivery = "Auto ⚡ Instant delivery" if str(product.get("delivery_type") or "").lower() == "auto" else "Manual delivery"
    lines = [
        f"{emoji} <b>{name}</b>",
        "",
        f"🚚 Delivery: {delivery}",
        f"💰 Price: <b>{price_text or fmt_price(product.get('price', 0))}</b>",
        stock_line,
    ]
    if balance_text:
        lines.append("💳 Your Balance: " + balance_text)
    if desc:
        lines += ["", "📝 " + html.escape(str(desc))]
    return "\n".join(lines)
