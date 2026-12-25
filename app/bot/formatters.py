from __future__ import annotations

import html

from app.db.models import Category, CategoryDailyStat, DailyStat
from app.kufar.schemas import KufarAd
from app.llm.schemas import DealEvaluation


def esc(text: str | None) -> str:
    return html.escape(str(text or ""))


def format_deal_alert(
    *,
    category: Category,
    ad: KufarAd,
    evaluation: DealEvaluation,
    model_used: str,
    old_price_byn: float | None = None,
    is_test: bool = False,
) -> str:
    lines: list[str] = []
    header_prefix = "[ТЕСТ] " if is_test else ""
    lines.append(f"{header_prefix}<b>{esc(category.name)}</b> – {esc(ad.title)}")

    if old_price_byn is not None and old_price_byn > ad.price_byn:
        lines.append(f"Цена снижена: <s>{old_price_byn:.0f}</s> → <b>{ad.price_byn:.0f} BYN</b>")

    disc = evaluation.discount_percent
    disc_str = f"-{disc:.0f}%" if disc >= 0 else f"+{abs(disc):.0f}%"
    lines.append(
        f"Цена: <b>{ad.price_byn:.0f} BYN</b> | "
        f"Рынок: ~{evaluation.estimated_market_price_byn:.0f} BYN ({disc_str}) | "
        f"Оценка: <b>{evaluation.deal_score}/10</b>"
    )

    if evaluation.extracted_specs:
        specs = " | ".join(
            f"{esc(k)}: {esc(v)}" for k, v in list(evaluation.extracted_specs.items())[:8]
        )
        lines.append(f"\n<b>Характеристики:</b> {specs}")

    if evaluation.adjustments:
        lines.append(f"\n<b>Поправки</b> (база {evaluation.base_price_byn:.0f} BYN):")
        for adj in evaluation.adjustments[:6]:
            sign = "+" if adj.delta_byn >= 0 else ""
            lines.append(f"  {sign}{adj.delta_byn:.0f} BYN – {esc(adj.reason)}")

    if evaluation.red_flags:
        flags = "; ".join(esc(f) for f in evaluation.red_flags[:5])
        lines.append(f"\n<b>Риски:</b> {flags}")

    if evaluation.short_summary:
        lines.append(f"\n<b>Вердикт:</b> {esc(evaluation.short_summary)}")

    lines.append(f"\n<i>Модель: {esc(model_used)}</i>")

    text = "\n".join(lines)
    # Telegram photo caption limit is 1024 characters
    if len(text) > 1000:
        text = text[:990].rstrip() + "..."
    return text


def format_category_card(cat: Category, stat: CategoryDailyStat | None) -> str:
    status = "Вкл" if cat.is_active else "Выкл"
    price_min = f"{cat.min_price_byn:.0f}" if cat.min_price_byn is not None else "нет"
    price_max = f"{cat.max_price_byn:.0f}" if cat.max_price_byn is not None else "нет"
    stop_words = ", ".join(cat.stop_words) if cat.stop_words else "не заданы"
    ref_cfg = cat.reference_config.strip() or "не задан"
    adj_tbl = cat.adjustments_table.strip() or "не задана"

    f_cnt = stat.filtered_count if stat else 0
    l_cnt = stat.llm_calls if stat else 0
    a_cnt = stat.alert_count if stat else 0

    return (
        f"<b>{esc(cat.name)}</b> [{status}]\n\n"
        f"Сегодня: фильтр {f_cnt} | LLM {l_cnt} | алерты {a_cnt}\n"
        f"Интервал опроса: {cat.poll_interval_sec} сек\n"
        f"Диапазон цены: {price_min} – {price_max} BYN\n"
        f"Порог алерта: скидка >= {cat.min_discount_percent:.0f}%, оценка >= {cat.min_deal_score}/10\n"
        f"Стоп-слова: {esc(stop_words)}\n\n"
        f"<b>Эталонный конфиг:</b>\n{esc(ref_cfg[:300])}\n\n"
        f"<b>Таблица поправок:</b>\n{esc(adj_tbl[:300])}\n\n"
        f"<b>URL:</b> {esc(cat.source_url[:180])}"
    )


def format_stats_text(
    *,
    stat: DailyStat,
    active_model: str,
    primary_model: str,
    queue_size: int,
    max_daily_calls: int,
    paused: bool,
) -> str:
    state_label = "На паузе" if paused else "Работает"
    model_note = active_model
    if active_model != primary_model:
        model_note += f" (резерв, основная: {primary_model})"
    pct = (stat.llm_calls * 100 // max_daily_calls) if max_daily_calls > 0 else 0
    return (
        f"<b>Статистика и расход API ({stat.stat_date})</b>\n\n"
        f"Мониторинг: <b>{state_label}</b>\n"
        f"Активная модель: <code>{esc(model_note)}</code>\n"
        f"Длина очереди LLM: <b>{queue_size}</b>\n\n"
        f"Отфильтровано бесплатно: <b>{stat.filtered_count}</b>\n"
        f"Отправлено в LLM: <b>{stat.llm_calls}/{max_daily_calls}</b> ({pct}%)\n"
        f"Отправлено алертов: <b>{stat.alert_count}</b>\n"
        f"Ошибки LLM: <b>{stat.error_count}</b>\n\n"
        f"Токены сегодня:\n"
        f"  Вход (prompt): <b>{stat.input_tokens}</b>\n"
        f"  Выход (output): <b>{stat.output_tokens}</b>\n"
        f"  Всего: <b>{stat.input_tokens + stat.output_tokens}</b>"
    )
