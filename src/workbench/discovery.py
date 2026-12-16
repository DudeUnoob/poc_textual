"""Local, editable table proposals in the original scan's coordinate system."""
from __future__ import annotations

from io import BytesIO
import re

import cv2
import numpy as np
from PIL import Image

from .header_ocr import read_headers
from .row_grid import MEASURED, locate
from .schema import SCHEMAS

# Alias matches are proposals. Never replace what was actually read on the form.
_ALIASES = {
    "lastname": "Surname", "familyname": "Surname", "firstname": "Given Name",
    "forename": "Given Name", "name": "Name", "fullname": "Name",
    "tradeorcalling": "Occupation", "trade": "Occupation", "profession": "Occupation",
    "relation": "Relationship", "relationshiptohead": "Relationship",
    "line": "Line Number", "lineno": "Line Number", "linenumber": "Line Number",
    "dateofbirth": "Birth Date", "placeofbirth": "Birthplace", "address": "Address",
    "date": "Date", "city": "City", "state": "State", "country": "Country",
    "phone": "Phone", "email": "Email", "remarks": "Remarks", "notes": "Notes",
}

# Coordinates measured on sample paper rectangles, independent of scan resolution.
# Each tuple holds paper width, x coordinates of rules, and mapped cells by index.
# The original census forms use one full name column, even when the curated
# workbook splits names. Keep that single physical column in the proposal.
_FORM_COLUMNS = {
    1850: (1411, [160, 211, 262, 540, 579, 617, 656, 864, 938, 1145, 1172, 1199, 1226, 1336],
           {0: "Dwelling Number", 1: "Family Number", 2: "Name", 3: "Age", 4: "Gender",
            5: "Race", 6: "Occupation", 8: "Birth Place"}),
    1880: (1361, [66, 90, 112, 144, 173, 340, 364, 388, 411, 443, 524, 541, 557, 574,
                  591, 732, 764, 854, 870, 886, 903, 920, 936, 960, 984, 1008, 1120, 1203, 1287],
           {0: "Street Name", 2: "Dwelling Number", 3: "Family Number", 4: "Name",
            5: "Race", 6: "Gender", 7: "Age", 9: "Relation to Head of House",
            14: "Occupation", 25: "Birthplace", 26: "Father's Birthplace", 27: "Mother's Birthplace"}),
    1910: (1600, [73, 92, 121, 151, 180, 368, 454, 473, 497, 516, 539, 557, 576, 595,
                  698, 801, 905, 928, 953, 1034, 1131, 1229, 1261, 1285, 1309, 1334, 1357,
                  1382, 1406, 1425, 1443, 1462, 1484, 1508, 1533],
           {0: "Street Name", 2: "Dwelling Number", 3: "Family Number", 4: "Name",
            5: "Relationship", 6: "Gender", 7: "Race", 8: "Age", 9: "Marital Status",
            13: "Birthplace", 14: "Father's Birthplace", 15: "Mother's Birthplace",
            19: "Occupation", 20: "Industry"}),
    1950: (981, [67, 78, 104, 129, 154, 177, 189, 311, 360, 390, 407, 429, 454, 536, 558,
                 583, 614, 635, 656, 681, 768, 855, 873, 924],
           {0: "Street Name", 1: "House Number", 2: "Dwelling Number", 6: "Name",
            7: "Relation to Head of House", 8: "Race", 9: "Gender", 10: "Age",
            11: "Marital Status", 12: "Birth Place", 19: "Occupation", 20: "Industry",
            21: "Worker Class"}),
}


def _fit_columns(strength, year, left, right):
    """Fit width and horizontal offset, rejecting poorly supported templates."""
    width, positions, mappings = _FORM_COLUMNS[year]
    relative = np.array(positions) / width
    span = right - left
    scale, shift = np.meshgrid(np.linspace(.90, 1.10, 81), np.linspace(-.1, .1, 81))
    x = np.rint(left + span * (shift.ravel()[:, None] + relative * scale.ravel()[:, None])).astype(int)
    # Limit the effect of any single heavy rule or binding.
    blurred = cv2.GaussianBlur(np.minimum(strength, .22), (1, 0), max(1., span/800)).ravel()
    hits = np.take(blurred, x, mode="clip")
    score = hits.mean(axis=1)
    score[(x[:, 0] < 0) | (x[:, -1] > len(strength))] = 0
    best = int(score.argmax())
    if score[best] < .025 or np.mean(hits[best] > .015) < .45:
        return None
    rules = x[best].tolist()
    if min(np.diff(rules)) < 3:
        return None
    return rules, mappings


def _token(value):
    return re.sub("[^a-z0-9]", "", value.lower())


def _suggest(label, year):
    fields = SCHEMAS[year].fields if year in SCHEMAS else sorted({
        f for schema in SCHEMAS.values() for f in schema.fields
    })
    key = _token(label)
    direct = next((field for field in fields if _token(field) == key), None)
    if direct:
        return direct
    if year in SCHEMAS:
        if key in {"gender", "sex"}:
            return "Sex" if year == 1920 else "Gender"
        if key in {"relation", "relationship", "relationshiptohead"}:
            return next((f for f in fields if f.startswith("Relation")), "Relationship")
    return _ALIASES.get(key, "")


def _spans(mask, gap=1):
    """Contiguous occupied intervals, with a short tolerance for ink gaps."""
    occupied = np.flatnonzero(mask)
    if not len(occupied):
        return []
    splits = np.flatnonzero(np.diff(occupied) > gap) + 1
    return [(int(group[0]), int(group[-1])+1) for group in np.split(occupied, splits)]


def _horizontal_rules(ink):
    # Opening a horizontal strip suppresses small marks and keeps long rules.
    kernel = np.ones((1, max(15, ink.shape[1]//40)), np.uint8)
    return cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel)


def _rules(strength, minimum):
    runs = _spans(strength >= minimum, max(3, len(strength)//400))
    return [(a+b)//2 for a, b in runs if b-a <= max(10, len(strength)*.025)]


def _text_bounds(ink, axis_length, min_gap):
    """Use whitespace between runs of text when a ruling is absent."""
    spans = _spans(ink > max(1, .002*ink.max()), min_gap)
    spans = [(a, b) for a, b in spans if b-a >= 3]
    if not spans:
        return [0, axis_length]
    pad = max(3, min_gap//2)
    middle = [(a[1]+b[0])//2 for a, b in zip(spans, spans[1:])]
    return [max(0, spans[0][0]-pad), *middle, min(axis_length, spans[-1][1]+pad)]


def _census(gray, year, strength):
    if year not in MEASURED:
        return None
    grid = locate(gray, year)
    if not grid.detected:
        return None
    h, w = gray.shape
    top = np.median(grid.top)
    bottom = np.median(grid.top + grid.pitch * grid.rows)
    ys = np.rint(np.linspace(top, bottom, grid.rows+1)*h).astype(int)
    # A year is a hint, never permission to force the template onto arbitrary
    # scans. Require physical evidence of repeated rules at the expected pitch.
    peaks = [strength[max(0, y-3):y+4].max(initial=0) for y in ys]
    if np.mean(np.array(peaks) > .025) < .45 or ys[0] < 0 or ys[-1] > h:
        return None
    return ys.tolist(), round(grid.left*w), round(grid.right*w)


def _headers(gray, xs, top, bottom):
    # Suppress borders so nearby rules cannot be read as letters.
    pad = min(4, (bottom-top)//6)
    strip = gray[top+pad:bottom-pad].copy()
    for x in xs:
        strip[:, max(0, x-2):x+3] = 255
    return read_headers(Image.fromarray(strip), xs)


def discover(data: bytes, year: int | None = None) -> dict:
    """Propose a single table. Preserve blank columns and flag guesses explicitly."""
    with Image.open(BytesIO(data)) as scan:
        scan.thumbnail((3000, 1900))
        # Measured paper bounds use the raw film margins, as in the row viewer.
        # Render transparency on white separately for rule and print detection.
        original = np.asarray(scan.convert("L"))
        gray = original
        if "A" in scan.getbands() or "transparency" in scan.info:
            rgba = scan.convert("RGBA")
            scan = Image.new("RGB", rgba.size, "white")
            scan.paste(rgba, mask=rgba.getchannel("A"))
            gray = np.asarray(scan.convert("L"))
    h, w = gray.shape
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                              cv2.THRESH_BINARY_INV, 21, 9)
    warnings = []
    horizontal_mask = _horizontal_rules(ink)
    horizontal = horizontal_mask.mean(axis=1) / 255
    census = _census(original, year, horizontal)
    if census:
        ys, left, right = census
        method = "census"
        warnings.append("Check the printed numbers and column boundaries against this scan.")
    else:
        left, right = 0, w
        ys = _rules(horizontal, max(.15, horizontal.max()*.35))
        method = "ruled"
        if len(ys) < 2:
            # Vertical dividers must not join otherwise separate lines of text.
            text = cv2.subtract(ink, _horizontal_rules(ink.T).T)
            ys = _text_bounds(np.count_nonzero(text, axis=1), h, max(3, h//300))
            method = "text"
            warnings.append("No clear horizontal grid. Check the proposed text rows.")

    vertical = _horizontal_rules(ink[ys[0]:ys[-1]].T).mean(axis=1) / 255
    threshold = .11 if census else max(.60 if method == "text" else .15, vertical.max()*.35)
    xs = [x for x in _rules(vertical, threshold) if left <= x <= right]
    mappings = {}
    fit = _fit_columns(vertical, year, left, right) if census else None
    if fit:
        xs, mappings = fit
        warnings.append("Field suggestions use the matching census layout. Verify faint or merged columns.")
    if len(xs) < 2:
        # Likewise, ignore horizontal ruling when estimating column gaps.
        text = cv2.subtract(ink, horizontal_mask)[ys[0]:ys[-1]]
        xs = _text_bounds(np.count_nonzero(text, axis=0), w, max(12, w//45))
        warnings.append("No clear vertical grid. Check the gaps between columns.")
    if len(ys) == 2 and len(xs) == 2 and method == "text":
        method = "manual"
        warnings.append("No table found. Mark the layout manually.")
    if len(ys) > 502 or len(xs) > 151:
        warnings.append("Too many boundaries. Only the first section is shown.")
        ys, xs = ys[:501], xs[:151]

    labels = [""] * (len(xs)-1)
    if method != "manual" and len(ys) >= 3:
        top, bottom = (max(0, ys[0] - round(h*.09)), ys[0]) if census else ys[:2]
        observed = _headers(gray, xs, top, bottom) if bottom-top >= 8 else None
        if observed is None:
            warnings.append("Local header recognition unavailable. Enter printed headings manually.")
        elif census:
            labels = observed
        elif any(_suggest(s, year) for s in observed) or (
                sum(any(c.isalpha() for c in s) for s in observed) >= max(2, len(labels)*.6)
                and not any(any(c.isdigit() for c in s) for s in observed)):
            labels = observed
            ys = ys[1:]
            warnings.append("The first band was treated as headings. Check it against the original.")
        else:
            warnings.append("No clear header. The first band is still included as a row.")

    if len(ys) > 501:
        ys = ys[:501]
        warnings.append("Showing only the first 500 rows.")
    rows = [{"top": top/h, "bottom": bottom/h, "label": str(i)}
            for i, (top, bottom) in enumerate(zip(ys, ys[1:]), 1)]
    columns = [{"left": a/w, "right": b/w, "label": s, "field": mappings.get(i) or _suggest(s, year)}
               for i, (a, b, s) in enumerate(zip(xs, xs[1:], labels))]
    if not all(labels):
        warnings.append("Some headings are blank or unreadable. Check each mapping before reuse.")
    return {"rows": rows, "columns": columns, "method": method, "warnings": warnings}
