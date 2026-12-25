import io

import pytest
from PIL import Image

from app.config import Settings
from app.db.repository import Database
from app.kufar.schemas import KufarAd
from app.llm.base import BaseEvaluator, RateLimitError
from app.llm.queue_worker import EvaluationQueueWorker
from app.llm.schemas import Adjustment, DealEvaluation, EvaluationJob, LLMCallResult


class FakeKufarClient:
    def __init__(self, image_bytes: bytes) -> None:
        self._image_bytes = image_bytes

    async def fetch_ad_detail(self, ad: KufarAd) -> KufarAd:
        return ad

    async def download_image(self, url: str) -> bytes | None:
        return self._image_bytes

    async def close(self) -> None:
        pass


class FakeEvaluator(BaseEvaluator):
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail_primary_with_429 = True
        self.request_second_pass_once = False
        self._second_pass_triggered = False

    async def evaluate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        images: list[bytes],
        model: str,
    ) -> LLMCallResult:
        self.calls.append((model, len(images)))
        if model == "gemini-2.5-flash" and self.fail_primary_with_429:
            raise RateLimitError("429 RESOURCE_EXHAUSTED")

        needs_more = False
        if self.request_second_pass_once and not self._second_pass_triggered:
            self._second_pass_triggered = True
            needs_more = True

        evaluation = DealEvaluation(
            extracted_specs={"Память": "128 GB", "АКБ": "90%"},
            base_price_byn=2000.0,
            adjustments=[Adjustment(reason="Хорошее состояние", delta_byn=0.0)],
            estimated_market_price_byn=2000.0,
            discount_percent=20.0,
            red_flags=[],
            deal_score=8,
            is_below_market=True,
            needs_more_photos=needs_more,
            short_summary="Хороший вариант ниже рынка.",
        )
        return LLMCallResult(
            evaluation=evaluation,
            model_used=model,
            input_tokens=150,
            output_tokens=60,
        )

    async def close(self) -> None:
        pass


def _make_jpeg_bytes() -> bytes:
    img = Image.new("RGB", (100, 100), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_worker_switches_to_fallback_on_429_and_notifies_admin():
    settings = Settings(
        bot_token="test-token",
        gemini_api_key="test-key",
        admin_ids=[1],
        database_path=":memory:",
        llm_primary_model="gemini-2.5-flash",
        llm_fallback_model="gemini-2.5-flash-lite",
        llm_min_interval_sec=0.0,
        llm_max_daily_calls=50,
        llm_fallback_cooldown_sec=3600,
    )
    db = Database(":memory:")
    await db.connect()

    try:
        cat = await db.create_category(
            name="Test iPhones",
            source_url="https://www.kufar.by/l/mobilnye-telefony",
            api_url="https://api.kufar.by/search-api/v2/search/rendered-paginated?cat=17010",
            query_params={"cat": "17010"},
            min_discount_percent=10.0,
            min_deal_score=6,
        )
        ad = KufarAd(
            ad_id="555",
            title="iPhone 14 Pro 128 GB",
            description="Короткое описание",
            price_byn=1600.0,
            is_negotiable=False,
            ad_url="https://www.kufar.by/item/555",
            seller_id="s1",
            image_urls=["https://example.com/1.jpg", "https://example.com/2.jpg"],
        )
        await db.record_seen_ad(
            ad_id=ad.ad_id,
            category_id=cat.id,
            seller_id=ad.seller_id,
            title=ad.title,
            ad_url=ad.ad_url,
            price_byn=ad.price_byn,
        )

        evaluator = FakeEvaluator()
        notifications: list[str] = []
        deals: list[tuple[str, DealEvaluation]] = []

        async def on_notify(text: str) -> None:
            notifications.append(text)

        async def on_deal(job, evaluation, model_used, photo_bytes) -> None:
            deals.append((model_used, evaluation))

        worker = EvaluationQueueWorker(
            settings=settings,
            db=db,
            kufar_client=FakeKufarClient(_make_jpeg_bytes()),
            evaluator=evaluator,
            on_deal=on_deal,
            on_notify=on_notify,
        )

        result = await worker.process_job(EvaluationJob(ad=ad, category=cat))
        assert result is not None
        assert worker.active_model == "gemini-2.5-flash-lite"
        assert evaluator.calls[0][0] == "gemini-2.5-flash"
        assert evaluator.calls[1][0] == "gemini-2.5-flash-lite"
        assert len(notifications) == 1
        assert "429" in notifications[0]
        assert len(deals) == 1
        assert deals[0][0] == "gemini-2.5-flash-lite"

        stat = await db.get_daily_stat()
        assert stat.llm_calls == 1
        assert stat.alert_count == 1
        assert stat.input_tokens == 150
        assert stat.output_tokens == 60
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_worker_two_pass_vision_when_needs_more_photos():
    settings = Settings(
        bot_token="test-token",
        gemini_api_key="test-key",
        admin_ids=[1],
        database_path=":memory:",
        llm_primary_model="gemini-2.5-flash",
        llm_fallback_model="gemini-2.5-flash-lite",
        llm_min_interval_sec=0.0,
        llm_max_daily_calls=50,
    )
    db = Database(":memory:")
    await db.connect()

    try:
        cat = await db.create_category(
            name="Laptops",
            source_url="https://www.kufar.by/l/noutbuki",
            api_url="https://api.kufar.by/search-api/v2/search/rendered-paginated?cat=16010",
            query_params={"cat": "16010"},
        )
        # Detailed description (> 150 chars) -> Pass 1 sends only 1 photo; Pass 2 sends up to 3 extra
        long_desc = "Ноутбук в хорошем состоянии. " * 10
        ad = KufarAd(
            ad_id="777",
            title="ThinkPad T14",
            description=long_desc,
            price_byn=1400.0,
            is_negotiable=False,
            ad_url="https://www.kufar.by/item/777",
            seller_id="s2",
            image_urls=[
                "https://example.com/1.jpg",
                "https://example.com/2.jpg",
                "https://example.com/3.jpg",
                "https://example.com/4.jpg",
                "https://example.com/5.jpg",
            ],
        )
        await db.record_seen_ad(
            ad_id=ad.ad_id,
            category_id=cat.id,
            seller_id=ad.seller_id,
            title=ad.title,
            ad_url=ad.ad_url,
            price_byn=ad.price_byn,
        )

        evaluator = FakeEvaluator()
        evaluator.fail_primary_with_429 = False
        evaluator.request_second_pass_once = True

        worker = EvaluationQueueWorker(
            settings=settings,
            db=db,
            kufar_client=FakeKufarClient(_make_jpeg_bytes()),
            evaluator=evaluator,
            on_deal=lambda *args: _noop(),
            on_notify=lambda *args: _noop(),
        )

        res = await worker.process_job(EvaluationJob(ad=ad, category=cat))
        assert res is not None
        evaluation, _, _ = res
        assert evaluation.needs_more_photos is False
        assert evaluator.calls == [("gemini-2.5-flash", 1), ("gemini-2.5-flash", 3)]

        rag = await db.get_recent_rag_examples(cat.id)
        assert len(rag) == 1
        assert rag[0].extracted_specs == {"Память": "128 GB", "АКБ": "90%"}
    finally:
        await db.close()


async def _noop() -> None:
    pass
