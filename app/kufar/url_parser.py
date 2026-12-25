from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlencode, urlparse

from app.kufar.schemas import ParsedKufarUrl

KUFAR_SEARCH_API_BASE = "https://api.kufar.by/search-api/v2/search/rendered-paginated"

# Common Kufar web URL category slugs mapped to API cat codes
KNOWN_CATEGORY_SLUGS: dict[str, str] = {
    "avto": "2010",
    "legkovye-avtomobili": "2010",
    "telefony": "17010",
    "mobilnye-telefony": "17010",
    "smartfony": "17010",
    "kompyuternaya-tehnika": "16000",
    "noutbuki": "16010",
    "kompyutery": "16020",
    "komplektuyushchie": "16040",
    "videokarty": "16040",
    "monitory": "16050",
    "planshety": "17020",
    "tv-audio-video": "15000",
    "televizory": "15010",
    "foto-i-videotehnika": "15020",
    "igrovye-pristavki": "15050",
    "bytovaya-tehnika": "18000",
    "kvartiry": "1010",
    "komnaty": "1020",
    "doma-dachi-kottedzhi": "1030",
    "garazhi-i-stoyanki": "1040",
    "uchastki": "1050",
    "kommercheskaya-nedvizhimost": "1060",
    "velosipedy": "13030",
    "mebel": "12000",
    "strojmaterialy-i-instrumenty": "11000",
    "elektroinstrument": "11030",
}

# Common Kufar region prefixes in URL paths
KNOWN_REGION_SLUGS: dict[str, str] = {
    "minsk": "7",
    "minskaya-oblast": "5",
    "brest": "1",
    "brestskaya-oblast": "1",
    "vitebsk": "2",
    "vitebskaya-oblast": "2",
    "gomel": "3",
    "gomelskaya-oblast": "3",
    "grodno": "4",
    "grodnenskaya-oblast": "4",
    "mogilev": "6",
    "mogilevskaya-oblast": "6",
}

# Query params allowed to pass directly from web URL to search-api
PASSTHROUGH_WEB_PARAMS = {
    "cat",
    "rgn",
    "ar",
    "query",
    "prc",
    "cur",
    "cnd",
    "ot",
    "typ",
    "cmp",
    "dle",
    "hlv",
    "gtsy",
    "prn",
    "size",
    "lang",
    "reg",
    "cb",
    "cm",
    "gb",
    "gt",
    "rms",
    "s",
}


class KufarUrlParseError(ValueError):
    """Raised when a user-provided Kufar URL cannot be converted into API params."""


def _flatten_qs(raw_qs: dict[str, list[str]]) -> dict[str, str | list[str]]:
    result: dict[str, str | list[str]] = {}
    for key, values in raw_qs.items():
        if not values:
            continue
        result[key] = values[0] if len(values) == 1 else values
    return result


def parse_kufar_url(raw_url: str, default_size: int = 30) -> ParsedKufarUrl:
    """Parse either an api.kufar.by URL or a regular kufar.by search URL.

    Always sets `sort=lst.d` (newest first) so polling catches fresh listings.
    Raises KufarUrlParseError with user-friendly advice when parsing fails.
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise KufarUrlParseError(
            "Пустая ссылка. Отправьте ссылку поиска с kufar.by или API URL из DevTools "
            "(api.kufar.by/search-api/v2/search/rendered-paginated?...)."
        )

    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    host = (parsed.netloc or "").lower().split(":")[0]

    if not host or "kufar.by" not in host:
        raise KufarUrlParseError(
            "Это не ссылка на kufar.by. Вставьте обычную ссылку поиска с фильтром "
            "или готовую API-ссылку из DevTools (api.kufar.by/search-api/v2/search/rendered-paginated?...)."
        )

    # Case 1: Ready API URL from DevTools
    if host == "api.kufar.by":
        if "search-api" not in parsed.path or "rendered-paginated" not in parsed.path:
            raise KufarUrlParseError(
                "Неподдерживаемый endpoint api.kufar.by. Нужна ссылка вида "
                "https://api.kufar.by/search-api/v2/search/rendered-paginated?..."
            )
        raw_qs = parse_qs(parsed.query, keep_blank_values=False)
        params = _flatten_qs(raw_qs)
        if not params:
            raise KufarUrlParseError(
                "В API-ссылке отсутствуют параметры поиска. Скопируйте полный Request URL "
                "из вкладки Network (DevTools)."
            )
        # Always force newest first and reasonable page size
        params["sort"] = "lst.d"
        params.setdefault("lang", "ru")
        params.setdefault("size", str(default_size))
        params.pop("cursor", None)
        api_url = f"{KUFAR_SEARCH_API_BASE}?{urlencode(params, doseq=True)}"
        return ParsedKufarUrl(source_url=cleaned, api_url=api_url, query_params=params)

    # Case 2: Regular kufar.by web search URL
    raw_qs = parse_qs(parsed.query, keep_blank_values=False)
    params: dict[str, str | list[str]] = {}

    # Extract query / keyword
    for key, values in raw_qs.items():
        if not values:
            continue
        k_lower = key.lower()
        if k_lower == "q":
            params["query"] = values[0]
        elif k_lower in PASSTHROUGH_WEB_PARAMS or re.match(r"^[a-z]{2,6}$", k_lower):
            if k_lower == "sort":
                continue
            params[key] = values[0] if len(values) == 1 else values
        elif k_lower == "cursor":
            continue

    # Parse path segments: e.g. /l/minsk/mobilnye-telefony/bez-posrednikov
    path_parts = [unquote(p).strip().lower() for p in parsed.path.split("/") if p.strip()]
    if "l" in path_parts:
        l_idx = path_parts.index("l")
        segments = path_parts[l_idx + 1 :]
    else:
        segments = path_parts

    # Subdomain hints (auto.kufar.by / re.kufar.by)
    if host.startswith("auto.") and "cat" not in params:
        params["cat"] = "2010"
    if host.startswith("re.") and "cat" not in params:
        # Real estate root fallback
        if any("kvartir" in s for s in segments):
            params["cat"] = "1010"
        elif any("dom" in s for s in segments):
            params["cat"] = "1030"
        elif any("komnat" in s for s in segments):
            params["cat"] = "1020"

    for seg in segments:
        if seg.startswith("r~"):
            # region slug like r~minsk
            slug = seg[2:]
            if slug in KNOWN_REGION_SLUGS and "rgn" not in params:
                params["rgn"] = KNOWN_REGION_SLUGS[slug]
            continue
        if seg == "bez-posrednikov":
            params["cmp"] = "0"
            continue
        if seg == "s-photo" or seg == "s-foto":
            params["ph"] = "1"
            continue
        if seg.startswith("kupit-"):
            params["typ"] = "sell"
            slug = seg[len("kupit-") :]
            if slug in KNOWN_CATEGORY_SLUGS and "cat" not in params:
                params["cat"] = KNOWN_CATEGORY_SLUGS[slug]
            continue
        if seg.startswith("snyat-"):
            params["typ"] = "let"
            slug = seg[len("snyat-") :]
            if slug in KNOWN_CATEGORY_SLUGS and "cat" not in params:
                params["cat"] = KNOWN_CATEGORY_SLUGS[slug]
            continue
        if seg in KNOWN_REGION_SLUGS and "rgn" not in params:
            params["rgn"] = KNOWN_REGION_SLUGS[seg]
            continue
        if seg in KNOWN_CATEGORY_SLUGS and "cat" not in params:
            params["cat"] = KNOWN_CATEGORY_SLUGS[seg]
            continue
        if seg.isdigit() and "cat" not in params:
            params["cat"] = seg
            continue

    # Check if we extracted any meaningful filter
    meaningful_keys = {k for k in params if k not in {"lang", "size", "sort"}}
    if not meaningful_keys:
        raise KufarUrlParseError(
            "Не удалось извлечь фильтры из этой ссылки kufar.by.\n"
            "Откройте страницу поиска в браузере -> DevTools (F12) -> вкладка Network -> "
            "найдите запрос rendered-paginated и вставьте его Request URL "
            "(https://api.kufar.by/search-api/v2/search/rendered-paginated?...)."
        )

    params["sort"] = "lst.d"
    params.setdefault("lang", "ru")
    params.setdefault("size", str(default_size))
    params.pop("cursor", None)

    api_url = f"{KUFAR_SEARCH_API_BASE}?{urlencode(params, doseq=True)}"
    return ParsedKufarUrl(source_url=cleaned, api_url=api_url, query_params=params)
