import base64
from io import BytesIO
from random import Random

import pytest
from PIL import Image

import vision_image as vi


def noise():
    return Image.frombytes("L", (384, 256), Random(42).randbytes(384 * 256))


def test_astra_rounded_patches_and_model_scope(monkeypatch):
    w, h = vi.astra_size((5300, 6716))
    assert ((w+31)//32) * ((h+31)//32) <= 30000
    assert ((w+31)//32) * ((h+32)//32) > 30000 or ((w+32)//32) * ((h+31)//32) > 30000
    monkeypatch.setattr(vi, "ASTRA_PATCH_LIMIT", 70)
    original = BytesIO()
    noise().save(original, "PNG")
    data = original.getvalue()
    assert vi.prepare_scan(data, "@a/claude-opus-5-6").data == data
    assert vi.prepare_scan(data, "@a/gpt-6.3-astra").size == vi.astra_size((384, 256))


@pytest.mark.parametrize("format", ["JPEG", "PNG"])
def test_native_scan_is_unchanged_at_exact_limit(monkeypatch, format):
    original = BytesIO()
    noise().save(original, format)
    data = original.getvalue()
    encoded = base64.b64encode(data)
    monkeypatch.setattr(vi, "MAX_BASE64_BYTES", len(encoded))
    result = vi.prepare_scan(data)
    assert result.quality is None and result.data == data
    assert result.picture()["image_url"]["url"] == f"data:image/{format.lower()};base64," + encoded.decode()


def test_real_rejection_and_base64_padding():
    assert vi.encoded_size(bytes(7_866_374)) == 10_488_500 > vi.MAX_BASE64_BYTES
    assert vi.encoded_size(bytes(7_864_320)) == vi.MAX_BASE64_BYTES
    assert vi.encoded_size(bytes(7_864_321)) == vi.MAX_BASE64_BYTES + 4


def test_highest_fitting_quality_without_resizing(monkeypatch):
    source = noise()
    limit = vi.encoded_size(vi._jpeg(source, 92))
    monkeypatch.setattr(vi, "MAX_BASE64_BYTES", limit)
    result = vi.adaptive_jpeg(source)
    assert result.quality == 92 and result.size == source.size
    assert vi.encoded_size(result.data) <= limit < vi.encoded_size(vi._jpeg(source, 93))


def test_resize_after_quality_floor_and_preserve_shape(monkeypatch):
    original = BytesIO()
    noise().save(original, "PNG")
    monkeypatch.setattr(vi, "MAX_BASE64_BYTES", 24000)
    result = vi.prepare_scan(original.getvalue())
    assert result.size[0] < 384 and abs(result.size[0] / result.size[1] - 1.5) < 0.02
    assert result.quality >= vi.MIN_QUALITY
    assert len(base64.b64encode(result.data)) <= 24000
    assert Image.open(BytesIO(result.data)).size == result.size


def test_large_edge_and_lossless_tiff(monkeypatch):
    buf = BytesIO()
    Image.new("L", (400, 200), "white").save(buf, "TIFF")
    assert vi.prepare_scan(buf.getvalue()).mime == "image/png"
    monkeypatch.setattr(vi, "MAX_EDGE", 300)
    assert vi.prepare_scan(buf.getvalue()).size == (300, 150)


def test_gemini_full_and_retry_inputs_obey_same_limit(tmp_path, monkeypatch):
    import preprocess
    path = tmp_path / "scan.png"
    noise().save(path)
    monkeypatch.setattr(vi, "MAX_BASE64_BYTES", 8000)
    full, _ = preprocess.prepare_full_page(str(path))
    crops = preprocess.make_row_block_crops(str(path))
    retry = preprocess.make_targeted_crop(str(path), 0.2, 0.6)
    for data in [full, retry.image_bytes, *(crop.image_bytes for crop in crops)]:
        assert len(base64.b64encode(data)) <= 8000
        Image.open(BytesIO(data)).verify()
