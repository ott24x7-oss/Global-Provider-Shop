"""
run_all.py — Starts Flask Web Admin + Telegram Bot together on Railway.
"""
import os, sys, threading, asyncio, logging

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO)
log = logging.getLogger("launcher")

# Telegram API URLs embed the bot token; the httpx client logs the full URL at
# INFO, which would leak the token into deploy logs. Keep HTTP loggers quiet.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ── Create required folders before any imports ──
for _d in ["stock","data","images","logs","web","web/templates","web/static"]:
    os.makedirs(_d, exist_ok=True)

def run_flask():
    try:
        from web_admin import app
        port = int(os.environ.get("PORT", 8080))
        log.info(f"🌐 Web admin starting on port {port}")
        try:
            from waitress import serve
            log.info("⚡ Serving web on waitress (production WSGI)")
            serve(app, host="0.0.0.0", port=port, threads=4, channel_timeout=120)
        except ImportError:
            app.run(host="0.0.0.0", port=port,
                    debug=False, use_reloader=False, threaded=True)
    except Exception as e:
        log.error(f"Flask crashed: {e}", exc_info=True)

if __name__ == "__main__":
    import database as db
    db.init_db()
    log.info("DB initialized before web startup")

    # Flask in background thread
    flask_thread = threading.Thread(target=run_flask, daemon=True, name="flask")
    flask_thread.start()
    log.info("✅ Flask thread started")

    # Bot in main thread (asyncio)
    import database as db
    db.init_db()
    log.info("✅ DB initialized")

    import bot
    asyncio.run(bot.main())
