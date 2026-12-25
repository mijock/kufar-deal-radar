from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Category:
    id: int
    name: str
    source_url: str
    api_url: str
    query_params: dict[str, Any] = field(default_factory=dict)
    is_active: bool = True
    poll_interval_sec: int = 75
    min_price_byn: float | None = None
    max_price_byn: float | None = None
    stop_words: list[str] = field(default_factory=list)
    reference_config: str = ""
    adjustments_table: str = ""
    min_discount_percent: float = 10.0
    min_deal_score: int = 6
    created_at: str = ""
    updated_at: str = ""
    last_polled_at: str | None = None


@dataclass(slots=True)
class SeenAd:
    ad_id: str
    category_id: int
    seller_id: str | None
    title: str
    ad_url: str
    price_byn: float
    last_price_byn: float
    first_seen_at: str
    last_seen_at: str
    status: str = "seen"
    filter_reason: str | None = None


@dataclass(slots=True)
class EvaluationRecord:
    id: int
    ad_id: str
    category_id: int
    price_byn: float
    old_price_byn: float | None
    extracted_specs: dict[str, str]
    base_price_byn: float
    adjustments: list[dict[str, Any]]
    estimated_market_price_byn: float
    discount_percent: float
    red_flags: list[str]
    deal_score: int
    is_below_market: bool
    needs_more_photos: bool
    short_summary: str
    model_used: str
    passes_count: int
    input_tokens: int
    output_tokens: int
    alerted: bool
    created_at: str


@dataclass(slots=True)
class RagExample:
    ad_id: str
    title: str
    price_byn: float
    extracted_specs: dict[str, str]
    created_at: str


@dataclass(slots=True)
class DailyStat:
    stat_date: str
    filtered_count: int = 0
    llm_calls: int = 0
    alert_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error_count: int = 0


@dataclass(slots=True)
class CategoryDailyStat:
    category_id: int
    filtered_count: int = 0
    llm_calls: int = 0
    alert_count: int = 0
