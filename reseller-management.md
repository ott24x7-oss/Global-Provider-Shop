# Reseller Management

## What Was Reused

- `resellers`: approved reseller accounts and default discount.
- `users.credits`: reseller wallet balance.
- `products`: supplier catalog.
- `reseller_prices`: supplier-wide reseller price overrides.
- `orders`: existing order table with `is_reseller=1`.
- `stock_manager.py`: instant stock count and delivery key removal.
- `web_admin.py`: supplier admin backend.
- `reseller_panel.py`: Telegram reseller panel.

## Files Changed

- `reseller_api.py`: secure token, visibility, API, audit, and purchase service.
- `web_admin.py`: reseller API endpoints and supplier admin routes.
- `web/templates/resellers.html`: reseller list with API status.
- `web/templates/reseller_detail.html`: reseller management backend.
- `reseller_panel.py`: Telegram API Control Panel.
- `bot.py`: routes new reseller API callbacks.

## Database Schema

The app creates these tables automatically:

- `reseller_api_tokens`: hashed, revocable API tokens.
- `reseller_product_settings`: reseller product visibility, price, category, label, emoji, and stock visibility.
- `reseller_orders`: reseller API purchase records.
- `reseller_balance_ledger`: reseller balance movements.
- `audit_logs`: every API/auth/admin action result.
- `reseller_notifications`: future notification queue.
- `reseller_bot_connections`: API connection heartbeat records.
- `supplier_products`: supplier catalog sync marker.
- `supplier_inventory`: supplier inventory sync marker.

Existing `products`, `orders`, `users`, `resellers`, and `stock_backup` remain the source of truth.

## Token Design

Tokens look like:

```text
rs_live_<token_id>_<secret>
```

The raw token is shown only once during rotation/creation. The database stores only an HMAC-SHA256 hash using `RESELLER_API_SECRET`.

Set this Railway variable:

```env
RESELLER_API_SECRET=use-a-long-random-secret
PUBLIC_BASE_URL=https://your-domain.com
```

If `RESELLER_API_SECRET` is missing, the app falls back to `WEB_SECRET_KEY` or `BOT_TOKEN`.

## Reseller Lifecycle

1. User applies/becomes reseller.
2. Supplier approves from `/admin/resellers`.
3. Supplier opens reseller detail page.
4. Supplier rotates/generates API token.
5. Reseller adds token to their own bot backend.
6. Reseller manages visible products in bot or web admin.
7. Reseller bot fetches products and sends purchases through supplier API.

## Product Visibility

Default behavior: all active supplier products are visible.

Supplier or reseller can set per-product:

- visible/hidden
- price override
- category override
- custom label
- custom emoji
- show/hide stock

Hidden products are not returned from `GET /reseller/products` and do not show in the reseller bot shop.

## API Authentication

Use either header:

```http
Authorization: Bearer YOUR_TOKEN
```

or:

```http
X-Reseller-Token: YOUR_TOKEN
```

Disabled, rotated, invalid, missing, and rate-limited tokens are rejected and logged.

## API Routes

- `POST /reseller/check-token`
- `GET /reseller/products`
- `GET /reseller/balance`
- `GET /reseller/orders?filter=today|7d|30d|failed|refunded`
- `POST /reseller/purchase`
- `POST /reseller/disable-token`
- `POST /reseller/rotate-token`
- `GET /reseller/settings`
- `GET /reseller/categories`

## Purchase Flow

1. Reseller bot sends `product_id`, `quantity`, and optional `buyer_info`.
2. Backend validates token, reseller approval, product visibility, stock, and balance.
3. Backend deducts reseller wallet balance.
4. Backend creates existing `orders` row with `is_reseller=1`.
5. Backend creates `reseller_orders` row.
6. Auto products return delivery keys immediately.
7. Manual products return `pending` for supplier fulfillment.

## Example Payloads

### Products Response

```json
{
  "ok": true,
  "products": [
    {
      "id": 12,
      "name": "ChatGPT Go 3 months",
      "supplier_name": "ChatGPT Go 3 months",
      "emoji": "🤖",
      "category": "ai",
      "delivery_type": "auto",
      "price": 149,
      "retail_price": 199,
      "visible": true,
      "stock": 36,
      "stock_visible": true,
      "in_stock": true
    }
  ]
}
```

### Balance Response

```json
{
  "ok": true,
  "balance": 2500,
  "formatted_balance": "₹2,500"
}
```

### Purchase Response

```json
{
  "ok": true,
  "order_id": 1042,
  "status": "delivered",
  "product_id": 12,
  "product_name": "ChatGPT Go 3 months",
  "quantity": 1,
  "amount_charged": 149,
  "formatted_amount": "₹149",
  "delivery_type": "auto",
  "delivered_qty": 1,
  "delivery_payload": ["CODE-123"],
  "balance": 2351
}
```

### Token Disabled Error

```json
{
  "ok": false,
  "error": "token_disabled",
  "message": "Reseller API token is disabled."
}
```

## Failure Cases

- `missing_token`: request has no token.
- `invalid_token`: token hash not found.
- `token_disabled`: token was disabled or rotated.
- `reseller_disabled`: reseller is not approved.
- `product_not_found`: product is inactive or missing.
- `product_hidden`: product is disabled for this reseller.
- `insufficient_balance`: reseller wallet cannot cover purchase.
- `out_of_stock`: auto stock is not enough.
- `rate_limited`: too many API requests in a short time.

## Admin Actions

From `/admin/resellers`:

- approve or remove reseller
- view token status and product count
- open reseller detail

From `/admin/resellers/<user_id>`:

- rotate API key
- disable API
- add/deduct/set balance
- manage product visibility and overrides
- review recent orders
- filter recent orders
- export reseller orders CSV
- view audit logs

## Telegram Reseller Panel

Resellers can open `/reseller` and use:

- API Control Panel
- Manage Products
- Integration Instructions
- How to Connect
- Recent Orders
- Rotate API Key
- Disable API

Raw API token is shown only after rotation.
