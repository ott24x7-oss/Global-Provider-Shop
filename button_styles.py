"""
Central Telegram button styling helpers.

Telegram Bot API 9.4+ supports the raw ``style`` field on keyboard buttons.
python-telegram-bot 21.6 does not expose it as a named constructor argument, so
we pass it through api_kwargs while preserving existing callback/url/web_app
payloads.
"""
from __future__ import annotations

from typing import Any, Iterable

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup as PTBInlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup as PTBReplyKeyboardMarkup,
)
import stock_manager as _stock_manager

BUTTON_STYLES = {"primary", "success", "danger"}

PRIMARY_TOKENS = (
    "buy now", "open shop", "shop now", "browse shop", "deposit now",
    "top up", "pay & top up", "continue", "view products", "confirm order",
    "place order", "add funds",
)
PRIMARY_CALLBACK_PREFIXES = (
    "order_wallet_", "confirm_", "pay_topup", "pay_method_", "pay_change_method",
)

SUCCESS_TOKENS = (
    "confirm payment", "i paid", " paid", "approved", "approve", "activate",
    "redeem", "success", "delivered", "apply now", "keep ", "green -",
)
SUCCESS_CALLBACK_PREFIXES = (
    "payapprove_", "ref_wd_approve_", "user_redeem_voucher",
    "confirm_reseller_apply", "brand_",
)

DANGER_TOKENS = (
    "cancel", "delete", "clear all", "remove", "ban user", "banned", "reject", "disable",
    "close", "reset", "stop", "deduct", "yes delete", "yes, clear all", "red -",
)
DANGER_CALLBACK_PREFIXES = (
    "cancel", "confirmcancel_", "admin_delconfirm_", "vstk_confirmclear_",
    "payreject_", "ref_wd_reject_", "ban_", "admin_deduct", "upi_cancel",
)

NEUTRAL_TOKENS = (
    "back", "home", "main menu", "admin", "refresh", "help", "profile",
    "orders", "support", "category", "categories", "history", "noop",
)


def get_button_style(action_type: str | None = None, text: str = "", callback_data: Any = None) -> str | None:
    """Return Telegram style name for a semantic action, or None for neutral."""
    explicit = (action_type or "").strip().lower()
    if explicit in BUTTON_STYLES:
        return explicit
    if explicit in {"checkout", "buy", "pay", "deposit", "open", "continue", "confirm", "next", "place_order"}:
        return "primary"
    if explicit in {"approve", "success", "done", "delivered", "activate", "redeem", "paid"}:
        return "success"
    if explicit in {"cancel", "delete", "reject", "disable", "ban", "close", "stop", "remove", "reset"}:
        return "danger"
    if explicit in {"back", "menu", "refresh", "list", "category", "profile", "support", "neutral"}:
        return None

    label = str(text or "").lower()
    data = str(callback_data or "").lower()
    if data == "noop" or any(token in label for token in NEUTRAL_TOKENS):
        return None
    if any(data.startswith(prefix) for prefix in DANGER_CALLBACK_PREFIXES) or any(token in label for token in DANGER_TOKENS):
        return "danger"
    if any(data.startswith(prefix) for prefix in SUCCESS_CALLBACK_PREFIXES) or any(token in label for token in SUCCESS_TOKENS):
        return "success"
    if any(data.startswith(prefix) for prefix in PRIMARY_CALLBACK_PREFIXES) or any(token in label for token in PRIMARY_TOKENS):
        return "primary"
    return None


def _api_kwargs_with_style(button: Any, style: str | None) -> dict[str, Any] | None:
    api_kwargs = dict(getattr(button, "api_kwargs", None) or {})
    if style:
        api_kwargs["style"] = style
    return api_kwargs or None


def styled_button(text: str, callback_data: Any = None, action_type: str | None = None, **extra_options: Any) -> InlineKeyboardButton:
    """Build an InlineKeyboardButton with a semantic Telegram style."""
    style = get_button_style(action_type, text, callback_data)
    api_kwargs = dict(extra_options.pop("api_kwargs", None) or {})
    if style:
        api_kwargs["style"] = style
    return InlineKeyboardButton(text, callback_data=callback_data, api_kwargs=api_kwargs or None, **extra_options)


def _button_overrides() -> dict:
    """Admin label/style overrides keyed by callback_data (cached in database)."""
    try:
        import database as _db
        return _db.get_button_overrides()
    except Exception:
        return {}


def _style_inline_button(button: InlineKeyboardButton) -> InlineKeyboardButton:
    text = button.text
    forced = None
    cb = button.callback_data
    if cb:
        ov = _button_overrides().get(cb)
        if ov:
            if ov.get("label"):
                text = ov["label"]
            if ov.get("style"):
                forced = ov["style"]            # 'primary' | 'success' | 'danger' | 'none'
    if forced:
        style = None if forced == "none" else forced
    else:
        style = get_button_style(text=button.text, callback_data=cb)
    api_kwargs = dict(getattr(button, "api_kwargs", None) or {})
    if forced == "none":
        api_kwargs.pop("style", None)           # admin forced neutral → strip any style
    elif style:
        api_kwargs["style"] = style
    return InlineKeyboardButton(
        text=text,
        url=button.url,
        callback_data=cb,
        switch_inline_query=button.switch_inline_query,
        switch_inline_query_current_chat=button.switch_inline_query_current_chat,
        callback_game=button.callback_game,
        pay=button.pay,
        login_url=button.login_url,
        web_app=button.web_app,
        switch_inline_query_chosen_chat=button.switch_inline_query_chosen_chat,
        api_kwargs=api_kwargs or None,
    )


def StyledInlineKeyboardMarkup(inline_keyboard: Iterable[Iterable[InlineKeyboardButton]], *args: Any, **kwargs: Any) -> PTBInlineKeyboardMarkup:
    """Drop-in replacement for InlineKeyboardMarkup that styles button copies."""
    rows = [[_style_inline_button(button) for button in row] for row in inline_keyboard]
    return PTBInlineKeyboardMarkup(rows, *args, **kwargs)


def styled_keyboard_button(text: str, action_type: str | None = None, **extra_options: Any) -> KeyboardButton:
    """Build a reply KeyboardButton with a semantic Telegram style."""
    style = get_button_style(action_type, text)
    api_kwargs = dict(extra_options.pop("api_kwargs", None) or {})
    if style:
        api_kwargs["style"] = style
    return KeyboardButton(text, api_kwargs=api_kwargs or None, **extra_options)


def _style_keyboard_button(button: str | KeyboardButton) -> str | KeyboardButton:
    if isinstance(button, str):
        style = get_button_style(text=button)
        return KeyboardButton(button, api_kwargs={"style": style}) if style else button
    style = get_button_style(text=button.text)
    return KeyboardButton(
        text=button.text,
        request_contact=button.request_contact,
        request_location=button.request_location,
        request_poll=button.request_poll,
        web_app=button.web_app,
        request_chat=button.request_chat,
        request_users=button.request_users,
        api_kwargs=_api_kwargs_with_style(button, style),
    )


def StyledReplyKeyboardMarkup(keyboard: Iterable[Iterable[str | KeyboardButton]], *args: Any, **kwargs: Any) -> PTBReplyKeyboardMarkup:
    """Drop-in replacement for ReplyKeyboardMarkup with style-aware buttons."""
    rows = [[_style_keyboard_button(button) for button in row] for row in keyboard]
    return PTBReplyKeyboardMarkup(rows, *args, **kwargs)


def raw_button(text: str, callback_data: str | None = None, action_type: str | None = None, **extra_options: Any) -> dict[str, Any]:
    """Build a raw Bot API button dict for manual HTTP payloads."""
    button = {"text": text, **extra_options}
    if callback_data is not None:
        button["callback_data"] = callback_data
    style = get_button_style(action_type, text, callback_data)
    if style:
        button["style"] = style
    return button


def getProductButtonStyle(product: dict[str, Any] | None) -> str | None:
    """Stock-aware product shortcut style."""
    if not product:
        return None
    if str(product.get("delivery_type") or "").lower() != "auto":
        return None
    stock = _stock_manager.get_stock_count(product.get("stock_file") or "")
    return "success" if stock > 0 else "danger"
