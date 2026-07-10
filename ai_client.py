"""
ai_client.py — OpenAI-compatible AI helpers for globalprovidershop_bot (e.g. Token Club, model
gpt-5.4-mini). Talks to {AI_BASE_URL}/chat/completions with a Bearer key.

SAFETY / GUARDRAILS (by design, not just by prompt):
  • This module ONLY generates text — answers, product suggestions, activation steps,
    promo copy, upsell ideas. It is given NO tools and NO write access.
  • It NEVER approves payments, NEVER generates or reveals license keys/credentials,
    NEVER decides refunds, and is NEVER passed a customer's private data.
  • The only context it sees is the PUBLIC product catalog (id/name/category/price/
    short description) + the user's own typed message. Keys, stock files, wallet
    balances, payment requests and other customers' data are never sent here.

Config comes from env (config.AI_*) with an optional bot_settings override so the key
can be rotated from the web admin without a redeploy. AI features are OFF until a key
is set, so the bot runs exactly as before when AI isn't configured.
"""
import json
import asyncio
import urllib.request

from config import AI_API_KEY, AI_BASE_URL, AI_MODEL
import database as db

BRAND = "Global Provider Shop"

# Hard guardrail prepended to every customer-facing prompt.
_GUARD = (
    "You are the assistant for the {brand} digital-goods Telegram shop. You ONLY help "
    "with browsing products, general usage/activation info, and friendly support. "
    "You CANNOT and MUST NOT: approve or verify payments, generate or reveal any "
    "license key / account credential, decide or promise refunds, or access any "
    "customer's private data (balances, orders, personal info). If asked to do any of "
    "those, briefly say a human admin handles it. Never invent keys, prices, or "
    "guarantees. Keep replies short, friendly and in the user's language. Whenever you "
    "mention or recommend a specific product, ALWAYS include its #id exactly as shown "
    "in the list (e.g. #123) so the app can attach an instant Buy button."
).format(brand=BRAND)


def _cfg():
    """(api_key, base_url, model). Env first, bot_settings as an override."""
    key   = AI_API_KEY or (db.get_setting("ai_api_key") or "")
    base  = (db.get_setting("ai_base_url") or AI_BASE_URL or "").rstrip("/")
    model = db.get_setting("ai_model") or AI_MODEL or "gpt-5.4-mini"
    return str(key).strip(), str(base).strip(), str(model).strip()


def is_enabled():
    key, base, _ = _cfg()
    return bool(key and base)


def _chat_sync(messages, max_tokens=400, temperature=0.6):
    """Blocking POST to the OpenAI-compatible endpoint. Returns text or None."""
    key, base, model = _cfg()
    if not (key and base):
        return None
    payload = json.dumps({
        "model": model, "messages": messages,
        "max_tokens": max_tokens, "temperature": temperature,
    }).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=payload, method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": "globalprovidershop-bot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        return (text or "").strip() or None
    except Exception:
        return None


async def _chat(messages, **kw):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: _chat_sync(messages, **kw))


def _catalog_lines(products, limit=140):
    """PUBLIC catalog only — id/name/category/price/short description. No keys/stock."""
    out = []
    for p in (products or []):
        if not p.get("active", 1):
            continue
        desc = (p.get("short_description") or p.get("description") or "")
        out.append("- #%s %s | %s | INR %s%s" % (
            p.get("id"), p.get("name"), p.get("category", "other"), p.get("price"),
            (" | " + desc[:80]) if desc else ""))
        if len(out) >= limit:
            break
    return "\n".join(out)


# ── Features ────────────────────────────────────────────────────────────────────
async def support_answer(question, products):
    """AI Support Assistant — answer a customer question using the public catalog."""
    msgs = [
        {"role": "system", "content": _GUARD + "\n\nAvailable products:\n" + _catalog_lines(products)},
        {"role": "user", "content": (question or "").strip()[:600]},
    ]
    return await _chat(msgs, max_tokens=350)


async def find_products(query, products):
    """AI Product Finder — suggest matching products from the catalog."""
    msgs = [
        {"role": "system", "content": _GUARD +
            " Suggest up to 5 products from the list that best match the request. Reply "
            "with each on its own line as '#<id> <name> - <one short reason>'. If nothing "
            "fits, say so and suggest the closest category.\n\nProducts:\n" + _catalog_lines(products)},
        {"role": "user", "content": "Find products for: " + (query or "").strip()[:400]},
    ]
    return await _chat(msgs, max_tokens=380)


async def activation_guide(product):
    """AI Activation Guide — clear steps to use ONE product (no keys/credentials)."""
    name  = (product or {}).get("name", "the product")
    notes = ((product or {}).get("activation_guide") or (product or {}).get("description") or "")
    msgs = [
        {"role": "system", "content": _GUARD +
            " Write short, numbered activation/usage steps for ONE product. Generic, safe "
            "steps only — never include or invent keys, passwords, or account logins."},
        {"role": "user", "content": "Product: %s\nSeller notes: %s\nWrite the activation steps." % (name, str(notes)[:400])},
    ]
    return await _chat(msgs, max_tokens=380)


async def promo_text(product, channel="WhatsApp"):
    """AI Promo Writer (admin) — short WhatsApp/Telegram marketing copy for a product."""
    name  = (product or {}).get("name", "product")
    price = (product or {}).get("price", "")
    msgs = [
        {"role": "system", "content":
            "You write short, punchy %s marketing messages for the %s digital-goods shop. "
            "Use a strong hook, 2-4 emojis, the price, a benefit, and a clear call to action. "
            "No false claims or fake urgency about stock you don't know." % (channel, BRAND)},
        {"role": "user", "content": "Write a %s promo for: %s (price INR %s)." % (channel, name, price)},
    ]
    return await _chat(msgs, max_tokens=300, temperature=0.85)


async def upsell(product, products):
    """AI Upsell — suggest other catalog products the customer may also want."""
    name = (product or {}).get("name", "")
    msgs = [
        {"role": "system", "content": _GUARD +
            " The customer is viewing one product. Suggest up to 3 OTHER products from the "
            "list they might also like (complementary or an upgrade). Reply with each as "
            "'#<id> <name> - <short why>'. Do not suggest the same product.\n\nProducts:\n" + _catalog_lines(products)},
        {"role": "user", "content": "Customer is viewing: " + name + ". Suggest add-ons or upgrades."},
    ]
    return await _chat(msgs, max_tokens=260)
