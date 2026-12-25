from __future__ import annotations

from app.db.models import Category, RagExample
from app.kufar.schemas import KufarAd

SYSTEM_PROMPT = """Ты – опытный аналитик вторичного рынка Беларуси (Kufar.by).
Твоя задача – объективно оценить рыночную стоимость объявления в BYN по тексту, параметрам и фото.

Правила расчёта:
1. Не придумывай цены «из головы»: опирайся на эталонную конфигурацию, таблицу поправок пользователя и свежие примеры с Куфара (RAG-контекст), если они переданы.
2. Пошагово укажи base_price_byn и список adjustments (delta_byn может быть положительным или отрицательным).
3. estimated_market_price_byn должна соответствовать base_price_byn + сумма delta_byn (с разумным округлением).
4. discount_percent = ((estimated_market_price_byn - price_byn) / estimated_market_price_byn) * 100. Положительное значение означает выгоду (цена ниже рынка).
5. Обязательно ищи подвохи для red_flags: «на запчасти», «под восстановление», трещины, цена за 1 шт., отсутствие комплекта, признаки перекупа, рассрочка/кредит вместо полной цены, несоответствие фото и текста.
6. Если ключевые характеристики не указаны в тексте, но могут быть на остальных фото (наклейки, скрины настроек, тесты), установи needs_more_photos = true. На уточняющем проходе (Pass 2) всегда ставь needs_more_photos = false.
7. В extracted_specs укажи компактно распознанные характеристики (например: CPU, RAM, SSD, GPU, Память, АКБ, Состояние).
8. Ответ должен строго соответствовать заданной JSON-схеме. Язык текстовых полей – русский."""


def _format_rag_examples(examples: list[RagExample]) -> str:
    if not examples:
        return "Пока нет свежих разобранных объявлений в локальной базе для этой категории."
    lines: list[str] = []
    for idx, ex in enumerate(examples, start=1):
        specs_str = ", ".join(f"{k}: {v}" for k, v in ex.extracted_specs.items())
        title = ex.title[:60] if ex.title else "Без заголовка"
        lines.append(f"{idx}. {ex.price_byn:.0f} BYN | {title} | [{specs_str}]")
    return "\n".join(lines)


def _format_kufar_params(ad: KufarAd) -> str:
    if not ad.params:
        return "Параметры Куфара не указаны."
    return "; ".join(f"{k}: {v}" for k, v in ad.params.items())


def build_evaluation_prompt(
    *,
    ad: KufarAd,
    category: Category,
    rag_examples: list[RagExample],
    old_price_byn: float | None = None,
    is_second_pass: bool = False,
) -> str:
    ref_config = (
        category.reference_config.strip()
        if category.reference_config and category.reference_config.strip()
        else "Не задан. Оценивай по параметрам объявления и локальному рынку."
    )
    adj_table = (
        category.adjustments_table.strip()
        if category.adjustments_table and category.adjustments_table.strip()
        else "Не задана. Применяй логичные рыночные поправки в BYN за отличия и дефекты."
    )

    price_line = f"{ad.price_byn:.2f} BYN"
    if old_price_byn is not None and old_price_byn > ad.price_byn:
        drop_pct = ((old_price_byn - ad.price_byn) / old_price_byn) * 100.0
        price_line += f" (цена снижена с {old_price_byn:.2f} BYN, -{drop_pct:.1f}%)"

    pass_note = ""
    if is_second_pass:
        pass_note = (
            "\n\n[УТОЧНЯЮЩИЙ ПРОХОД / PASS 2]\n"
            "Догружены дополнительные фото в более высоком разрешении (наклейки, скриншоты, дефекты). "
            "Уточни характеристики и итоговую оценку. Обязательно верни needs_more_photos = false."
        )

    return (
        f"Категория мониторинга: {category.name}\n\n"
        f"--- ЭТАЛОННЫЙ КОНФИГ ---\n{ref_config}\n\n"
        f"--- ТАБЛИЦА ПОПРАВОК (BYN) ---\n{adj_table}\n\n"
        f"--- СВЕЖИЕ ОБЪЯВЛЕНИЯ ИЗ ЛОКАЛЬНОЙ БАЗЫ (RAG-lite, до 14 дней) ---\n"
        f"{_format_rag_examples(rag_examples)}\n\n"
        f"--- ОЦЕНИВАЕМОЕ ОБЪЯВЛЕНИЕ ---\n"
        f"Заголовок: {ad.title}\n"
        f"Цена: {price_line}\n"
        f"Регион: {ad.region or 'не указан'}\n"
        f"Продавец: {ad.seller_name or ad.seller_id or 'не указан'}\n"
        f"Параметры Куфара: {_format_kufar_params(ad)}\n"
        f"Описание:\n{ad.description or '(пустое описание)'}"
        f"{pass_note}"
    )
