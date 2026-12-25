from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile

from app.bot.filters import AdminOnlyMiddleware
from app.bot.formatters import format_deal_alert
from app.bot.handlers import BotContext, build_router
from app.bot.keyboards import deal_alert_kb
from app.config import Settings
from app.llm.schemas import DealEvaluation, EvaluationJob

logger = logging.getLogger(__name__)


def create_bot(settings: Settings) -> Bot:
    return Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher(ctx: BotContext) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    admin_mw = AdminOnlyMiddleware(ctx.settings.admin_ids)
    dp.message.middleware(admin_mw)
    dp.callback_query.middleware(admin_mw)
    dp.include_router(build_router(ctx))
    return dp


async def send_admin_notification(bot: Bot, admin_ids: list[int], text: str) -> None:
    for admin_id in admin_ids:
        try:
            await bot.send_message(chat_id=admin_id, text=text, disable_web_page_preview=True)
        except Exception as exc:
            logger.warning("Failed to notify admin %s: %s", admin_id, exc)


async def send_deal_alert(
    bot: Bot,
    admin_ids: list[int],
    job: EvaluationJob,
    evaluation: DealEvaluation,
    model_used: str,
    photo_bytes: bytes | None,
) -> None:
    caption = format_deal_alert(
        category=job.category,
        ad=job.ad,
        evaluation=evaluation,
        model_used=model_used,
        old_price_byn=job.old_price_byn,
        is_test=job.is_test,
    )
    kb = deal_alert_kb(
        ad_id=job.ad.ad_id,
        ad_url=job.ad.ad_url,
        seller_id=job.ad.seller_id,
        category_id=job.category.id,
    )
    recipients = [job.chat_id] if job.chat_id else admin_ids

    for chat_id in recipients:
        try:
            if photo_bytes:
                photo = BufferedInputFile(photo_bytes, filename=f"{job.ad.ad_id}.jpg")
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=photo,
                    caption=caption,
                    reply_markup=kb,
                )
            else:
                await bot.send_message(
                    chat_id=chat_id,
                    text=caption,
                    reply_markup=kb,
                    disable_web_page_preview=False,
                )
        except Exception as exc:
            logger.warning("Failed to send deal alert for ad %s to %s: %s", job.ad.ad_id, chat_id, exc)
            # Fallback to text-only if photo failed
            if photo_bytes:
                try:
                    await bot.send_message(
                        chat_id=chat_id,
                        text=caption,
                        reply_markup=kb,
                    )
                except Exception as exc2:
                    logger.error("Fallback text alert also failed for %s: %s", job.ad.ad_id, exc2)
