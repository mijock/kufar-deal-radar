from app.db.models import Category
from app.kufar.prefilter import prefilter_ad
from app.kufar.schemas import KufarAd


def _make_category(**overrides) -> Category:
    defaults = dict(
        id=1,
        name="iPhone 14",
        source_url="https://www.kufar.by/l/mobilnye-telefony",
        api_url="https://api.kufar.by/search-api/v2/search/rendered-paginated?cat=17010",
        min_price_byn=500.0,
        max_price_byn=2500.0,
        stop_words=["скупка", "рассрочка", "ломбард"],
    )
    defaults.update(overrides)
    return Category(**defaults)


def _make_ad(**overrides) -> KufarAd:
    defaults = dict(
        ad_id="1001",
        title="iPhone 14 128 GB",
        description="Отличное состояние, АКБ 91%, полный комплект.",
        price_byn=1600.0,
        is_negotiable=False,
        ad_url="https://www.kufar.by/item/1001",
        seller_id="seller-1",
    )
    defaults.update(overrides)
    return KufarAd(**defaults)


def test_prefilter_passes_valid_ad():
    result = prefilter_ad(_make_ad(), _make_category(), blocked_sellers=set())
    assert result.passed is True
    assert result.reason is None


def test_prefilter_blocks_blacklisted_seller():
    result = prefilter_ad(_make_ad(seller_id="bad-42"), _make_category(), blocked_sellers={"bad-42"})
    assert result.passed is False
    assert "ЧС" in (result.reason or "")


def test_prefilter_blocks_zero_and_negotiable_price():
    r_zero = prefilter_ad(_make_ad(price_byn=0.0), _make_category(), set())
    assert r_zero.passed is False

    r_neg = prefilter_ad(_make_ad(price_byn=1200.0, is_negotiable=True), _make_category(), set())
    assert r_neg.passed is False


def test_prefilter_blocks_out_of_range_price():
    r_low = prefilter_ad(_make_ad(price_byn=300.0), _make_category(), set())
    assert r_low.passed is False

    r_high = prefilter_ad(_make_ad(price_byn=3200.0), _make_category(), set())
    assert r_high.passed is False


def test_prefilter_blocks_stop_words_case_insensitive():
    ad = _make_ad(description="Возможна РАССРОЧКА без переплат!")
    result = prefilter_ad(ad, _make_category(), set())
    assert result.passed is False
    assert "стоп-слово" in (result.reason or "")
