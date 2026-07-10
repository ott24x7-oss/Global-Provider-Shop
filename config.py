"""
Configuration for Telegram Shop Bot v7
Railway deployment — secrets via environment variables
"""
import os

BOT_TOKEN     = os.environ.get("BOT_TOKEN", "")
ADMIN_IDS     = [int(x.strip()) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip().isdigit()]
ADMIN_CONTACT = os.environ.get("ADMIN_CONTACT", "globalprovidershop_admin")
DATABASE_FILE = os.environ.get("DATABASE_FILE", "data/shop.db")
WEBAPP_BRAND  = os.environ.get("WEBAPP_BRAND", "").strip()
# Brand name used in bot-facing text (UPI payment notes, messages, referral text).
# Driven by WEBAPP_BRAND so the whole bot renames from one Railway variable.
BRAND_NAME    = WEBAPP_BRAND or "Shop"
# Binance Pay "uni-qr" receive link (Binance app -> Pay -> Receive -> copy link),
# e.g. https://app.binance.com/uni-qr/XXXXXXXX. When set, the Binance Pay screen
# shows a scan-to-pay QR + a working "Open Binance App" button.
BINANCE_PAY_LINK = os.environ.get("BINANCE_PAY_LINK", "https://app.binance.com/uni-qr/UuE5m1rT").strip()

# ── AI (OpenAI-compatible API, e.g. Token Club). Set AI_API_KEY in Railway env —
#    AI features stay OFF until a key is present. NEVER hardcode the key here. ──
AI_API_KEY  = os.environ.get("AI_API_KEY", "").strip()
AI_BASE_URL = os.environ.get("AI_BASE_URL", "https://s1.tokenclub.top/v1").strip().rstrip("/")
AI_MODEL    = os.environ.get("AI_MODEL", "gpt-5.4-mini").strip()

# ── Currency (INR First) ──
# 1 INR = $0.011  |  1 USD = ₹90.91
INR_TO_USD   = 90.91          # 1 USD = ₹90.91
USD_PER_INR  = 0.011          # 1 INR = $0.011
USD_TO_INR   = INR_TO_USD     # alias

ADMIN_UNLIMITED_BALANCE = True

# Refer & Earn feature flag — OFF by default; set REFER_ENABLED=1 in env to re-enable
REFER_ENABLED = os.environ.get("REFER_ENABLED", "0") == "1"

# Telegram Mini App URL for WebAppInfo must be the direct HTTPS app URL, not
# the public t.me mini-app launcher link from BotFather.
_webapp_url = os.environ.get("WEBAPP_URL", "").strip()
if not _webapp_url:
    _public_domain = (
        os.environ.get("RAILWAY_PUBLIC_DOMAIN")
        or os.environ.get("RAILWAY_STATIC_URL")
        or ""
    ).strip().rstrip("/")
    if _public_domain:
        if not _public_domain.startswith(("http://", "https://")):
            _public_domain = "https://" + _public_domain
        _webapp_url = _public_domain + "/webapp"
WEBAPP_URL = "" if _webapp_url.startswith("https://t.me/") else _webapp_url.rstrip("/")
MINI_APP_LINK = os.environ.get("MINI_APP_LINK", "").strip()

# Public base URL of the bot's web server (Railway public domain) — used by the
# UPI tap-to-pay redirect (/upi -> upi://pay?...), since Telegram can't link upi:// directly.
_pub_base = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or os.environ.get("RAILWAY_STATIC_URL") or "").strip().rstrip("/")
if _pub_base and not _pub_base.startswith(("http://", "https://")):
    _pub_base = "https://" + _pub_base
PUBLIC_BASE_URL = _pub_base

AUTO_DELETE_COMMAND_MSG = 2
AUTO_DELETE_SUCCESS_MSG  = 8
AUTO_DELETE_ERROR_MSG    = 6

PERM_PRODUCTS  = "products"
PERM_APPROVALS = "approvals"
PERM_ORDERS    = "orders"
PERM_CHAT      = "chat"

ORDER_PENDING    = "pending"
ORDER_PROCESSING = "processing"
ORDER_DELIVERED  = "delivered"
ORDER_CANCELLED  = "cancelled"

PAY_PENDING  = "pending"
PAY_APPROVED = "approved"
PAY_REJECTED = "rejected"

RESELLER_DISCOUNT_DEFAULT = 20

PAYMENT_METHOD_TYPES = {
    "upi_id":     {"name": "UPI ID",        "emoji": "💳", "instruction": "Pay to UPI ID: `{value}`\nOpen GPay, PhonePe or Paytm"},
    "upi_qr":     {"name": "UPI QR Code",   "emoji": "📱", "instruction": "Scan the QR code below and pay"},
    "paypal":     {"name": "PayPal",         "emoji": "💙", "instruction": "Send PayPal payment to: `{value}`"},
    "btc":        {"name": "BTC Wallet",     "emoji": "₿",  "instruction": "Send BTC to:\n`{value}`"},
    "usdt_bep20": {"name": "USDT (BEP20)",  "emoji": "💵", "instruction": "Send USDT BEP20 to:\n`{value}`"},
    "binance":    {"name": "Binance ID",    "emoji": "🟡", "instruction": "Send to Binance ID: `{value}`"},
    "ltc":        {"name": "LTC Wallet",    "emoji": "Ł",  "instruction": "Send LTC to:\n`{value}`"},
    "usdt_trc20": {"name": "USDT (TRC20)", "emoji": "💵", "instruction": "Send USDT TRC20 to:\n`{value}`"},
    "bank":       {"name": "Bank Transfer", "emoji": "🏦", "instruction": "Bank details:\n{value}"},
    "custom":     {"name": "Custom",        "emoji": "💰", "instruction": "{value}"},
}

CATEGORIES = {
    "streaming": {"name": "🎬 Streaming & Entertainment", "emoji": "🎬"},
    "music":     {"name": "🎵 Music & Audio",             "emoji": "🎵"},
    "cloud":     {"name": "☁️ Cloud & Productivity",      "emoji": "☁️"},
    "business":  {"name": "💼 Professional & Business",   "emoji": "💼"},
    "ai":        {"name": "🤖 AI & Writing Tools",        "emoji": "🤖"},
    "design":    {"name": "🎨 Design & Creative Suite",   "emoji": "🎨"},
    "dev":       {"name": "💻 Development & Tech",        "emoji": "💻"},
    "learning":  {"name": "📚 Online Learning & Courses", "emoji": "📚"},
    "other":     {"name": "📦 Other",                     "emoji": "📦"},
}

DEFAULT_PRODUCTS = []
