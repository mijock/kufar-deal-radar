from __future__ import annotations

import asyncio
import logging

from app.bot.app import (
    create_bot,
    create_dispatcher,
    send_admin_notification,
    send_deal_alert,
)
from app.bot.handlers import BotContext
from app.config import get_settings
from app.db.repository import Database
from app.kufar.client import KufarClient
from app.llm.gemini_evaluator import GeminiEvaluator
from app.llm.queue_worker import EvaluationQueueWorker
from app.logging_config import setup_logging
from app.scheduler import MonitoringScheduler

logger = logging.getLogger(__name__)


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)

    db = Database(settings.database_path)
    await db.connect()

    kufar_client = KufarClient(timeout_sec=settings.kufar_request_timeout_sec)
    evaluator = GeminiEvaluator(
        api_key=settings.gemini_api_key,
        proxy_url=settings.llm_proxy_url,
        timeout_sec=settings.llm_request_timeout_sec,
    )
    bot = create_bot(settings)

    async def notify_admins(text: str) -> None:
        await send_admin_notification(bot, settings.admin_ids, text)

    async def handle_deal(job, evaluation, model_used, photo_bytes) -> None:
        await send_deal_alert(bot, settings.admin_ids, job, evaluation, model_used, photo_bytes)

    worker = EvaluationQueueWorker(
        settings=settings,
        db=db,
        kufar_client=kufar_client,
        evaluator=evaluator,
        on_deal=handle_deal,
        on_notify=notify_admins,
    )
    scheduler = MonitoringScheduler(
        settings=settings,
        db=db,
        kufar_client=kufar_client,
        worker=worker,
    )

    ctx = BotContext(settings=settings, db=db, kufar_client=kufar_client, worker=worker)
    dp = create_dispatcher(ctx)

    worker.start()
    scheduler.start()
    logger.info("Kufar Deal Radar started (admins=%s)", settings.admin_ids)

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        logger.info("Shutting down Kufar Deal Radar...")
        await scheduler.stop()
        await worker.stop()
        await evaluator.close()
        await kufar_client.close()
        await bot.session.close()
        await db.close()
        logger.info("Shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())
