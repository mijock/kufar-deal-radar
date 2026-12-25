from __future__ import annotations

import asyncio
import logging
import random
import time

from app.config import Settings
from app.db.models import Category
from app.db.repository import Database, utc_now_iso
from app.kufar.client import KufarClient
from app.kufar.prefilter import prefilter_ad
from app.llm.queue_worker import EvaluationQueueWorker
from app.llm.schemas import EvaluationJob

logger = logging.getLogger(__name__)


class MonitoringScheduler:
    """Polls active Kufar categories with jitter, deduplication, price-drop tracking,
    free prefiltering, and enqueues candidates into the single LLM worker queue.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        kufar_client: KufarClient,
        worker: EvaluationQueueWorker,
    ) -> None:
        self.settings = settings
        self.db = db
        self.kufar_client = kufar_client
        self.worker = worker

        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._next_poll_at: dict[int, float] = {}

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="kufar-scheduler")
            logger.info("Monitoring scheduler started")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Monitoring scheduler stopped")

    def _schedule_next(self, cat: Category) -> None:
        jitter = random.randint(-self.settings.kufar_jitter_sec, self.settings.kufar_jitter_sec)
        delay = max(20, cat.poll_interval_sec + jitter)
        self._next_poll_at[cat.id] = time.monotonic() + delay

    async def poll_category_once(self, cat: Category) -> int:
        """Fetch latest ads for one category and enqueue those passing Stage 1 prefilter.

        Returns number of ads enqueued.
        """
        ads = await self.kufar_client.fetch_listings(
            cat.query_params, max_items=self.settings.kufar_max_ads_per_poll
        )
        blocked_sellers = await self.db.get_blocked_sellers()
        enqueued = 0
        filtered = 0

        for ad in ads:
            should_process, old_price = await self.db.record_seen_ad(
                ad_id=ad.ad_id,
                category_id=cat.id,
                seller_id=ad.seller_id,
                title=ad.title,
                ad_url=ad.ad_url,
                price_byn=ad.price_byn,
            )
            if not should_process:
                continue

            pf = prefilter_ad(ad, cat, blocked_sellers)
            if not pf.passed:
                filtered += 1
                await self.db.update_seen_ad_status(ad.ad_id, "filtered", pf.reason)
                logger.debug("Filtered ad %s (%s): %s", ad.ad_id, cat.name, pf.reason)
                continue

            await self.db.update_seen_ad_status(ad.ad_id, "queued")
            await self.worker.enqueue(
                EvaluationJob(ad=ad, category=cat, old_price_byn=old_price)
            )
            enqueued += 1

        if filtered > 0:
            await self.db.increment_stats(category_id=cat.id, filtered=filtered)

        await self.db.update_category(cat.id, last_polled_at=utc_now_iso())
        if enqueued or filtered:
            logger.info(
                "Polled category '%s': total=%d queued=%d filtered=%d",
                cat.name,
                len(ads),
                enqueued,
                filtered,
            )
        return enqueued

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if await self.db.is_paused():
                    await asyncio.sleep(5)
                    continue

                categories = await self.db.list_categories(active_only=True)
                now = time.monotonic()

                for cat in categories:
                    if self._stop_event.is_set():
                        break
                    due_at = self._next_poll_at.get(cat.id, 0.0)
                    if now < due_at:
                        continue
                    try:
                        await self.poll_category_once(cat)
                    except Exception as exc:
                        logger.warning("Failed polling category '%s': %s", cat.name, exc)
                    finally:
                        self._schedule_next(cat)

                await asyncio.sleep(5)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Unexpected error in scheduler loop: %s", exc)
                await asyncio.sleep(10)
