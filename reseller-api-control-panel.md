# Reseller API Control Panel

## Feature Overview

The API Control Panel lets approved API users connect their own website or Telegram bot to this supplier backend. They can fetch visible products, manage product visibility, check balance, view API orders, rotate keys, disable access, and submit purchases through authenticated API endpoints.

Normal users see the API Control Panel button and can apply for access. Approved users see the full management panel.

## Database Schema

- `resellers`: reseller/API user approval and discount status.
- `reseller_api_tokens`: hashed API tokens, status, last use, rotation, and disabled timestamps.
- `reseller_product_settings`: per-reseller product visibility and overrides.
- `reseller_balance_ledger`: wallet movements for API users.
- `reseller_orders`: API purchase history and delivery result.
- `audit_logs`: auth/API/admin events.
- `reseller_bot_connections`: connection heartbeat tracking.
- `supplier_products` and `supplier_inventory`: supplier mapping tables.

## Token Lifecycle

1. Admin approves API user from `/admin/resellers`.
2. User opens API Control Panel and taps `Regenerate Key`.
3. Raw token is shown once.
4. Backend stores only the token hash.
5. Rotated or disabled tokens are rejected.

Use:

```http
Authorization: Bearer YOUR_TOKEN
```

## Visibility Logic

Each API user can show or hide assigned products. Only visible products are returned from:

```http
GET /reseller/products
```

Admin can manage product visibility and pricing from `/admin/resellers/<user_id>`.

## Purchase Flow

1. API user fetches products.
2. Their website/bot adds profit percent or custom amount for their customer price.
3. Customer orders on their bot/site.
4. Their bot calls `POST /reseller/purchase`.
5. Supplier backend checks token, balance, visibility, and stock.
6. Supplier wallet amount is deducted from API user balance.
7. Supplier order is created in admin panel.
8. Instant delivery keys are returned to the API user bot.
9. API user bot delivers keys to their customer.

## Error Responses

Missing token:

```json
{"ok": false, "error": "missing_token", "message": "API token is required."}
```

Disabled token:

```json
{"ok": false, "error": "token_disabled", "message": "Reseller API token is disabled."}
```

Insufficient balance:

```json
{"ok": false, "error": "insufficient_balance", "message": "Reseller balance is insufficient."}
```

## Admin Tools

Admin can:

- approve or remove API users
- set balance
- rotate or disable token
- manage visible products
- set custom price/label/emoji/category
- view API order history
- view audit logs
- export reseller/API activity

## Integration Endpoints

```http
GET /reseller/products
GET /reseller/balance
GET /reseller/orders
POST /reseller/purchase
POST /reseller/check-token
POST /reseller/rotate-token
POST /reseller/disable-token
GET /reseller/settings
GET /reseller/categories
```

## Bot Integration Notes

Store API token and base URL in the reseller bot database. Do not hardcode secrets in source files.

If messages use premium/custom emoji or formatted delivery keys, send Telegram messages with `parse_mode="HTML"` and escape customer-supplied text.
