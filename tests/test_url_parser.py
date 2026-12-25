import pytest

from app.kufar.url_parser import KufarUrlParseError, parse_kufar_url


def test_parse_api_url_forces_sort_newest():
    url = (
        "https://api.kufar.by/search-api/v2/search/rendered-paginated"
        "?cat=17010&rgn=7&sort=prc.a&cursor=abc&query=iphone+14"
    )
    parsed = parse_kufar_url(url, default_size=25)
    assert parsed.query_params["cat"] == "17010"
    assert parsed.query_params["rgn"] == "7"
    assert parsed.query_params["query"] == "iphone 14"
    assert parsed.query_params["sort"] == "lst.d"
    assert "cursor" not in parsed.query_params
    assert parsed.query_params["size"] == "25"
    assert "sort=lst.d" in parsed.api_url


def test_parse_regular_kufar_web_url():
    url = "https://www.kufar.by/l/minsk/mobilnye-telefony/bez-posrednikov?query=iphone+14+pro&prc=r%3A100000%2C300000"
    parsed = parse_kufar_url(url)
    assert parsed.query_params["rgn"] == "7"
    assert parsed.query_params["cat"] == "17010"
    assert parsed.query_params["cmp"] == "0"
    assert parsed.query_params["query"] == "iphone 14 pro"
    assert parsed.query_params["prc"] == "r:100000,300000"
    assert parsed.query_params["sort"] == "lst.d"


def test_parse_invalid_domain_raises():
    with pytest.raises(KufarUrlParseError):
        parse_kufar_url("https://example.com/search?q=phone")


def test_parse_unrecognized_kufar_url_prompts_devtools():
    with pytest.raises(KufarUrlParseError) as exc_info:
        parse_kufar_url("https://www.kufar.by/l")
    assert "DevTools" in str(exc_info.value) or "rendered-paginated" in str(exc_info.value)


def test_parse_api_url_without_params_raises():
    with pytest.raises(KufarUrlParseError):
        parse_kufar_url("https://api.kufar.by/search-api/v2/search/rendered-paginated")
