"""
Telegram Shop Bot v5
Entry point — dual payment, payment methods management
"""
import os, asyncio, shutil, json, logging
from aiohttp import web
from telegram import Update, MenuButtonCommands, MenuButtonWebApp, WebAppInfo
from telegram.ext import (
    ApplicationBuilder, CommandHandler,
    CallbackQueryHandler, MessageHandler,
    filters, ContextTypes
)
import database as db
import force_join
import appearance
from config import BOT_TOKEN, WEBAPP_URL


from reseller_panel import cmd_reseller_home, reseller_callback
from admin_panel import (
    admin_panel, admin_callback,
    cmd_topup, cmd_broadcast, cmd_addstock,
    cmd_cancel, cmd_endchat, cmd_subscription,
    handle_admin_text, handle_admin_photo, handle_admin_document,
    is_admin, is_staff
)
from user_panel import (
    cmd_start, cmd_webapp, cmd_shop, cmd_balance, cmd_myorders,
    cmd_help, cmd_recharge, cmd_track, cmd_blogs,
    user_callback,
    handle_user_text, handle_user_photo,
    handle_keyboard_text, set_bot_commands
)

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await force_join.handle_admin_text(update, context): return
    if await appearance.handle_admin_text(update, context): return
    if await handle_keyboard_text(update, context): return
    if await handle_user_text(update, context):     return
    if await handle_admin_text(update, context):    return

async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await handle_user_photo(update, context):     return
    if await handle_admin_photo(update, context):    return

async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await handle_admin_document(update, context): return

async def _offer_job(context: ContextTypes.DEFAULT_TYPE):
    """Hourly auto-offer post — the poster self-gates by IST window + enable toggle."""
    try:
        import update_notifier
        await asyncio.get_running_loop().run_in_executor(None, update_notifier.post_offer_now)
    except Exception as e:
        print("offer job error:", e)

async def _social_job(context: ContextTypes.DEFAULT_TYPE):
    """Hourly fake social-proof poster — self-gates by each notification's interval + toggle."""
    try:
        import update_notifier
        await asyncio.get_running_loop().run_in_executor(None, update_notifier.post_social_proof)
    except Exception as e:
        print("social job error:", e)

async def error_handler(update, context):
    """Silently ignore expired callback query errors. Log everything else."""
    err = context.error
    err_str = str(err).lower()
    ignored = [
        "query is too old",
        "response timeout expired",
        "query id is invalid",
        "message is not modified",
        "message to edit not found",
        "message can't be deleted",
        "chat not found",
        "bot was blocked by the user",
        "user is deactivated",
    ]
    if any(msg in err_str for msg in ignored):
        return
    import traceback
    print(f"⚠️ Bot error: {err}")
    if update:
        print(f"   Update: {update}")
    traceback.print_exception(type(err), err, err.__traceback__)

# ══════════════════════════════════════════════════
# MINI WEB API — for the website to fetch products
# ══════════════════════════════════════════════════
async def web_api():
    """Simple aiohttp web server that exposes bot data as JSON API."""
    async def handle_products(request):
        try:
            products = db.get_products()
            safe = []
            for p in products:
                safe.append({
                    "id":            p.get("id"),
                    "name":          p.get("name",""),
                    "emoji":         p.get("emoji","📦"),
                    "price":         p.get("price",0),
                    "delivery_type": p.get("delivery_type","manual"),
                    "category":      p.get("category","other"),
                    "description":   p.get("description",""),
                })
            return web.Response(
                text=json.dumps(safe),
                content_type="application/json",
                headers={"Access-Control-Allow-Origin": "*"})
        except Exception as e:
            return web.Response(text=json.dumps({"error": str(e)}),
                                content_type="application/json", status=500)

    async def handle_stats(request):
        try:
            conn = db.get_db()
            users    = conn.execute("SELECT COUNT(*) FROM users WHERE approved=1").fetchone()[0]
            orders   = conn.execute("SELECT COUNT(*) FROM orders WHERE status='delivered'").fetchone()[0]
            products = conn.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0]
            conn.close()
            return web.Response(
                text=json.dumps({"users": users, "orders": orders, "products": products}),
                content_type="application/json",
                headers={"Access-Control-Allow-Origin": "*"})
        except Exception as e:
            return web.Response(text=json.dumps({"users":500,"orders":2000,"products":50}),
                                content_type="application/json")

    async def handle_health(request):
        return web.Response(text=json.dumps({"status":"ok"}),
                            content_type="application/json")

    web_app = web.Application()
    web_app.router.add_get("/api/products", handle_products)
    web_app.router.add_get("/api/stats",    handle_stats)
    web_app.router.add_get("/health",       handle_health)
    runner  = web.AppRunner(web_app)
    await runner.setup()
    port    = int(os.environ.get("API_PORT", "8081"))
    site    = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"✅ Web API running on port {port}")
    return runner


async def main():
    # Telegram API URLs embed the bot token; the httpx client logs the full URL
    # at INFO, leaking the token into logs. Keep HTTP client loggers quiet.
    for _noisy in ("httpx", "httpcore"):
        logging.getLogger(_noisy).setLevel(logging.WARNING)

    # ── Ensure folders exist ──
    for d in ["data", "data/stock", "images", "logs"]:
        os.makedirs(d, exist_ok=True)

    db.init_db()
    try:
        _dbsz = os.path.getsize(db.DATABASE_FILE) if os.path.exists(db.DATABASE_FILE) else 0
        print("📁 Database: %s (abs %s) — %d bytes" % (db.DATABASE_FILE, os.path.abspath(db.DATABASE_FILE), _dbsz))
    except Exception:
        pass
    db.warm_caches()

    # ── Auto-restore stock from DB backup if files missing/empty ──
    try:
        restored = db.restore_stock_from_backup()
        if restored > 0:
            print(f"✅ Stock restored for {restored} products from DB backup")
        else:
            print("✅ Stock files OK")
    except Exception as e:
        print(f"⚠️ Stock restore: {e}")

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(30)
        .get_updates_connect_timeout(30)
        .get_updates_read_timeout(30)
        .get_updates_write_timeout(30)
        .get_updates_pool_timeout(30)
        .build()
    )

    app.add_error_handler(error_handler)

    # ── License gate: rented-bot lock. Runs before EVERYTHING (group -2). When the
    # console says the rent lapsed, the operator/admin is blocked + shown a renew
    # prompt; customers keep shopping. No-op unless LICENSE_API_URL + LICENSE_KEY set.
    import license_client
    app.add_handler(MessageHandler(filters.ALL, license_client.tg_guard), group=-2)
    app.add_handler(CallbackQueryHandler(license_client.tg_guard), group=-2)
    license_client.start_heartbeat()

    # ── Force-Join gate: guard runs before everything (group -1); verify + admin in group 0 ──
    app.add_handler(MessageHandler(filters.ALL, force_join.guard), group=-1)
    app.add_handler(CallbackQueryHandler(force_join.guard), group=-1)
    app.add_handler(CallbackQueryHandler(force_join.verify_callback, pattern=r"^fj_check$"))
    app.add_handler(CallbackQueryHandler(force_join.admin_callback,  pattern=r"^fja_"))
    app.add_handler(CallbackQueryHandler(appearance.admin_callback,  pattern=r"^appr_"))

    # User commands
    for cmd, fn in [
        ("start",    cmd_start),
        ("webapp",   cmd_webapp),
        ("shop",     cmd_shop),
        ("balance",  cmd_balance),
        ("recharge", cmd_recharge),
        ("myorders", cmd_myorders),
        ("track",    cmd_track),
        ("help",     cmd_help),
        ("blogs",    cmd_blogs),
        ("reseller", cmd_reseller_home),
    ]:
        app.add_handler(CommandHandler(cmd, fn))

    # Admin commands
    for cmd, fn in [
        ("admin",     admin_panel),
        ("topup",     cmd_topup),
        ("broadcast", cmd_broadcast),
        ("addstock",  cmd_addstock),
        ("cancel",    cmd_cancel),
        ("endchat",   cmd_endchat),
        ("subscription", cmd_subscription),
    ]:
        app.add_handler(CommandHandler(cmd, fn))

    # Admin callbacks
    app.add_handler(CallbackQueryHandler(
        admin_callback,
        pattern=(
            r"^(admin_|admin_ref_|admin_sales_|admin_bstock_|admin_bulk_stock|admin_bulk_delivery|admin_bulk_delivery_auto|admin_bulk_delivery_manual|admin_bdel_sel_|admin_bdel_all_|admin_bdel_none_|admin_bdel_confirm_|admin_new_category|admin_rename_cat_menu|admin_renamecat_|admin_delete_prod_|admin_confirm_delete_|admin_del_|admin_delconfirm_|admin_view_stock|vstk_prod_|vstk_del_|vstk_clear_|vstk_confirmclear_|edittype_|settype_|approve_|deny_|ban_|unban_|bulk_approve_all"
            r"|res_approve_|res_do_approve_|res_reject_|res_remove_|res_setdisc_"
            r"|viewprod_|getlink_|buylinks_|editresprice_|editdesc_|editcat_|setcat_|aipromo_"
            r"|credit_|addcr_|deductcr_|customcr_"
            r"|stockadd_|genvoucher_|editprice_|toggleprod_|setimage_|setcat_"
            r"|vieworder_|orderprocess_|ordertime_|orderdeliver_|ordercancel_"
            r"|chatuser_|chatask_|chatcustom_|endchat"
            r"|replyreq_|removemod_|acceptchat_"
            r"|admin_paymethods|pm_view_|pm_toggle_|pm_delete_|pm_setqr_|pm_editval_|pm_editnote_|pm_editlink_|pm_upilink_|pm_add"
            r"|admin_payments|admin_payments_all|viewpayment_|payapprove_|payreject_|viewscreenshot_"
            r"|admin_stock_check|bulkeditprice_|pm_add_start|pm_add_type_|pk_|pks_|pkc_)"
        )
    ))

    # Reseller callbacks
    app.add_handler(CallbackQueryHandler(
        reseller_callback,
        pattern=r"^(res_shop|res_cat_|res_buy_|res_order_|res_qty_|res_confirm_|res_cancel_buy|res_trackorder_|res_orders|res_balance|res_account|res_help|res_home|res_api|res_api_products|res_api_toggle_|res_api_instructions|res_api_connect|res_api_ai|res_api_orders|res_api_orders_|res_api_rotate|res_api_disable)"
    ))

    # User callbacks
    app.add_handler(CallbackQueryHandler(
        user_callback,
        pattern=(
            r"^(ai_|buy_|buynow_|order_wallet_|order_paynow_"
            r"|qty_wallet_|qty_paynow_"
            r"|confirm_wallet_|confirm_paynow_"
            r"|customqty_wallet_|customqty_paynow_"
            r"|cancel_buy|reorder_"
            r"|user_|goto_|trackorder_|cancelorder_|confirmcancel_"
            r"|cat_|brand_|userchat_"
            r"|pay_topup_|pay_method_|pay_cancel"
            r"|upi_paid|upi_cancel|pay_verify_now"
            r"|pp_paid|pp_cancel"
            r"|nav_back|apply_reseller|confirm_reseller_apply|open_reseller|reseller_status"
            r"|pay_change_method|shop_all_products|shop_auto_delivery|shop_manual_delivery|autop_|manualp_|shop_page_|shop_refresh_|shop_cats|notif_menu|notif_toggle|devapi_menu|withdraw_menu|community_home|msgroup|coming_soon|coming_p_|bpage_|noop)"
        )
    ))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, photo_handler))
    app.add_handler(MessageHandler(filters.Document.FileExtension("txt"), document_handler))

    # Hourly auto-offer poster — the job self-gates by IST window + the enable toggle
    if app.job_queue:
        app.job_queue.run_repeating(_offer_job, interval=3600, first=120, name="auto_offers")
        print("✅ Auto-offer job scheduled (hourly, gated 9am–10pm IST)")
        try:
            from payment import payment_autoverify_job
            app.job_queue.run_repeating(payment_autoverify_job, interval=120, first=45, name="payment_autoverify")
            print("✅ Payment auto-verify job scheduled (every 120s — catches missed 'I Paid' taps)")
        except Exception as _e:
            print("⚠️ Payment auto-verify job not scheduled:", _e)
        app.job_queue.run_repeating(_social_job, interval=3600, first=240, name="social_proof")
        print("✅ Social-proof job scheduled (hourly, gated by interval + 8am–11pm IST)")

    print("🤖 Telegram Shop Bot v5 starting...")
    # Start web API for website
    api_runner = await web_api()

    async with app:
        await set_bot_commands(app)
        try:
            menu_button = MenuButtonCommands()
            if WEBAPP_URL:
                menu_button = MenuButtonWebApp(text="🛍 Shop", web_app=WebAppInfo(url=WEBAPP_URL))
            await app.bot.set_chat_menu_button(menu_button=menu_button)
            print("✅ Bot menu button:", "🛍 Shop" if WEBAPP_URL else "Commands")
        except Exception as _e:
            print("menu button error:", _e)
        await app.updater.start_polling(drop_pending_updates=True, timeout=30, read_timeout=30)
        await app.start()
        print("✅ Bot is RUNNING!")
        print("📋 Features: Wallet Pay | Direct Pay | UPI/Crypto/BTC/USDT/LTC/Binance")
        try:
            await asyncio.Event().wait()
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            print("🛑 Stopping...")
            await app.updater.stop()
            await app.stop()
            await app.shutdown()
            await api_runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
