"""
Bot entry point.

Creates the Bot and Dispatcher instances, attaches routers and
middleware, configures logging, and starts polling (or webhook).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
)

from config.settings import settings
from bot.handlers import start, user_management, group_management, search, ad_info, server_management, printer_management, network_management, vmware_management, glpi_kb, tegridy_farms, talk
from bot.middlewares.auth import AuthMiddleware, PublicGlpiOnlyMiddleware, StrictPrivateAndDashboardMiddleware
from bot.middlewares.audit import AuditMiddleware
from bot.middlewares.rate_limit import RateLimitMiddleware
from bot.services.glpi_assignments import restore_persistent
from bot.services.talk_service import run_periodic_talk
from bot.services.printer_monitor import run_printer_alerts
from bot.services.network_alerts import run_network_alerts, run_network_autoscan, run_network_enrich_refresh, run_network_enrich_report
from bot.services.bot_messages import log_message, log_messages
from bot.services.audit_log import (
    archive_and_cleanup_audit_log,
    cleanup_audit_exports,
    maybe_export_audit_db,
)
from bot.services.db_maintenance import configure_sqlite, run_db_maintenance_loop

logger = logging.getLogger(__name__)

# Track bot start time for uptime calculation
_start_time: float = 0.0


def _setup_logging() -> None:
    """Configure root logger based on settings."""
    log_cfg = settings.log
    root = logging.getLogger()
    root.setLevel(log_cfg.level)

    formatter = logging.Formatter(log_cfg.format)

    # Console handler
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    # File handler
    try:
        if log_cfg.max_bytes > 0:
            file_handler = RotatingFileHandler(
                log_cfg.resolved_file,
                maxBytes=log_cfg.max_bytes,
                backupCount=log_cfg.backup_count,
                encoding="utf-8",
            )
        else:
            file_handler = logging.FileHandler(
                log_cfg.resolved_file, encoding="utf-8",
            )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as exc:
        root.warning("Cannot open log file: %s", exc)


def _get_storage():
    """
    Get FSM storage based on configuration.

    Uses Redis if REDIS_URL is configured, otherwise falls back to MemoryStorage.
    """
    if settings.redis.url:
        try:
            from aiogram.fsm.storage.redis import RedisStorage
            logger.info("Using Redis storage: %s", settings.redis.url.split("@")[-1])
            return RedisStorage.from_url(settings.redis.url)
        except ImportError:
            logger.warning("Redis storage requested but aiogram-redis not installed, using MemoryStorage")
        except Exception as e:
            logger.warning("Failed to connect to Redis (%s), using MemoryStorage", e)
    return MemoryStorage()


def _build_dispatcher() -> Dispatcher:
    """
    Create the Dispatcher, register routers and middleware.

    Router registration order matters: start router is first so that
    /start and /help work even if other routers have catch-all handlers.
    """
    dp = Dispatcher(storage=_get_storage())

    # -- Hard scope guard: only personas in DM + pinned dashboard callbacks ----
    dp.message.outer_middleware(StrictPrivateAndDashboardMiddleware())
    dp.callback_query.outer_middleware(StrictPrivateAndDashboardMiddleware())

    # -- Public gate: GLPI for everyone (inside the allowed scope), admin features for OWNER only ----
    dp.message.outer_middleware(PublicGlpiOnlyMiddleware())
    dp.callback_query.outer_middleware(PublicGlpiOnlyMiddleware())

    # -- Rate limiting middleware ----------------------------------------
    dp.message.outer_middleware(RateLimitMiddleware())

    # -- Register routers ------------------------------------------------
    dp.include_router(start.router)
    dp.include_router(glpi_kb.router)

    # Protected routers -- attach auth middleware
    for protected_router in (
        user_management.router,
        group_management.router,
        search.router,
        ad_info.router,
        server_management.router,
        printer_management.router,
        network_management.router,
        vmware_management.router,
        tegridy_farms.router,
        talk.router,
    ):
        protected_router.message.middleware(AuthMiddleware())
        protected_router.callback_query.middleware(AuthMiddleware())
        protected_router.message.middleware(AuditMiddleware())
        protected_router.callback_query.middleware(AuditMiddleware())
        dp.include_router(protected_router)

    # -- Register inline query handler -----------------------------------
    dp.inline_query.register(inline_search_handler)

    return dp


def _wrap_bot_send_methods(bot: Bot) -> None:
    methods = [
        "send_message",
        "send_document",
        "send_photo",
        "send_media_group",
        "send_animation",
        "send_video",
        "send_voice",
        "send_audio",
        "send_sticker",
    ]

    for name in methods:
        original = getattr(bot, name, None)
        if not original or not callable(original):
            continue

        async def _wrapped(*args, __orig=original, **kwargs):  # type: ignore[misc]
            result = await __orig(*args, **kwargs)
            try:
                if isinstance(result, list):
                    items = []
                    for msg in result:
                        chat = getattr(msg, "chat", None)
                        mid = getattr(msg, "message_id", None)
                        if chat is not None and mid is not None:
                            items.append((chat.id, mid))
                    if items:
                        await log_messages(items)
                else:
                    chat = getattr(result, "chat", None)
                    mid = getattr(result, "message_id", None)
                    if chat is not None and mid is not None:
                        await log_message(chat.id, mid)
            except Exception:
                logger.exception("Failed to track bot message")
            return result

        setattr(bot, name, _wrapped)


async def inline_search_handler(query: InlineQuery) -> None:
    """Inline queries are disabled.

    Mr. Hat must not react outside private chats and the pinned dashboard.
    """
    await query.answer(results=[], cache_time=1, is_personal=True)
    return

    # Require at least 2 characters
    if len(text) < 2:
        await query.answer(
            results=[],
            cache_time=5,
            is_personal=True,
        )
        return

    # Check authorization
    user_id = query.from_user.id
    if not settings.is_superadmin(user_id) and not settings.is_allowed_user(user_id):
        await query.answer(
            results=[],
            cache_time=1,
            is_personal=True,
        )
        return

    # Search users
    try:
        from bot.services.ad_service import ADService
        ad = ADService()
        result, error = await ad.search_users(text, limit=10)

        if error or result is None or result.count == 0:
            await query.answer(results=[], cache_time=30, is_personal=True)
            return

        results = []
        for user in result.users[:10]:
            sam = user.sam_account_name or "unknown"
            name = user.name or sam
            email = user.email or "нет email"
            status = "активен" if user.enabled else "отключён"

            results.append(
                InlineQueryResultArticle(
                    id=sam,
                    title=name,
                    description=f"@{sam} | {email} | {status}",
                    input_message_content=InputTextMessageContent(
                        message_text=f"/userinfo {sam}",
                    ),
                )
            )

        await query.answer(results=results, cache_time=60, is_personal=True)

    except Exception as e:
        logger.exception("Inline search error: %s", e)
        await query.answer(results=[], cache_time=10, is_personal=True)


async def main() -> None:
    """Application entry point."""
    global _start_time
    _start_time = time.time()

    _setup_logging()
    logger.info("Starting AD Management Bot")

    bot = Bot(
        token=settings.bot.token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    _wrap_bot_send_methods(bot)

    dp = _build_dispatcher()

    # Register bot commands in Telegram menu:
    # - default scope (everyone): only GLPI entrypoints
    await bot.set_my_commands(
        [
            BotCommand(command="glpi", description="GLPI меню"),
        ],
        scope=BotCommandScopeDefault(),
    )

    # - owner chat: admin entrypoint
    if settings.bot.owner_id:
        await bot.set_my_commands(
            [
                BotCommand(command="admin", description="Админ-меню"),
                BotCommand(command="glpi", description="GLPI меню"),
            ],
            scope=BotCommandScopeChat(chat_id=settings.bot.owner_id),
        )

    # Choose between webhook and polling mode
    if settings.bot.webhook_url:
        await _run_webhook(bot, dp)
    else:
        await _run_polling(bot, dp)


async def _run_polling(bot: Bot, dp: Dispatcher) -> None:
    """Run bot in polling mode (development)."""
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await restore_persistent(bot)
    except Exception as exc:
        logger.warning("Failed to restore GLPI reminders: %s", exc)

    # Ensure pinned GLPI dashboard is present and up-to-date.
    try:
        await glpi_kb.ensure_pinned_dashboard(bot)
    except Exception as exc:
        logger.warning("Failed to ensure pinned GLPI dashboard: %s", exc)

    # SQLite tuning
    try:
        configure_sqlite()
    except Exception as exc:
        logger.warning("SQLite configure failed: %s", exc)

    # Audit DB export + retention
    try:
        export_path = await maybe_export_audit_db(
            interval_hours=settings.db.audit_export_interval_hours,
            archive_dir=settings.db.audit_export_dir_path,
            compress=settings.db.audit_export_compress,
        )
        if export_path:
            logger.info("Audit DB export: %s", export_path)
    except Exception as exc:
        logger.warning("Audit DB export failed: %s", exc)

    retention_days = settings.db.audit_retention_days
    if retention_days > 0:
        try:
            removed = await archive_and_cleanup_audit_log(retention_days)
            if removed:
                logger.info("Audit log archive+cleanup: removed %d rows", removed)
        except Exception as exc:
            logger.warning("Audit log archive+cleanup failed: %s", exc)

    keep_days = settings.db.audit_export_keep_days
    if keep_days > 0:
        try:
            removed_files = cleanup_audit_exports(keep_days, settings.db.audit_export_dir_path)
            if removed_files:
                logger.info("Audit export cleanup: removed %d files", removed_files)
        except Exception as exc:
            logger.warning("Audit export cleanup failed: %s", exc)

    # IMPORTANT: do not send any startup announcements to group/channel chats.

    logger.info("Bot is ready. Polling started.")

    # Keep only internal maintenance loop (no chat output).
    db_maint_task = asyncio.create_task(run_db_maintenance_loop())
    try:
        await dp.start_polling(bot)
    finally:
        db_maint_task.cancel()
        try:
            await db_maint_task
        except asyncio.CancelledError:
            pass
        logger.info("Bot stopped.")
        await glpi_kb.glpi.close()
        await bot.session.close()


async def _run_webhook(bot: Bot, dp: Dispatcher) -> None:
    """Run bot in webhook mode (production)."""
    try:
        from aiohttp import web
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
    except ImportError:
        logger.error("aiohttp not installed, cannot run in webhook mode. Falling back to polling.")
        await _run_polling(bot, dp)
        return

    # Set webhook
    await bot.set_webhook(
        url=settings.bot.webhook_url,
        secret_token=settings.bot.webhook_secret or None,
        drop_pending_updates=True,
    )
    try:
        await restore_persistent(bot)
    except Exception as exc:
        logger.warning("Failed to restore GLPI reminders: %s", exc)

    # Ensure pinned GLPI dashboard is present and up-to-date.
    try:
        await glpi_kb.ensure_pinned_dashboard(bot)
    except Exception as exc:
        logger.warning("Failed to ensure pinned GLPI dashboard: %s", exc)

    # SQLite tuning
    try:
        configure_sqlite()
    except Exception as exc:
        logger.warning("SQLite configure failed: %s", exc)

    # Audit DB export + retention
    try:
        export_path = await maybe_export_audit_db(
            interval_hours=settings.db.audit_export_interval_hours,
            archive_dir=settings.db.audit_export_dir_path,
            compress=settings.db.audit_export_compress,
        )
        if export_path:
            logger.info("Audit DB export: %s", export_path)
    except Exception as exc:
        logger.warning("Audit DB export failed: %s", exc)

    retention_days = settings.db.audit_retention_days
    if retention_days > 0:
        try:
            removed = await archive_and_cleanup_audit_log(retention_days)
            if removed:
                logger.info("Audit log archive+cleanup: removed %d rows", removed)
        except Exception as exc:
            logger.warning("Audit log archive+cleanup failed: %s", exc)

    keep_days = settings.db.audit_export_keep_days
    if keep_days > 0:
        try:
            removed_files = cleanup_audit_exports(keep_days, settings.db.audit_export_dir_path)
            if removed_files:
                logger.info("Audit export cleanup: removed %d files", removed_files)
        except Exception as exc:
            logger.warning("Audit export cleanup failed: %s", exc)

    # IMPORTANT: do not send any startup announcements to group/channel chats.

    logger.info("Webhook set to: %s", settings.bot.webhook_url)

    # Create aiohttp app
    app = web.Application()

    # Background maintenance
    db_maint_task = asyncio.create_task(run_db_maintenance_loop())

    async def _cleanup_tasks(app: web.Application) -> None:
        db_maint_task.cancel()
        try:
            await db_maint_task
        except asyncio.CancelledError:
            pass

    app.on_cleanup.append(_cleanup_tasks)

    # Setup webhook handler
    webhook_handler = SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=settings.bot.webhook_secret or None,
    )
    webhook_handler.register(app, path="/webhook")
    setup_application(app, dp, bot=bot)

    # Run server
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(
        runner,
        host=settings.bot.webhook_host,
        port=settings.bot.webhook_port,
    )

    logger.info("Bot is ready. Webhook server started on %s:%d",
                settings.bot.webhook_host, settings.bot.webhook_port)

    try:
        await site.start()
        # Keep running
        await asyncio.Event().wait()
    finally:
        pass
        logger.info("Bot stopped.")
        await glpi_kb.glpi.close()
        await runner.cleanup()
        await bot.session.close()


def get_uptime() -> tuple[int, int, int]:
    """Get bot uptime as (hours, minutes, seconds)."""
    if _start_time == 0:
        return (0, 0, 0)
    uptime = int(time.time() - _start_time)
    hours, remainder = divmod(uptime, 3600)
    minutes, seconds = divmod(remainder, 60)
    return (hours, minutes, seconds)


if __name__ == "__main__":
    asyncio.run(main())
