from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class KufarAd:
    ad_id: str
    title: str
    description: str
    price_byn: float
    is_negotiable: bool
    ad_url: str
    seller_id: str | None
    seller_name: str = ""
    region: str = ""
    published_at: str = ""
    params: dict[str, str] = field(default_factory=dict)
    image_urls: list[str] = field(default_factory=list)
    description_truncated: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def combined_text(self) -> str:
        return f"{self.title}\n{self.description}".strip()


@dataclass(slots=True)
class ParsedKufarUrl:
    source_url: str
    api_url: str
    query_params: dict[str, Any]


@dataclass(slots=True)
class PrefilterResult:
    passed: bool
    reason: str | None = None
