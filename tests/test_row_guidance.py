from io import BytesIO
import json

import numpy as np
from PIL import Image, ImageDraw
import pytest

from workbench.policy import policy_summary
from workbench.row_grid import detect, render_row_crop
from workbench.schema import get_schema


def _scan(image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf


def test_sloping_rules_and_b_side_numbers():
    image = Image.new("RGB", (900, 1250), "white")
    pen = ImageDraw.Draw(image)
    for i in range(51):
        y = 231 + 19.4 * i
        pen.line((0, y, 900, y + 10), "black", width=2)
    pen.line((0, 241, 900, 251), "red", width=6)
    pen.line((0, 1191, 900, 1201), "blue", width=6)
    buf = _scan(image)
    grid = detect(buf.getvalue(), 1910)
    assert grid.detected
    def crop(line, **kw):
        return np.asarray(Image.open(BytesIO(render_row_crop(buf, line, get_schema(1910), grid=grid, **kw))))
    first = crop(51)
    assert np.array_equal(first, crop(1))
    assert first.shape[0] < 65
    assert first[len(first)//2, 120:780, 1].mean() < 70
    last = crop(100)
    assert last[len(last)//2, 120:780, 0].mean() < 70
    moved = crop(51, offset=1)
    assert moved[len(moved)//2, 120:780, 1].mean() > 200


def test_blank_or_unfamiliar_layout_and_manual_center():
    buf = _scan(Image.new("RGB", (500, 1000), "white"))
    assert not detect(buf.getvalue(), 1850).detected
    assert Image.open(BytesIO(render_row_crop(buf, 42, get_schema(1850)))).height < 100
    with pytest.raises(ValueError, match="outside"):
        render_row_crop(buf, 43, get_schema(1850))
    image = Image.new("RGB", (500, 1000), "white")
    ImageDraw.Draw(image).rectangle((0, 695, 500, 705), "black")
    strip = render_row_crop(_scan(image), 43, get_schema(1850), center=.7, spacing=.012)
    pixels = np.asarray(Image.open(BytesIO(strip)))
    assert pixels.shape[:2] == (36, 500)
    assert pixels[18].mean() < 10


def test_policy_checks_pairing_and_does_not_expose_transcribed_names(tmp_path):
    cell = dict(entry_id=1, row_id="a", scan_id="scan", year=1880, field="Surname",
                row_status="aligned", model_confidence="high", confidence_probability=.99,
                image_sha256="same", ground_truth="Example", extracted="Exampel", line=1,
                match=True, normalized_exact_match=False, truth_nonblank=True)
    readings = [dict(cell, model="model/a"), dict(cell, model="model/b", model_confidence="low")]
    path = tmp_path / "audit.json"
    path.write_text(json.dumps({"cells": readings}))
    result = policy_summary(path)
    assert result["scans"] == {1880: 1}
    assert "Examp" not in json.dumps(result)
    a, b = [dict(zip(result["columns"], row)) for row in result["rows"]]
    assert a["agrees"] and a["probability"] == .99 and not a["exact"]
    assert b["probability"] == -1
    readings[1]["image_sha256"] = "different"
    path.write_text(json.dumps({"cells": readings}))
    with pytest.raises(ValueError, match="Mismatched"):
        policy_summary(path)
