# Telegram Button Styling

## Changed files

- `button_styles.py` centralizes semantic button styling.
- `product_visuals.py` centralizes product emoji, product labels, stock-aware product button creation, and product card text.
- `update_notifier.py` centralizes update channel/group/direct-user notification posts.
- `admin_panel.py`, `user_panel.py`, `payment.py`, `upi_payment.py`, `paypal_gmail.py`, `referral_panel.py`, `reseller_panel.py`, `force_join.py`, and `appearance.py` now route inline keyboard markup through the styling helper.
- `webapp.py` uses the raw payload helper for its manual Bot API deposit button.
- `web_admin.py` triggers stock and price update notifications from backend stock/price changes.

## Style mapping

Telegram supports only these styles:

- `primary`: main CTA actions such as buy, pay, deposit, continue, confirm order, top up, and open shop.
- `success`: positive completion actions such as approve, paid, activate, redeem, delivered, and apply.
- `danger`: risky/destructive actions such as cancel, delete, clear all, reject, ban, deduct, reset, remove, and stop.
- No style: neutral navigation such as back, home, admin, menu, refresh, categories, profile, support, history, and noop labels.

Product shortcut buttons use live stock:

- auto product with stock `> 0`: `success`
- auto product with stock `0`: `danger`
- manual product: neutral

## Framework limitation

This project uses `python-telegram-bot==21.6`, which does not expose `style` as a named `InlineKeyboardButton` or `KeyboardButton` argument. The helper passes Telegram Bot API 9.4+ button styles through `api_kwargs={"style": "..."}`.

Older Telegram clients may ignore the style field and render normal buttons. Callback data and existing handlers are unchanged.

## Adding new styled buttons

Prefer the semantic helper for new code:

```python
from button_styles import styled_button

styled_button("Buy Now", callback_data=f"order_wallet_{pid}", action_type="buy")
styled_button("Approve", callback_data=f"payapprove_{rid}", action_type="approve")
styled_button("Reject", callback_data=f"payreject_{rid}", action_type="reject")
```

Existing direct `InlineKeyboardButton(...)` calls are also styled when wrapped by `InlineKeyboardMarkup(...)` in the updated modules.

For product lists:

```python
from product_visuals import buildProductButton

buildProductButton(product)
```

For raw Bot API JSON payloads:

```python
from button_styles import raw_button

raw_button("Open Deposit", callback_data="pay_topup_menu", action_type="deposit")
```
