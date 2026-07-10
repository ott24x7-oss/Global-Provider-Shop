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

3. **(Recommended)** Attach a Railway **Volume** mounted at `/app/data` so the database persists across redeploys.
4. Deploy, then open Telegram and send **`/admin`** to set up products, payment methods, force-join channels, and branding (**🎨 Appearance**).

## 🧩 What's inside
Product shop with live stock · wallet & deposits · UPI / Binance / USDT / PayPal payments with **Gmail auto-verification** · **force-join** channel gate · **appearance editor** (welcome + button labels) · resellers · broadcasts · web admin dashboard.

> ⚠️ A Telegram bot token can run **only one** instance. Use a unique token for this bot.
