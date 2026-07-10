# Global Provider Shop TG Bot

A Telegram digital-product shop bot (Python · python-telegram-bot 21.6 · Flask web admin). Starts with an **empty database**; you configure everything from the in-bot Admin Panel (`/admin`) and the web dashboard.

## 🚀 Deploy on Railway
1. Create a Railway service from this repo.
2. Set **Variables**:

   | Variable | Required | Notes |
   |---|---|---|
   | `BOT_TOKEN` | ✅ | A **new** token from @BotFather (must be unique — a token can run only ONE bot) |
   | `ADMIN_IDS` | ✅ | Your Telegram numeric ID(s), comma-separated (from @userinfobot). Global Provider Shop: `829838583` |
   | `MISE_PYTHON_GITHUB_ATTESTATIONS` | ✅ | Set to `false` — required for the build to succeed |
   | `WEBAPP_BRAND` | recommended | Brand name shown in the Mini App / web pages — `Global Provider Shop` |
   | `ADMIN_CONTACT` | optional | Support username shown to customers (no `@`) |
   | `ADMIN_SECRET` | recommended | Password for the web dashboard |
   | `WEB_SECRET_KEY` | recommended | Keeps admin sessions alive across restarts |
   | `IMAP_EMAIL` / `IMAP_APP_PASSWORD` | optional | Gmail + App Password for payment auto-verify (add `_2`…`_9` for more inboxes). Global Provider Shop: `Sharmaabbu17@gmail.com` |
   | `PAYPAL_EMAIL` / `PAYPAL_GMAIL` | optional | Your PayPal receiving address + the Gmail that gets its notifications |
   | `SITE_URL` | recommended | Public website domain, e.g. `https://globalprovidershop.com` — used for canonical / OG / sitemap URLs |
   | `MINIAPP_HOST` | optional | Host that serves the Mini App at its root, e.g. `app.globalprovidershop.com` — its `/` 302-redirects to `/webapp` |

3. **(Recommended)** Attach a Railway **Volume** mounted at `/app/data` so the database persists across redeploys.
4. Deploy, then open Telegram and send **`/admin`** to set up products, payment methods, force-join channels, and branding (**🎨 Appearance**).

## 🌐 Public website (SEO)
The same Railway service also serves a public, server-rendered marketing site — good for SEO and for sharing outside Telegram:

| Path | Page |
|---|---|
| `/` | Home (hero, categories, featured products) |
| `/products`, `/products?cat=streaming` | Catalog + category filter |
| `/product/<id>/<slug>` | Product page (with Product structured data) |
| `/about` · `/faq` · `/contact` | Trust pages (FAQ has FAQ schema) |
| `/terms` · `/privacy` | Legal pages |
| `/sitemap.xml` · `/robots.txt` | Auto-generated for search engines |

Built-in SEO: unique title/description per page, canonical + Open Graph + Twitter tags, JSON-LD (Organization, WebSite, Product, ItemList, FAQPage), a dynamic sitemap, and a mobile-first design. All content (products, prices, brand name, accent colors, support handle) comes from your DB / the **🎨 Appearance** admin page — no code edits needed.

### Domains
Add both to the **same** Railway service (Settings → Networking → Custom Domain):
1. `globalprovidershop.com` → the website (also set `SITE_URL` to it).
2. `app.globalprovidershop.com` → the Mini App. Set `MINIAPP_HOST` to it, then point the bot's WebApp button to `https://app.globalprovidershop.com/webapp`.

After DNS is live, submit `https://globalprovidershop.com/sitemap.xml` in Google Search Console.

## 🧩 What's inside
Product shop with live stock · wallet & deposits · UPI / Binance / USDT / PayPal payments with **Gmail auto-verification** · **force-join** channel gate · **appearance editor** (welcome + button labels) · resellers · broadcasts · web admin dashboard.

> ⚠️ A Telegram bot token can run **only one** instance. Use a unique token for this bot.
