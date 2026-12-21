import pytest

from app.domain.product import classify_barcode, clean_barcode
from app.domain.speech import format_cny
from app.infrastructure.cache.file_audio_cache import cache_key


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        (0, "零元"),
        (5, "五分"),
        (50, "五角"),
        (300, "三元"),
        (350, "三元五角"),
        (305, "三元零五分"),
        (315, "三元一角五分"),
        (1234, "十二元三角四分"),
        (10100101, "十万一千零一元零一分"),
        (10000000100, "一亿零一元"),
    ],
)
def test_price(price, expected):
    assert format_cny(price) == expected


def test_barcode():
    assert clean_barcode(" 01234567\r\n") == "01234567"
    assert classify_barcode("6901234567892") == "ean13"
    assert classify_barcode("6901234567893") == "custom"
    for value in ("", "x" * 65, "x\ny", "商品"):
        with pytest.raises(ValueError):
            clean_barcode(value)


def test_cache_key():
    parameters = ["可口可乐，三元五角", "voice", 0, "fake", "v1"]
    key = cache_key(*parameters)
    assert key == cache_key(*parameters)
    for index, change in enumerate(
        ["可口可乐，四元", "other", 20, "sherpa-onnx", "v2"]
    ):
        updated = parameters.copy()
        updated[index] = change
        assert key != cache_key(*updated)
