from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.models import Category, CategoryDailyStat


def main_menu_kb(paused: bool) -> InlineKeyboardMarkup:
    toggle_text = "Запуск мониторинга" if paused else "Пауза мониторинга"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Категории", callback_data="menu:categories")],
            [InlineKeyboardButton(text="Статистика и расход API", callback_data="menu:stats")],
            [InlineKeyboardButton(text=toggle_text, callback_data="menu:toggle_pause")],
        ]
    )


def categories_list_kb(
    categories: list[Category],
    stats: dict[int, CategoryDailyStat],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for cat in categories:
        status = "ON" if cat.is_active else "OFF"
        st = stats.get(cat.id)
        cnt_text = f"LLM:{st.llm_calls} A:{st.alert_count}" if st else "LLM:0 A:0"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"[{status}] {cat.name} ({cnt_text})",
                    callback_data=f"cat:view:{cat.id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="+ Добавить категорию", callback_data="cat:add")])
    rows.append([InlineKeyboardButton(text="В главное меню", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def category_detail_kb(cat: Category) -> InlineKeyboardMarkup:
    toggle_label = "Выключить" if cat.is_active else "Включить"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Проверить категорию", callback_data=f"cat:test:{cat.id}"
                ),
                InlineKeyboardButton(text=toggle_label, callback_data=f"cat:toggle:{cat.id}"),
            ],
            [
                InlineKeyboardButton(
                    text="Цены (min-max)", callback_data=f"cat:edit:{cat.id}:price"
                ),
                InlineKeyboardButton(
                    text="Стоп-слова", callback_data=f"cat:edit:{cat.id}:stop_words"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Эталонный конфиг", callback_data=f"cat:edit:{cat.id}:reference_config"
                ),
                InlineKeyboardButton(
                    text="Поправки", callback_data=f"cat:edit:{cat.id}:adjustments_table"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Интервал (сек)", callback_data=f"cat:edit:{cat.id}:poll_interval_sec"
                ),
                InlineKeyboardButton(
                    text="Порог скидки/оценки", callback_data=f"cat:edit:{cat.id}:thresholds"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Название", callback_data=f"cat:edit:{cat.id}:name"
                ),
                InlineKeyboardButton(
                    text="Обновить URL", callback_data=f"cat:edit:{cat.id}:url"
                ),
            ],
            [
                InlineKeyboardButton(text="Удалить", callback_data=f"cat:delete:{cat.id}"),
                InlineKeyboardButton(text="К списку", callback_data="menu:categories"),
            ],
        ]
    )


def cancel_kb(back_callback: str = "menu:categories") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data=back_callback)]]
    )


def stats_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Обновить", callback_data="menu:stats")],
            [InlineKeyboardButton(text="В главное меню", callback_data="menu:home")],
        ]
    )


def deal_alert_kb(ad_id: str, ad_url: str, seller_id: str | None, category_id: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="Открыть на Куфаре", url=ad_url)]
    ]
    action_row: list[InlineKeyboardButton] = []
    if seller_id:
        action_row.append(
            InlineKeyboardButton(
                text="Продавца в ЧС", callback_data=f"seller:block:{seller_id}:{ad_id}"
            )
        )
    action_row.append(
        InlineKeyboardButton(text="Выгодно (+)", callback_data=f"fb:up:{ad_id}:{category_id}")
    )
    action_row.append(
        InlineKeyboardButton(text="Мимо (-)", callback_data=f"fb:down:{ad_id}:{category_id}")
    )
    rows.append(action_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)
