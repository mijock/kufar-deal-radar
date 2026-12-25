from __future__ import annotations

from app.db.models import Category
from app.kufar.schemas import KufarAd, PrefilterResult


def prefilter_ad(
    ad: KufarAd,
    category: Category,
    blocked_sellers: set[str],
) -> PrefilterResult:
    """Stage 1 free prefilter executed before any LLM call.

    Filters out:
    - blocked sellers (by seller_id)
    - zero / negotiable price
    - price outside [min_price_byn, max_price_byn]
    - stop-words configured for the category
    """
    if ad.seller_id and ad.seller_id in blocked_sellers:
        return PrefilterResult(passed=False, reason=f"продавец в ЧС ({ad.seller_id})")

    if ad.is_negotiable or ad.price_byn <= 0:
        return PrefilterResult(passed=False, reason="цена 0 или договорная")

    if category.min_price_byn is not None and ad.price_byn < category.min_price_byn:
        return PrefilterResult(
            passed=False,
            reason=f"цена {ad.price_byn:.0f} ниже мин. {category.min_price_byn:.0f} BYN",
        )

    if category.max_price_byn is not None and ad.price_byn > category.max_price_byn:
        return PrefilterResult(
            passed=False,
            reason=f"цена {ad.price_byn:.0f} выше макс. {category.max_price_byn:.0f} BYN",
        )

    if category.stop_words:
        haystack = ad.combined_text.lower()
        for word in category.stop_words:
            normalized = word.strip().lower()
            if normalized and normalized in haystack:
                return PrefilterResult(passed=False, reason=f"стоп-слово: «{word.strip()}»")

    return PrefilterResult(passed=True, reason=None)
