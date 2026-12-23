"""Locate the main population grid on a scan. Printed line numbers stay unchanged."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import hashlib

import cv2
import numpy as np
from PIL import Image, ImageOps

from .form_columns import field_spans

# Rows, top of the first and bottom of the last, as fractions of the *paper* without
# film borders. Read from sample sheets of each form. These seed the search for the
# printed rules, they are not fixed pixel crops.
MEASURED = {
    1850: (42, .159, .966), 1860: (40, .174, .923), 1870: (40, .211, .919),
    1880: (50, .285, .940), 1900: (50, .247, .974), 1910: (50, .189, .963),
    1920: (50, .2045, .971), 1930: (50, .1765, .933), 1940: (40, .1975, .794),
    1950: (30, .280, .692),
}


@dataclass(frozen=True)
class Grid:
    x: np.ndarray
    top: np.ndarray
    pitch: np.ndarray
    rows: int
    left: float
    right: float
    detected: bool


def _extent(fraction, threshold):
    """First to last bright line. A sliver of film edge beyond a dark margin is not paper."""
    indices = np.flatnonzero(fraction > threshold)
    if len(indices) < len(fraction) * .35:
        return 0, len(fraction)
    runs = np.split(indices, np.flatnonzero(np.diff(indices) > len(fraction) * .025) + 1)
    paper = [run for run in runs if len(run) > len(fraction) * .015]
    return int(paper[0][0]), int(paper[-1][-1] + 1)


def _fit(profile, top, bottom, rows, radius):
    """Find a regularly spaced sequence of rules, tolerating gaps and handwritten ink."""
    pitch = (bottom - top) / rows
    shifts = np.linspace(-radius, radius, 41)
    a, b = np.meshgrid(shifts, shifts)
    start = top + a.ravel() * pitch
    stop = bottom + b.ravel() * pitch
    indices = np.rint(np.linspace(start, stop, rows+1)).astype(int)
    hits = np.take(profile, indices, mode="clip")
    score = hits.mean(axis=0)
    # Adjacent lines have almost the same periodic response. Prefer the known
    # header/footer positions, especially on partially written pages.
    score -= score.max() * .13 * (a.ravel()**2 + b.ravel()**2)
    best = int(score.argmax())
    return start[best], stop[best], score[best]


def locate(gray: np.ndarray, year: int) -> Grid:
    height, width = gray.shape
    paper = gray > 125
    y0, y1 = _extent(paper.mean(axis=1), .22)
    x0, x1 = _extent(paper.mean(axis=0), .42)
    # Some bound volumes show a sliver of a second page with its own
    # printed numbers. Locate the heavy binding in the outer margin.
    if year == 1880 and width > 300:
        for side in (0, 1):
            margin = gray[int(.15*height):int(.88*height), x0:x1]
            if side:
                margin = margin[:, ::-1]
            dark = (margin[:, :int(.18*margin.shape[1])] < 65).mean(axis=0)
            n = max(3, round(width*.018))
            seam = np.convolve(dark, np.ones(n)/n, mode="same")
            peak = int(seam.argmax())
            if peak > n and seam[peak] > .135:
                if side:
                    x1 -= peak
                else:
                    x0 += peak
    rows, start, end = MEASURED.get(year, (50, .2, .96))
    top, bottom = y0 + start*(y1-y0), y0 + end*(y1-y0)
    pitch = (bottom-top)/rows
    # Horizontal dark ridges relative to nearby paper. Clip very dark handwriting.
    local = cv2.blur(gray, (1, max(3, int(pitch*.22)*2+1)))
    ink = np.minimum(cv2.subtract(local, gray), 65)
    xs = np.linspace(.10, .90, 11) * (x1-x0) + x0
    profiles = []
    for x in xs:
        half = max(1, int(.055*(x1-x0)))
        projection = ink[:, max(0, int(x)-half):int(x)+half].mean(axis=1)
        profiles.append(cv2.GaussianBlur(projection, (1, 0), sigmaX=max(.55, pitch*.05)).ravel())
    middle = len(xs)//2
    # Work outwards so the grid follows skew and curvature across the binding.
    fits = {}
    for i in sorted(range(len(xs)), key=lambda index: abs(index-middle)):
        if i == middle:
            profile = np.mean(profiles[i-1:i+2], axis=0)
            fits[i] = _fit(profile, top, bottom, rows, 1.45)
        else:
            last = i + (1 if i < middle else -1)
            fits[i] = _fit(profiles[i], *fits[last][:2], rows, .45)
    starts, ends, scores = np.array([fits[i] for i in range(len(xs))]).T
    ruled = pitch >= 6 and np.median(scores) > max(4., 1.25*np.median(profiles))
    if not ruled:
        starts.fill(top)
        ends.fill(bottom)
    return Grid(xs/width, starts/height, (ends-starts)/(rows*height), rows,
                max(0., x0/width-.008), min(1., x1/width+.008), bool(ruled and year in MEASURED))


@lru_cache(maxsize=48)
def cached_grid(digest: str, year: int, path: str) -> Grid:
    # Keep only a small coordinate map in memory. Check the file again on a
    # cache miss so a changed scan cannot contaminate another image's geometry.
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Scan changed during alignment.")
    return detect(data, year)


def detect(data: bytes, year: int) -> Grid:
    with Image.open(BytesIO(data)) as im:
        ImageOps.exif_transpose(im, in_place=True)
        im.thumbnail((3000, 1900))
        return locate(np.asarray(im.convert("L")), year)


def render_row_crop(image_path, line, schema, field=None, *, offset=0., center=None,
                    center_x=.5, spacing=None, grid=None, layout=None):
    data = image_path.getvalue() if isinstance(image_path, BytesIO) else Path(image_path).read_bytes()
    grid = grid or detect(data, schema.year)
    index = line - 1
    # On a B side the first printed line is 51 (41 on the 1940 schedule).
    if schema.year in (1900, 1910, 1920, 1930, 1940) and grid.rows <= index < 2*grid.rows:
        index -= grid.rows
    if not 0 <= index < grid.rows and center is None:
        raise ValueError("Line outside this schedule. Select its position on the original scan.")
    with Image.open(BytesIO(data)) as im:
        ImageOps.exif_transpose(im, in_place=True)
        width, height = im.size
        left, right = (0., 1.) if layout else (grid.left, grid.right)
        mapped = [c for c in layout["columns"] if field and c["field"] == field] if layout else []
        if len(mapped) == 1:
            left, right = mapped[0]["left"], mapped[0]["right"]
        elif field in (spans := field_spans(schema.year)) and not layout:
            paper = right - left
            left, right = (left + (edge + pad)*paper for edge, pad in zip(spans[field], (-.004, .004)))
        x = np.arange(int(left*width), max(int(left*width)+1, round(right*width)))
        pitch = np.maximum(1., height*np.interp(x/width, grid.x, grid.pitch))
        middle = height*np.interp(x/width, grid.x, grid.top) + pitch*(index+.5)
        if center is not None:
            middle += center*height - np.interp(center_x*width, x, middle)
            if spacing is not None:
                pitch.fill(max(1., height*spacing))
        middle += offset*pitch
        count = max(3, min(round(3*np.median(pitch)), 8_000_000 // len(x)))
        ys = middle[None, :] + ((np.arange(count)+.5)/count-0.5)[:, None]*3*pitch
        y0 = max(0, min(height-1, int(ys.min())-2))
        y1 = min(height, max(y0+1, int(ys.max())+3))
        band = np.asarray(im.crop((0, y0, width, y1)).convert("RGB"))
        pixels = cv2.remap(band, np.broadcast_to(x, ys.shape).astype(np.float32),
                           (ys-y0).astype(np.float32), cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
        buffer = BytesIO()
        Image.fromarray(pixels).save(buffer, "JPEG", quality=96)
        return buffer.getvalue()
