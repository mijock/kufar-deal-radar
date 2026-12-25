from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.formatters import (
    esc,
    format_category_card,
    format_stats_text,
)
from app.bot.keyboards import (
    cancel_kb,
    categories_list_kb,
    category_detail_kb,
    main_menu_kb,
    stats_kb,
)
from app.bot.states import AddCategoryStates, EditCategoryStates
from app.config import Settings
from app.db.repository import Database
from app.kufar.client import KufarClient
from app.kufar.url_parser import KufarUrlParseError, parse_kufar_url
from app.llm.queue_worker import EvaluationQueueWorker
from app.llm.schemas import EvaluationJob

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BotContext:
    settings: Settings
    db: Database
    kufar_client: KufarClient
    worker: EvaluationQueueWorker


def _parse_price_range(text: str) -> tuple[float | None, float | None]:
    cleaned = text.strip().lower()
    if cleaned in ("-", "нет", "none", "skip", "пропустить"):
        return None, None
    parts = [p.strip().replace(",", ".") for p in re.split(r"[\s\-–]+", cleaned) if p.strip()]
    if len(parts) != 2:
        raise ValueError("Введите два числа через пробел или дефис, например: 500 2500 (или - чтобы пропустить).")
    min_p = float(parts[0]) if parts[0] != "-" else None
    max_p = float(parts[1]) if parts[1] != "-" else None
    if min_p is not None and max_p is not None and min_p > max_p:
        min_p, max_p = max_p, min_p
    return min_p, max_p


def _parse_stop_words(text: str) -> list[str]:
    cleaned = text.strip()
    if cleaned.lower() in ("-", "нет", "none", "skip", "пропустить"):
        return []
    return [w.strip() for w in re.split(r"[,;\n]+", cleaned) if w.strip()]


def build_router(ctx: BotContext) -> Router:
    router = Router()

    async def _send_home(target: Message | CallbackQuery, *, edit: bool = False) -> None:
        paused = await ctx.db.is_paused()
        text = (
            "<b>Kufar Deal Radar</b>\n\n"
            f"Статус мониторинга: <b>{'На паузе' if paused else 'Активен'}</b>\n"
            f"Очередь оценки: <b>{ctx.worker.queue_size}</b>\n\n"
            "Выберите раздел:"
        )
        kb = main_menu_kb(paused)
        if isinstance(target, CallbackQuery) and target.message:
            if edit:
                await target.message.edit_text(text, reply_markup=kb)
            else:
                await target.message.answer(text, reply_markup=kb)
        elif isinstance(target, Message):
            await target.answer(text, reply_markup=kb)

    async def _send_categories(cb: CallbackQuery) -> None:
        cats = await ctx.db.list_categories()
        stats = await ctx.db.get_category_daily_stats()
        text = (
            "<b>Категории мониторинга</b>\n\n"
            + ("Выберите категорию для настройки или добавьте новую:" if cats else "Категорий пока нет.")
        )
        if cb.message:
            await cb.message.edit_text(text, reply_markup=categories_list_kb(cats, stats))

    async def _send_category_detail(cb: CallbackQuery, cat_id: int) -> None:
        cat = await ctx.db.get_category(cat_id)
        if not cat:
            await cb.answer("Категория не найдена.", show_alert=True)
            await _send_categories(cb)
            return
        stats = await ctx.db.get_category_daily_stats()
        text = format_category_card(cat, stats.get(cat.id))
        if cb.message:
            await cb.message.edit_text(text, reply_markup=category_detail_kb(cat), disable_web_page_preview=True)

    # ------------------------------------------------------------------
    # /start & Main Menu
    # ------------------------------------------------------------------
    @router.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext) -> None:
        await state.clear()
        await _send_home(message, edit=False)

    @router.callback_query(F.data == "menu:home")
    async def cb_home(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await cb.answer()
        await _send_home(cb, edit=True)

    @router.callback_query(F.data == "menu:categories")
    async def cb_categories(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await cb.answer()
        await _send_categories(cb)

    @router.callback_query(F.data == "menu:stats")
    async def cb_stats(cb: CallbackQuery) -> None:
        await cb.answer()
        stat = await ctx.db.get_daily_stat()
        paused = await ctx.db.is_paused()
        text = format_stats_text(
            stat=stat,
            active_model=ctx.worker.active_model,
            primary_model=ctx.settings.llm_primary_model,
            queue_size=ctx.worker.queue_size,
            max_daily_calls=ctx.settings.llm_max_daily_calls,
            paused=paused,
        )
        if cb.message:
            await cb.message.edit_text(text, reply_markup=stats_kb())

    @router.callback_query(F.data == "menu:toggle_pause")
    async def cb_toggle_pause(cb: CallbackQuery) -> None:
        currently_paused = await ctx.db.is_paused()
        new_paused = not currently_paused
        await ctx.db.set_paused(new_paused)
        await cb.answer("Мониторинг поставлен на паузу." if new_paused else "Мониторинг запущен.")
        await _send_home(cb, edit=True)

    # ------------------------------------------------------------------
    # Category actions
    # ------------------------------------------------------------------
    @router.callback_query(F.data.startswith("cat:view:"))
    async def cb_cat_view(cb: CallbackQuery) -> None:
        cat_id = int(cb.data.split(":")[2])
        await cb.answer()
        await _send_category_detail(cb, cat_id)

    @router.callback_query(F.data.startswith("cat:toggle:"))
    async def cb_cat_toggle(cb: CallbackQuery) -> None:
        cat_id = int(cb.data.split(":")[2])
        cat = await ctx.db.get_category(cat_id)
        if not cat:
            await cb.answer("Категория не найдена.", show_alert=True)
            return
        await ctx.db.update_category(cat_id, is_active=not cat.is_active)
        await cb.answer("Выключено" if cat.is_active else "Включено")
        await _send_category_detail(cb, cat_id)

    @router.callback_query(F.data.startswith("cat:delete:"))
    async def cb_cat_delete(cb: CallbackQuery) -> None:
        cat_id = int(cb.data.split(":")[2])
        await ctx.db.delete_category(cat_id)
        await cb.answer("Категория удалена.")
        await _send_categories(cb)

    @router.callback_query(F.data.startswith("cat:test:"))
    async def cb_cat_test(cb: CallbackQuery) -> None:
        cat_id = int(cb.data.split(":")[2])
        cat = await ctx.db.get_category(cat_id)
        if not cat:
            await cb.answer("Категория не найдена.", show_alert=True)
            return
        await cb.answer("Проверяю категорию, загружаю свежее объявление...")
        chat_id = cb.message.chat.id if cb.message else cb.from_user.id

        try:
            ads = await ctx.kufar_client.fetch_listings(cat.query_params, max_items=5)
        except Exception as exc:
            logger.exception("Test fetch failed for category %s: %s", cat_id, exc)
            if cb.message:
                await cb.message.answer(
                    f"Не удалось получить объявления для <b>{esc(cat.name)}</b>: {esc(str(exc))}"
                )
            return

        if not ads:
            if cb.message:
                await cb.message.answer(
                    f"По категории <b>{esc(cat.name)}</b> объявлений не найдено. Проверьте URL."
                )
            return

        sample_ad = ads[0]
        await ctx.worker.enqueue(
            EvaluationJob(
                ad=sample_ad,
                category=cat,
                is_test=True,
                chat_id=chat_id,
            )
        )
        if cb.message:
            await cb.message.answer(
                f"Найдено {len(ads)} свежих объявлений. "
                f"Отправляю <b>{esc(sample_ad.title)}</b> ({sample_ad.price_byn:.0f} BYN) "
                f"на тестовую оценку (очередь: {ctx.worker.queue_size})."
            )

    # ------------------------------------------------------------------
    # Add category FSM wizard
    # ------------------------------------------------------------------
    @router.callback_query(F.data == "cat:add")
    async def cb_cat_add(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await state.set_state(AddCategoryStates.waiting_url)
        await cb.answer()
        if cb.message:
            await cb.message.edit_text(
                "<b>Добавление категории (шаг 1/6)</b>\n\n"
                "Отправьте обычную ссылку поиска с <code>kufar.by</code> с нужными фильтрами "
                "или готовую API-ссылку из DevTools (<code>api.kufar.by/search-api/v2/search/rendered-paginated?...</code>).",
                reply_markup=cancel_kb(),
            )

    @router.message(AddCategoryStates.waiting_url)
    async def fsm_add_url(message: Message, state: FSMContext) -> None:
        raw_url = (message.text or "").strip()
        try:
            parsed = parse_kufar_url(raw_url, default_size=ctx.settings.kufar_max_ads_per_poll)
        except KufarUrlParseError as exc:
            await message.answer(
                f"Ошибка разбора ссылки:\n{esc(str(exc))}\n\nПопробуйте ещё раз:",
                reply_markup=cancel_kb(),
            )
            return

        await state.update_data(
            source_url=parsed.source_url,
            api_url=parsed.api_url,
            query_params=parsed.query_params,
        )
        await state.set_state(AddCategoryStates.waiting_name)
        await message.answer(
            "Ссылка распознана (сортировка: сначала новые).\n\n"
            "<b>Шаг 2/6:</b> Введите короткое название категории (например: <code>iPhone 14 Pro</code> или <code>ThinkPad T14</code>):",
            reply_markup=cancel_kb(),
        )

    @router.message(AddCategoryStates.waiting_name)
    async def fsm_add_name(message: Message, state: FSMContext) -> None:
        name = (message.text or "").strip()
        if not name:
            await message.answer("Название не может быть пустым.", reply_markup=cancel_kb())
            return
        await state.update_data(name=name[:80])
        await state.set_state(AddCategoryStates.waiting_price_range)
        await message.answer(
            "<b>Шаг 3/6:</b> Введите диапазон цены в BYN через пробел (например: <code>700 2500</code>).\n"
            "Или отправьте <code>-</code> чтобы пропустить.",
            reply_markup=cancel_kb(),
        )

    @router.message(AddCategoryStates.waiting_price_range)
    async def fsm_add_price(message: Message, state: FSMContext) -> None:
        try:
            min_p, max_p = _parse_price_range(message.text or "")
        except ValueError as exc:
            await message.answer(esc(str(exc)), reply_markup=cancel_kb())
            return
        await state.update_data(min_price_byn=min_p, max_price_byn=max_p)
        await state.set_state(AddCategoryStates.waiting_stop_words)
        await message.answer(
            "<b>Шаг 4/6:</b> Введите стоп-слова через запятую "
            "(например: <code>скупка, выкуп, рассрочка, лизинг, ломбард</code>).\n"
            "Или отправьте <code>-</code> чтобы пропустить.",
            reply_markup=cancel_kb(),
        )

    @router.message(AddCategoryStates.waiting_stop_words)
    async def fsm_add_stopwords(message: Message, state: FSMContext) -> None:
        stop_words = _parse_stop_words(message.text or "")
        await state.update_data(stop_words=stop_words)
        await state.set_state(AddCategoryStates.waiting_reference_config)
        await message.answer(
            "<b>Шаг 5/6:</b> Опишите эталонный конфиг и его рыночную цену в BYN.\n"
            "Пример:\n<code>iPhone 14 Pro 128 GB, АКБ 88%+, без ремонтов, оригинал – 2100 BYN</code>\n"
            "Или отправьте <code>-</code> чтобы задать позже.",
            reply_markup=cancel_kb(),
        )

    @router.message(AddCategoryStates.waiting_reference_config)
    async def fsm_add_ref(message: Message, state: FSMContext) -> None:
        text = (message.text or "").strip()
        ref = "" if text in ("-", "нет", "skip") else text
        await state.update_data(reference_config=ref)
        await state.set_state(AddCategoryStates.waiting_adjustments)
        await message.answer(
            "<b>Шаг 6/6:</b> Задайте таблицу поправок (BYN).\n"
            "Пример:\n"
            "<code>256 GB: +250 BYN\nАКБ ниже 83%: -200 BYN\nНет коробки: -50 BYN\nТрещина/скол: -400 BYN</code>\n"
            "Или отправьте <code>-</code> чтобы задать позже.",
            reply_markup=cancel_kb(),
        )

    @router.message(AddCategoryStates.waiting_adjustments)
    async def fsm_add_adjustments(message: Message, state: FSMContext) -> None:
        text = (message.text or "").strip()
        adj = "" if text in ("-", "нет", "skip") else text
        data = await state.get_data()
        await state.clear()

        default_interval = (ctx.settings.kufar_poll_min_sec + ctx.settings.kufar_poll_max_sec) // 2
        cat = await ctx.db.create_category(
            name=data["name"],
            source_url=data["source_url"],
            api_url=data["api_url"],
            query_params=data["query_params"],
            poll_interval_sec=default_interval,
            min_price_byn=data.get("min_price_byn"),
            max_price_byn=data.get("max_price_byn"),
            stop_words=data.get("stop_words", []),
            reference_config=data.get("reference_config", ""),
            adjustments_table=adj,
            min_discount_percent=ctx.settings.default_min_discount_percent,
            min_deal_score=ctx.settings.default_min_deal_score,
        )
        await message.answer(
            f"Категория <b>{esc(cat.name)}</b> успешно добавлена и включена.\n"
            "Нажмите «Проверить категорию», чтобы получить тестовую оценку свежего объявления.",
            reply_markup=category_detail_kb(cat),
        )

    # ------------------------------------------------------------------
    # Edit category fields FSM
    # ------------------------------------------------------------------
    EDIT_PROMPTS = {
        "name": "Введите новое название категории:",
        "price": "Введите диапазон цены min max в BYN (например: <code>500 2000</code>, или <code>-</code> чтобы сбросить):",
        "stop_words": "Введите стоп-слова через запятую (или <code>-</code> чтобы очистить):",
        "reference_config": "Введите новый эталонный конфиг и базовую цену в BYN:",
        "adjustments_table": "Введите новую таблицу поправок (BYN):",
        "poll_interval_sec": "Введите интервал опроса в секундах (минимум 30):",
        "thresholds": "Введите минимальную скидку (%) и минимальную оценку (1-10) через пробел, например: <code>12 7</code>:",
        "url": "Отправьте новую ссылку kufar.by или api.kufar.by:",
    }

    @router.callback_query(F.data.startswith("cat:edit:"))
    async def cb_cat_edit(cb: CallbackQuery, state: FSMContext) -> None:
        _, _, cat_id_str, field = cb.data.split(":", 3)
        cat_id = int(cat_id_str)
        if field not in EDIT_PROMPTS:
            await cb.answer("Неизвестное поле.", show_alert=True)
            return
        await state.set_state(EditCategoryStates.waiting_value)
        await state.update_data(edit_cat_id=cat_id, edit_field=field)
        await cb.answer()
        if cb.message:
            await cb.message.edit_text(
                f"<b>Редактирование</b>\n\n{EDIT_PROMPTS[field]}",
                reply_markup=cancel_kb(f"cat:view:{cat_id}"),
            )

    @router.message(EditCategoryStates.waiting_value)
    async def fsm_edit_value(message: Message, state: FSMContext) -> None:
        data = await state.get_data()
        cat_id = int(data["edit_cat_id"])
        field = str(data["edit_field"])
        raw = (message.text or "").strip()

        try:
            if field == "name":
                if not raw:
                    raise ValueError("Название не может быть пустым.")
                await ctx.db.update_category(cat_id, name=raw[:80])
            elif field == "price":
                min_p, max_p = _parse_price_range(raw)
                await ctx.db.update_category(cat_id, min_price_byn=min_p, max_price_byn=max_p)
            elif field == "stop_words":
                await ctx.db.update_category(cat_id, stop_words=_parse_stop_words(raw))
            elif field == "reference_config":
                await ctx.db.update_category(cat_id, reference_config="" if raw == "-" else raw)
            elif field == "adjustments_table":
                await ctx.db.update_category(cat_id, adjustments_table="" if raw == "-" else raw)
            elif field == "poll_interval_sec":
                val = int(raw)
                if val < 30:
                    raise ValueError("Интервал должен быть не менее 30 секунд.")
                await ctx.db.update_category(cat_id, poll_interval_sec=val)
            elif field == "thresholds":
                parts = raw.replace(",", ".").split()
                if len(parts) != 2:
                    raise ValueError("Введите два числа через пробел, например: 10 6")
                disc = float(parts[0])
                score = int(parts[1])
                if not (0 <= disc <= 95 and 1 <= score <= 10):
                    raise ValueError("Скидка: 0-95, оценка: 1-10.")
                await ctx.db.update_category(
                    cat_id, min_discount_percent=disc, min_deal_score=score
                )
            elif field == "url":
                parsed = parse_kufar_url(raw, default_size=ctx.settings.kufar_max_ads_per_poll)
                await ctx.db.update_category(
                    cat_id,
                    source_url=parsed.source_url,
                    api_url=parsed.api_url,
                    query_params=parsed.query_params,
                )
        except (ValueError, KufarUrlParseError) as exc:
            await message.answer(
                f"Ошибка: {esc(str(exc))}\nПопробуйте ещё раз:",
                reply_markup=cancel_kb(f"cat:view:{cat_id}"),
            )
            return

        await state.clear()
        cat = await ctx.db.get_category(cat_id)
        if not cat:
            await message.answer("Категория не найдена.")
            return
        stats = await ctx.db.get_category_daily_stats()
        await message.answer(
            "Изменения сохранены.\n\n" + format_category_card(cat, stats.get(cat.id)),
            reply_markup=category_detail_kb(cat),
            disable_web_page_preview=True,
        )

    # ------------------------------------------------------------------
    # Deal alert inline button actions
    # ------------------------------------------------------------------
    @router.callback_query(F.data.startswith("seller:block:"))
    async def cb_block_seller(cb: CallbackQuery) -> None:
        parts = cb.data.split(":")
        seller_id = parts[2]
        ad_id = parts[3] if len(parts) > 3 else ""
        await ctx.db.block_seller(seller_id, reason=f"Заблокирован из алерта {ad_id}")
        await cb.answer(f"Продавец {seller_id} добавлен в ЧС.", show_alert=True)

    @router.callback_query(F.data.startswith("fb:"))
    async def cb_feedback(cb: CallbackQuery) -> None:
        _, vote, ad_id, cat_id_str = cb.data.split(":", 3)
        cat_id = int(cat_id_str) if cat_id_str.isdigit() else None
        await ctx.db.save_feedback(
            ad_id=ad_id,
            user_id=cb.from_user.id,
            vote=vote,
            category_id=cat_id,
        )
        label = "Положительный" if vote == "up" else "Отрицательный"
        await cb.answer(f"{label} отзыв сохранён.")

    return router
