from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from app.config import Settings
from app.db.repository import Database, today_str
from app.kufar.client import KufarClient
from app.kufar.images import compress_image_bytes
from app.llm.base import BaseEvaluator, RateLimitError
from app.llm.prompts import SYSTEM_PROMPT, build_evaluation_prompt
from app.llm.schemas import DealEvaluation, EvaluationJob, LLMCallResult

logger = logging.getLogger(__name__)

NotifyFn = Callable[[str], Awaitable[None]]
DealCallbackFn = Callable[
    [EvaluationJob, DealEvaluation, str, bytes | None], Awaitable[None]
]


class EvaluationQueueWorker:
    """Single-worker asyncio queue with RPM throttling, 2-pass Vision,
    daily quota guard, and automatic primary -> fallback model switching on 429.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        kufar_client: KufarClient,
        evaluator: BaseEvaluator,
        on_deal: DealCallbackFn,
        on_notify: NotifyFn,
    ) -> None:
        self.settings = settings
        self.db = db
        self.kufar_client = kufar_client
        self.evaluator = evaluator
        self.on_deal = on_deal
        self.on_notify = on_notify

        self._queue: asyncio.Queue[EvaluationJob] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._last_call_monotonic: float = 0.0

        # Active model state
        self._active_model: str = settings.llm_primary_model
        self._fallback_until_monotonic: float | None = None
        self._fallback_date: str | None = None
        self._quota_warned_date: str | None = None
        self._quota_paused_date: str | None = None

    @property
    def active_model(self) -> str:
        self._maybe_restore_primary()
        return self._active_model

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="llm-queue-worker")
            logger.info("LLM queue worker started (primary=%s, fallback=%s)",
                        self.settings.llm_primary_model, self.settings.llm_fallback_model)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("LLM queue worker stopped")

    async def enqueue(self, job: EvaluationJob) -> None:
        await self._queue.put(job)
        logger.debug("Enqueued ad %s (queue_size=%d)", job.ad.ad_id, self._queue.qsize())

    def _maybe_restore_primary(self) -> None:
        if self._active_model == self.settings.llm_primary_model:
            return
        today = today_str()
        day_changed = self._fallback_date is not None and self._fallback_date != today
        cooldown_expired = (
            self._fallback_until_monotonic is not None
            and time.monotonic() >= self._fallback_until_monotonic
        )
        if day_changed or cooldown_expired:
            logger.info("Restoring primary LLM model: %s", self.settings.llm_primary_model)
            self._active_model = self.settings.llm_primary_model
            self._fallback_until_monotonic = None
            self._fallback_date = None

    async def _switch_to_fallback(self, reason: str) -> bool:
        if self._active_model == self.settings.llm_fallback_model:
            return False
        if not self.settings.llm_fallback_model:
            return False
        self._active_model = self.settings.llm_fallback_model
        self._fallback_until_monotonic = time.monotonic() + self.settings.llm_fallback_cooldown_sec
        self._fallback_date = today_str()
        msg = (
            f"Достигнут лимит (429) на модели <b>{self.settings.llm_primary_model}</b>.\n"
            f"Переключение на резервную модель: <b>{self.settings.llm_fallback_model}</b> "
            f"(возврат через ~{self.settings.llm_fallback_cooldown_sec // 60} мин или при смене суток).\n"
            f"Причина: {reason[:200]}"
        )
        logger.warning("Switching to fallback model %s: %s", self.settings.llm_fallback_model, reason)
        await self._safe_notify(msg)
        return True

    async def _safe_notify(self, text: str) -> None:
        try:
            await self.on_notify(text)
        except Exception as exc:
            logger.warning("Failed to send admin notification: %s", exc)

    async def _check_daily_quota(self, *, is_test: bool) -> bool:
        """Return True if LLM calls are allowed, False if soft-paused at 100%."""
        if is_test:
            return True
        stat = await self.db.get_daily_stat()
        limit = self.settings.llm_max_daily_calls
        today = stat.stat_date

        if stat.llm_calls >= limit:
            if self._quota_paused_date != today:
                self._quota_paused_date = today
                await self._safe_notify(
                    f"Достигнут суточный лимит LLM ({stat.llm_calls}/{limit}). "
                    f"Новые объявления поставлены на мягкую паузу до сброса суток (UTC)."
                )
            return False

        warn_threshold = int(limit * 0.8)
        if stat.llm_calls >= warn_threshold and self._quota_warned_date != today:
            self._quota_warned_date = today
            await self._safe_notify(
                f"Израсходовано {stat.llm_calls}/{limit} суточных вызовов LLM "
                f"({stat.llm_calls * 100 // limit}%). Следите за очередью."
            )
        return True

    async def _respect_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_call_monotonic
        wait = self.settings.llm_min_interval_sec - elapsed
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_call_monotonic = time.monotonic()

    async def _download_and_compress(
        self, urls: list[str], *, max_side: int, quality: int
    ) -> list[bytes]:
        compressed: list[bytes] = []
        for url in urls:
            raw = await self.kufar_client.download_image(url)
            if not raw:
                continue
            data = compress_image_bytes(raw, max_side=max_side, quality=quality)
            if data:
                compressed.append(data)
        return compressed

    async def _call_with_fallback(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        images: list[bytes],
    ) -> LLMCallResult:
        self._maybe_restore_primary()
        await self._respect_rate_limit()
        model = self._active_model

        try:
            return await self.evaluator.evaluate(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                images=images,
                model=model,
            )
        except RateLimitError as exc:
            switched = await self._switch_to_fallback(str(exc))
            if not switched:
                raise
            await self._respect_rate_limit()
            return await self.evaluator.evaluate(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                images=images,
                model=self._active_model,
            )

    async def process_job(self, job: EvaluationJob) -> tuple[DealEvaluation, str, bytes | None] | None:
        if not await self._check_daily_quota(is_test=job.is_test):
            return None

        ad = job.ad
        cat = job.category

        # Enrich truncated ad or missing extra photos before Pass 1
        if ad.description_truncated or len(ad.image_urls) <= 1:
            ad = await self.kufar_client.fetch_ad_detail(ad)

        # Stage 3: RAG-lite context from SQLite
        rag_examples = await self.db.get_recent_rag_examples(
            cat.id,
            limit=self.settings.rag_max_items,
            max_age_days=self.settings.rag_max_age_days,
            exclude_ad_id=ad.ad_id,
        )

        # Stage 2, Pass 1: 1 photo if detailed description (> 150 chars), else up to 2 photos
        pass1_count = (
            1 if len(ad.description.strip()) > self.settings.kufar_min_description_for_single_photo else 2
        )
        pass1_urls = ad.image_urls[:pass1_count]
        pass1_images = await self._download_and_compress(pass1_urls, max_side=768, quality=75)
        preview_photo = pass1_images[0] if pass1_images else None

        user_prompt_1 = build_evaluation_prompt(
            ad=ad,
            category=cat,
            rag_examples=rag_examples,
            old_price_byn=job.old_price_byn,
            is_second_pass=False,
        )

        result = await self._call_with_fallback(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt_1,
            images=pass1_images,
        )
        total_in = result.input_tokens
        total_out = result.output_tokens
        passes_count = 1
        calls_count = 1
        evaluation = result.evaluation
        model_used = result.model_used

        # Stage 2, Pass 2: only if requested and additional photos exist
        extra_urls = ad.image_urls[pass1_count : pass1_count + 3]
        if (
            evaluation.needs_more_photos
            and extra_urls
            and await self._check_daily_quota(is_test=job.is_test)
        ):
            logger.info(
                "Pass 2 triggered for ad %s (%d extra photos)", ad.ad_id, len(extra_urls)
            )
            pass2_images = await self._download_and_compress(
                extra_urls, max_side=1024, quality=80
            )
            if pass2_images:
                user_prompt_2 = build_evaluation_prompt(
                    ad=ad,
                    category=cat,
                    rag_examples=rag_examples,
                    old_price_byn=job.old_price_byn,
                    is_second_pass=True,
                )
                try:
                    result_2 = await self._call_with_fallback(
                        system_prompt=SYSTEM_PROMPT,
                        user_prompt=user_prompt_2,
                        images=pass2_images,
                    )
                    evaluation = result_2.evaluation
                    evaluation.needs_more_photos = False
                    model_used = result_2.model_used
                    total_in += result_2.input_tokens
                    total_out += result_2.output_tokens
                    passes_count = 2
                    calls_count += 1
                except Exception as exc:
                    logger.warning("Pass 2 failed for ad %s, keeping Pass 1 result: %s", ad.ad_id, exc)

        # Determine if this merits an alert
        should_alert = job.is_test or (
            evaluation.is_below_market
            and evaluation.discount_percent >= cat.min_discount_percent
            and evaluation.deal_score >= cat.min_deal_score
        )

        # Persist evaluation (feeds RAG-lite automatically)
        await self.db.save_evaluation(
            ad_id=ad.ad_id,
            category_id=cat.id,
            price_byn=ad.price_byn,
            old_price_byn=job.old_price_byn,
            extracted_specs=evaluation.extracted_specs,
            base_price_byn=evaluation.base_price_byn,
            adjustments=[a.model_dump() for a in evaluation.adjustments],
            estimated_market_price_byn=evaluation.estimated_market_price_byn,
            discount_percent=evaluation.discount_percent,
            red_flags=evaluation.red_flags,
            deal_score=evaluation.deal_score,
            is_below_market=evaluation.is_below_market,
            needs_more_photos=evaluation.needs_more_photos,
            short_summary=evaluation.short_summary,
            model_used=model_used,
            passes_count=passes_count,
            input_tokens=total_in,
            output_tokens=total_out,
            alerted=should_alert and not job.is_test,
        )
        await self.db.update_seen_ad_status(ad.ad_id, "evaluated")
        await self.db.increment_stats(
            category_id=cat.id,
            llm_calls=calls_count,
            alerts=1 if (should_alert and not job.is_test) else 0,
            input_tokens=total_in,
            output_tokens=total_out,
        )

        logger.info(
            "Evaluated ad %s (%s): price=%.0f est=%.0f disc=%.1f%% score=%d passes=%d model=%s",
            ad.ad_id,
            cat.name,
            ad.price_byn,
            evaluation.estimated_market_price_byn,
            evaluation.discount_percent,
            evaluation.deal_score,
            passes_count,
            model_used,
        )

        if should_alert:
            await self.on_deal(job, evaluation, model_used, preview_photo)

        return evaluation, model_used, preview_photo

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            try:
                await self.process_job(job)
            except RateLimitError as exc:
                logger.warning("Both primary and fallback hit rate limit: %s", exc)
                await self.db.increment_stats(errors=1)
                await self._safe_notify(
                    f"Лимит API исчерпан и на резервной модели ({self._active_model}). "
                    f"Объявление {job.ad.ad_id} пропущено. Пауза 60 сек."
                )
                await asyncio.sleep(60)
            except Exception as exc:
                logger.exception("Error processing ad %s: %s", job.ad.ad_id, exc)
                await self.db.increment_stats(errors=1)
                await self.db.update_seen_ad_status(job.ad.ad_id, "error", str(exc)[:200])
            finally:
                self._queue.task_done()
