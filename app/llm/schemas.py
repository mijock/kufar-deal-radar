from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.db.models import Category
from app.kufar.schemas import KufarAd


class Adjustment(BaseModel):
    reason: str = Field(..., description="Краткая причина поправки к базовой цене")
    delta_byn: float = Field(..., description="Величина поправки в BYN (отрицательная для минуса)")


class DealEvaluation(BaseModel):
    extracted_specs: dict[str, str] = Field(
        default_factory=dict,
        description="Ключевые характеристики, извлечённые из текста и фото",
    )
    base_price_byn: float = Field(..., description="Базовая цена эталонной конфигурации в BYN")
    adjustments: list[Adjustment] = Field(
        default_factory=list,
        description="Пошаговые поправки за отличия конфига, комплект или дефекты",
    )
    estimated_market_price_byn: float = Field(
        ..., description="Итоговая расчётная рыночная цена в BYN"
    )
    discount_percent: float = Field(
        ..., description="Процент ниже рынка (положительный, если цена ниже рыночной)"
    )
    red_flags: list[str] = Field(
        default_factory=list,
        description="Дефекты, 'на запчасти', цена за 1 шт., признаки перекупа/подвоха",
    )
    deal_score: int = Field(..., ge=1, le=10, description="Оценка выгодности от 1 до 10")
    is_below_market: bool = Field(..., description="True, если вариант реально ниже рынка")
    needs_more_photos: bool = Field(
        default=False,
        description="True, если не хватает данных и нужны дополнительные фото (скриншоты/наклейки)",
    )
    short_summary: str = Field(..., description="Краткий вердикт в 1-2 предложения")


@dataclass(slots=True)
class LLMCallResult:
    evaluation: DealEvaluation
    model_used: str
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class EvaluationJob:
    ad: KufarAd
    category: Category
    old_price_byn: float | None = None
    is_test: bool = False
    chat_id: int | None = None
    extra: dict = field(default_factory=dict)
