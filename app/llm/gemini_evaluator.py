from __future__ import annotations

import logging
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.llm.base import BaseEvaluator, RateLimitError
from app.llm.schemas import DealEvaluation, LLMCallResult

logger = logging.getLogger(__name__)


def _is_rate_limit_error(exc: Exception) -> bool:
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 429 or "RESOURCE_EXHAUSTED" in status:
            return True
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "QUOTA" in msg


class GeminiEvaluator(BaseEvaluator):
    """Gemini Vision evaluator backed by the official google-genai SDK."""

    def __init__(
        self,
        *,
        api_key: str,
        proxy_url: str | None = None,
        timeout_sec: float = 60.0,
    ) -> None:
        self._httpx_client: httpx.AsyncClient | None = None
        http_options_kwargs: dict[str, Any] = {"timeout": int(timeout_sec * 1000)}

        if proxy_url:
            logger.info("Initializing Gemini HTTP client with proxy %s", proxy_url)
            self._httpx_client = httpx.AsyncClient(
                proxy=proxy_url,
                timeout=httpx.Timeout(timeout_sec),
            )
            try:
                http_options_kwargs["httpx_async_client"] = self._httpx_client
            except Exception:
                logger.warning("google-genai HttpOptions does not accept httpx_async_client")

        try:
            http_options = types.HttpOptions(**http_options_kwargs)
        except Exception as exc:
            logger.warning(
                "Falling back to default HttpOptions (reason: %s)", exc
            )
            http_options = types.HttpOptions(timeout=int(timeout_sec * 1000))

        self._client = genai.Client(api_key=api_key, http_options=http_options)

    async def evaluate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        images: list[bytes],
        model: str,
    ) -> LLMCallResult:
        contents: list[Any] = [user_prompt]
        for img_bytes in images:
            contents.append(
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg")
            )

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=DealEvaluation,
        )

        try:
            response = await self._client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            if _is_rate_limit_error(exc):
                raise RateLimitError(str(exc)) from exc
            raise

        usage = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, DealEvaluation):
            evaluation = parsed
        else:
            raw_text = getattr(response, "text", None) or ""
            if not raw_text.strip():
                raise ValueError("Gemini returned empty response text")
            evaluation = DealEvaluation.model_validate_json(raw_text)

        return LLMCallResult(
            evaluation=evaluation,
            model_used=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def close(self) -> None:
        if self._httpx_client is not None:
            await self._httpx_client.aclose()
            self._httpx_client = None
