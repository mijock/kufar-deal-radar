import io

from PIL import Image

from app.kufar.images import compress_image_bytes


def _make_png(width: int, height: int, mode: str = "RGB") -> bytes:
    color = (120, 180, 220, 255) if mode == "RGBA" else (120, 180, 220)
    img = Image.new(mode, (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_compress_resizes_large_image_to_768():
    raw = _make_png(2000, 1000)
    out = compress_image_bytes(raw, max_side=768, quality=75)
    assert out is not None
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "JPEG"
        assert max(img.size) == 768
        assert img.size == (768, 384)


def test_compress_handles_rgba_image():
    raw = _make_png(1200, 1600, mode="RGBA")
    out = compress_image_bytes(raw, max_side=1024, quality=80)
    assert out is not None
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "JPEG"
        assert img.mode == "RGB"
        assert max(img.size) == 1024


def test_compress_keeps_small_image_dimensions():
    raw = _make_png(400, 300)
    out = compress_image_bytes(raw, max_side=768, quality=75)
    assert out is not None
    with Image.open(io.BytesIO(out)) as img:
        assert img.size == (400, 300)


def test_compress_returns_none_for_corrupted_bytes():
    assert compress_image_bytes(b"not-an-image") is None
    assert compress_image_bytes(b"") is None
