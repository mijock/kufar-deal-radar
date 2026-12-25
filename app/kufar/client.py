from __future__ import annotations

import logging
from typing import Any

import httpx

from app.kufar.schemas import KufarAd
from app.kufar.url_parser import KUFAR_SEARCH_API_BASE

logger = logging.getLogger(__name__)

KUFAR_AD_DETAIL_API = "https://api.kufar.by/search-api/v2/item/{ad_id}/rendered"
KUFAR_IMAGE_BASE = "https://rms.kufar.by/v1/gallery/"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Origin": "https://www.kufar.by",
    "Referer": "https://www.kufar.by/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}


def _extract_price_byn(raw_ad: dict[str, Any]) -> tuple[float, bool]:
    """Parse Kufar price_byn (stored in kopecks as string/int).

    Returns (price_byn, is_negotiable).
    """
    raw_price = raw_ad.get("price_byn")
    if raw_price is None or raw_price == "" or str(raw_price) == "0":
        return 0.0, True
    try:
        value = float(raw_price)
    except (ValueError, TypeError):
        return 0.0, True
    if value <= 0:
        return 0.0, True
    # Kufar search API returns price_byn in kopecks (e.g. "125000" == 1250.00 BYN)
    return round(value / 100.0, 2), False


def _extract_image_urls(raw_ad: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    images = raw_ad.get("images") or []
    for img in images:
        if isinstance(img, str):
            url = img if img.startswith("http") else f"{KUFAR_IMAGE_BASE}{img.lstrip('/')}"
            urls.append(url)
            continue
        if not isinstance(img, dict):
            continue
        path = img.get("path") or img.get("url") or img.get("id")
        if not path:
            continue
        path_str = str(path)
        if path_str.startswith("http"):
            urls.append(path_str)
        else:
            urls.append(f"{KUFAR_IMAGE_BASE}{path_str.lstrip('/')}")
    # Preserve order while deduplicating
    return list(dict.fromkeys(urls))


def _extract_params(raw_ad: dict[str, Any]) -> dict[str, str]:
    params: dict[str, str] = {}
    for item in raw_ad.get("ad_parameters") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("pl") or item.get("p") or "").strip()
        value = item.get("vl")
        if isinstance(value, list):
            value_str = ", ".join(str(v) for v in value if v is not None)
        elif value is not None:
            value_str = str(value).strip()
        else:
            raw_v = item.get("v")
            value_str = str(raw_v).strip() if raw_v is not None else ""
        if label and value_str:
            params[label] = value_str
    return params


def _extract_seller_info(raw_ad: dict[str, Any]) -> tuple[str | None, str]:
    seller_id: str | None = None
    seller_name = ""

    account_id = raw_ad.get("account_id")
    if account_id is not None and str(account_id).strip():
        seller_id = str(account_id).strip()

    for param in raw_ad.get("account_parameters") or []:
        if not isinstance(param, dict):
            continue
        key = str(param.get("p") or "").lower()
        val = param.get("v")
        if key == "name" and val:
            seller_name = str(val).strip()
        elif not seller_id and key in ("account_id", "user_id") and val:
            seller_id = str(val).strip()
    return seller_id, seller_name


def parse_ad_payload(raw_ad: dict[str, Any]) -> KufarAd:
    ad_id = str(raw_ad.get("ad_id") or "")
    title = str(raw_ad.get("subject") or "").strip()
    description = str(raw_ad.get("body") or raw_ad.get("body_short") or "").strip()
    ad_url = str(raw_ad.get("ad_link") or f"https://www.kufar.by/item/{ad_id}")
    price_byn, is_negotiable = _extract_price_byn(raw_ad)
    seller_id, seller_name = _extract_seller_info(raw_ad)
    params = _extract_params(raw_ad)
    region = params.get("Область", params.get("Регион", ""))
    image_urls = _extract_image_urls(raw_ad)
    published_at = str(raw_ad.get("list_time") or "")
    # Feed often omits full `body` or includes `body_short` only
    description_truncated = not raw_ad.get("body") and bool(raw_ad.get("body_short"))

    return KufarAd(
        ad_id=ad_id,
        title=title,
        description=description,
        price_byn=price_byn,
        is_negotiable=is_negotiable,
        ad_url=ad_url,
        seller_id=seller_id,
        seller_name=seller_name,
        region=region,
        published_at=published_at,
        params=params,
        image_urls=image_urls,
        description_truncated=description_truncated,
        raw=raw_ad,
    )


class KufarClient:
    """Direct HTTP client for Kufar.by (never uses LLM proxy)."""

    def __init__(self, timeout_sec: float = 20.0) -> None:
        self._client = httpx.AsyncClient(
            headers=BROWSER_HEADERS,
            timeout=httpx.Timeout(timeout_sec),
            follow_redirects=True,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def fetch_listings(
        self,
        query_params: dict[str, Any],
        *,
        max_items: int = 30,
    ) -> list[KufarAd]:
        params = dict(query_params)
        params["sort"] = "lst.d"
        params.setdefault("lang", "ru")
        params["size"] = str(max_items)
        params.pop("cursor", None)

        resp = await self._client.get(KUFAR_SEARCH_API_BASE, params=params)
        resp.raise_for_status()
        data = resp.json()
        raw_ads = data.get("ads") or []
        ads: list[KufarAd] = []
        for raw in raw_ads:
            if not isinstance(raw, dict):
                continue
            ad = parse_ad_payload(raw)
            if ad.ad_id:
                ads.append(ad)
        return ads

    async def fetch_ad_detail(self, ad: KufarAd) -> KufarAd:
        """Enrich an ad with full description, params, and all photos from detail endpoint."""
        url = KUFAR_AD_DETAIL_API.format(ad_id=ad.ad_id)
        try:
            resp = await self._client.get(url, params={"lang": "ru"})
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Failed to fetch detail for ad %s: %s", ad.ad_id, exc)
            return ad

        result = data.get("result") or data
        if not isinstance(result, dict):
            return ad

        body = str(result.get("body") or "").strip()
        if body and len(body) >= len(ad.description):
            ad.description = body
            ad.description_truncated = False

        detail_images = _extract_image_urls(result)
        if len(detail_images) > len(ad.image_urls):
            ad.image_urls = detail_images

        detail_params = _extract_params(result)
        if detail_params:
            merged = dict(ad.params)
            merged.update(detail_params)
            ad.params = merged

        if not ad.seller_id:
            seller_id, seller_name = _extract_seller_info(result)
            ad.seller_id = seller_id
            if seller_name:
                ad.seller_name = seller_name

        return ad

    async def download_image(self, url: str) -> bytes | None:
        try:
            resp = await self._client.get(url)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "")
            if content_type and not content_type.startswith("image/"):
                logger.warning("Unexpected content-type %s for image %s", content_type, url)
                return None
            return resp.content
        except httpx.HTTPError as exc:
            logger.warning("Failed to download image %s: %s", url, exc)
            return None
