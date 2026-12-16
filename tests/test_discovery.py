from io import BytesIO
import json
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from workbench import discovery


def _png(image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def _form(ruled=True):
    image = Image.new("RGB", (1200, 600), "white")
    pen = ImageDraw.Draw(image)
    xs = [70, 340, 600, 710, 1100]
    ys = [50, 120, 185, 252, 300, 370, 430, 500]
    if ruled in (True, "vertical"):
        for x in xs:
            pen.line((x, ys[0], x, ys[-1]), fill="black", width=3)
    if ruled in (True, "horizontal"):
        for y in ys:
            pen.line((xs[0], y, xs[-1], y), fill="black", width=3)
    for i, y in enumerate(ys[:-1]):
        texts = ("Last Name", "First Name", "Age", "Trade or Calling") if not i else (
            "Smith", "Joe", str(i), "Carpenter")
        for x, label in zip(xs, texts):
            pen.text((x+15, y+12), label, fill="black", font_size=26)
    return _png(image)


@pytest.mark.parametrize("year", [None, 1850, 1910, 1950])
def test_unseen_table_preserves_uneven_boundaries_and_unmapped_headers(monkeypatch, year):
    def read_header(strip, bounds):
        assert strip.height < 70  # Only the header strip enters local OCR.
        assert bounds == pytest.approx([70, 340, 600, 710, 1100], abs=1)
        return ["Last Name", "First Name", "Local Code", "Trade or Calling"]
    monkeypatch.setattr(discovery, "read_headers", read_header)
    data = discovery.discover(_form(), year)
    assert data["method"] == "ruled"
    assert [r["label"] for r in data["rows"]] == list("123456")
    assert [r["top"] * 600 for r in data["rows"]] == pytest.approx(
        [120, 185, 252, 300, 370, 430], abs=1)
    assert [c["field"] for c in data["columns"]] == ["Surname", "Given Name", "", "Occupation"]
    assert data["columns"][2]["label"] == "Local Code"
    assert "Smith" not in json.dumps(data)


def test_unknown_header_keeps_first_band_without_ocr(monkeypatch):
    monkeypatch.setattr(discovery, "read_headers", lambda *_: None)
    data = discovery.discover(_form())
    assert len(data["rows"]) == 7
    assert len(data["columns"]) == 4
    assert all(c["label"] == c["field"] == "" for c in data["columns"])
    assert any("unavailable" in warning for warning in data["warnings"])


@pytest.mark.parametrize("ruling", [False, "vertical", "horizontal"])
def test_partly_ruled_table_uses_print_gaps(monkeypatch, ruling):
    monkeypatch.setattr(discovery, "read_headers", lambda *_: ["Last Name", "First Name", "Age", "Occupation"])
    data = discovery.discover(_form(ruled=ruling))
    assert data["method"] == ("ruled" if ruling == "horizontal" else "text")
    assert len(data["rows"]) == 6 and len(data["columns"]) == 4
    for key, left, right in [("rows", "top", "bottom"), ("columns", "left", "right")]:
        for a, b in zip(data[key], data[key][1:]):
            assert 0 <= a[left] < a[right] <= b[left] < b[right] <= 1


def test_blank_scan_requires_manual_layout():
    data = discovery.discover(_png(Image.new("RGBA", (800, 450))), 1950)
    assert data["method"] == "manual"
    assert data["warnings"]
    assert data["rows"] == [{"label": "1", "top": 0, "bottom": 1}]
    assert data["columns"] == [{"label": "", "field": "", "left": 0, "right": 1}]


def test_census_fit_separates_inferred_fields_from_unreadable_text(monkeypatch):
    monkeypatch.setattr(discovery, "read_headers", lambda *_: None)
    scan = Path(__file__).resolve().parents[1] / "data/raw_images/1950_11-2A/page-02.png"
    data = discovery.discover(scan.read_bytes(), 1950)
    assert data["method"] == "census" and len(data["rows"]) == 30
    age = next(c for c in data["columns"] if c["field"] == "Age")
    assert age["label"] == "" and age["left"] < .456 < age["right"]
