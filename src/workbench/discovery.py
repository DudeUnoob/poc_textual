"""Local, editable table proposals in the original scan's coordinate system."""
from __future__ import annotations

from io import BytesIO
import re

import cv2
import numpy as np
from PIL import Image

from .form_columns import FORM_RULES, printed_rules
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

def _fit_columns(strength, year, left, right):
    """Fit width and horizontal offset, rejecting poorly supported templates."""
    width, positions, mappings = printed_rules(year)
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


def _name_columns(xs, fitted, mappings, reach):
    """Give the measured columns their names and leave the rest of the ruling as found.

    A fitted edge moves to the printed rule beside it. Rules found inside a measured
    column are handwriting or noise, because the form has none there. A wrong name is
    worse than none, so a skewed page that matches under half its rules gets no names.
    """
    nearest = [min(xs, key=lambda rule: abs(rule - x), default=-reach) for x in fitted]
    beside = [abs(rule - x) <= reach for rule, x in zip(nearest, fitted)]
    if np.mean(beside) < .5:
        return None
    edges = [rule if close else x for rule, x, close in zip(nearest, fitted, beside)]
    if min(np.diff(edges)) < 3:
        edges = fitted
    named = {edges[i]: (edges[i+1], name) for i, name in mappings.items()}
    others = [x for x in xs if all(abs(x - e) > reach for e in edges)
              and not any(a < x < b for a, (b, _) in named.items())]
    rules = sorted({*edges, *others})
    return rules, {i: named[x][1] for i, x in enumerate(rules) if x in named}


def _token(value):
    return re.sub("[^a-z0-9]", "", value.lower())


def _suggest(label, year, columns=()):
    fields = columns or (SCHEMAS[year].fields if year in SCHEMAS else sorted({
        f for schema in SCHEMAS.values() for f in schema.fields
    }))
    key = _token(label)
    direct = next((field for field in fields if _token(field) == key), None)
    if direct:
        return direct
    if columns:
        alias = _ALIASES.get(key, "")
        return alias if alias in columns else ""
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


def discover(data: bytes, year: int | None = None, columns: tuple[str, ...] = ()) -> dict:
    """Propose a single table. Preserve blank columns and flag guesses explicitly.

    ``columns`` are the names the batch asks for. Headings are matched to those alone, and when the
    ruling has as many columns as there are names, or one more for the printed line numbers, they are
    taken in the order given.
    """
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
    fit = _fit_columns(vertical, year, left, right) if census and printed_rules(year) else None
    if fit and year not in FORM_RULES:
        fit = _name_columns(xs, *fit, reach=(right-left)*.004)
    if fit:
        xs, mappings = fit
        warnings.append("Field suggestions use the matching census layout. Verify faint or merged columns.")
    elif census:
        warnings.append("This page is too slanted or faint to name its columns. Name them, or use a template.")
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
            # Headings need more room than a line of writing, so a tall first band is theirs.
            if not census and len(ys) >= 4 and ys[1]-ys[0] > 1.4*np.median(np.diff(ys[1:])):
                ys = ys[1:]
                warnings.append("The first band is taller than the rest and was taken as headings.")
        elif census:
            labels = observed
        elif any(_suggest(s, year, columns) for s in observed) or (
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
    fields = [mappings.get(i) or _suggest(s, year, columns) for i, s in enumerate(labels)]
    # A page usually prints its line numbers too, and the batch never names that column.
    order = {len(columns): columns, len(columns)+1: ("Line Number", *columns)}.get(len(labels))
    if columns and not any(fields) and order:
        fields = order
        warnings.append("Columns are named in the order of this batch. Check each against the page.")
    found = [{"left": a/w, "right": b/w, "label": s, "field": field}
             for a, b, s, field in zip(xs, xs[1:], labels, fields)]
    if not all(labels):
        warnings.append("Some headings are blank or unreadable. Check each mapping before reuse.")
    return {"rows": rows, "columns": found, "method": method, "warnings": warnings}
