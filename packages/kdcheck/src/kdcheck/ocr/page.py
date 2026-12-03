"""Lines of a page image found by the PP-OCRv5 text detector and read by the PP-OCRv5 recognizer on the CPU
(ADR-0036), in place of Tesseract.

The detector gives, for each pixel of the page brought to ``pixels_per_mm``, the probability that it lies in text. A
page larger than ``tile`` is detected in squares that overlap by ``overlap``; a square gives its map without the half
of the overlap at a joint, where it sees only part of a line. Pixels above ``threshold`` joined by their sides are the
core of a line, kept when their mean probability is ``box_threshold`` at least. The core is about as high as the
letters of its line. The box of DB, the core widened by its area × 1.5 / perimeter, holds the edges of the lines above
and below on a block of technical requirements, and the recognizer reads them into the line. So the line is cut from
the page image with ``margin`` of the height of its core above and below it and ``ends`` of it before and after, and
read whole. A core ``upright`` times taller than wide may hold text turned a quarter, a column of the binding field or
a vertical dimension: it is read as it is and turned either way, and the reading with the highest confidence is kept.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from kdcheck import cache
from kdcheck.config import OcrDetector, Settings
from kdcheck.ingest.text import Line, split_wide_lines
from kdcheck.layout import raster
from kdcheck.ocr import ppocr

Box = tuple[float, float, float, float]
Place = Callable[[float, float], tuple[float, float]]
SIDE = 32  # the sides of an image the detector reads are multiples of it


def read(
    image: Image.Image,
    scale: float,
    origin: tuple[float, float],
    ppmm: float,
    settings: Settings,
    detector: ppocr.Detector,
    recognizer: ppocr.Recognizer,
) -> list[Line]:
    """The lines of a page image: page = ``origin`` + pixels × ``scale``; ``ppmm`` is pixels per mm of the image."""
    ocr = settings.models.ocr
    grey = image.convert("L")
    f = ocr.detector.pixels_per_mm / ppmm
    rules = ocr.detector
    found = cache.lookup(
        "ppocr-det",
        lambda: {
            "version": detector.version,
            "rules": rules.model_dump(include={"pixels_per_mm", "tile", "overlap", "threshold", "box_threshold"}),
            "f": f,
            "pixels": cache.pixels(grey),
        },
        lambda: [list(b) for b in cores(detector, grey, f, rules)],
    )
    lines: list[Line] = []
    for core in found:
        if min(core[2] - core[0], core[3] - core[1]) * f >= rules.min_side:
            lines += _read_core(grey, (core[0], core[1], core[2], core[3]), scale, origin, settings, recognizer)
    return split_wide_lines(lines, settings.ingest.text.cell_gap)


def cores(detector: ppocr.Detector, grey: Image.Image, f: float, rules: OcrDetector) -> list[Box]:
    """The cores of the lines of ``grey`` in its pixels, detected on it brought to ``f`` of its size."""
    size = (max(1, round(grey.width * f)), max(1, round(grey.height * f)))
    small = np.asarray(grey.resize(size, Image.Resampling.BILINEAR), dtype=np.uint8)
    found = text_cores(probabilities(detector, small, rules), rules)
    return [(x0 / f, y0 / f, x1 / f, y1 / f) for x0, y0, x1, y1 in found]


def probabilities(detector: ppocr.Detector, grey: NDArray[np.uint8], rules: OcrDetector) -> NDArray[np.float32]:
    """The map of the detector over ``grey``, read in squares of ``rules.tile`` that overlap by ``rules.overlap``."""
    height, width = grey.shape
    step, half = rules.tile - rules.overlap, rules.overlap // 2
    out = np.zeros((height, width), dtype=np.float32)
    for top in range(0, max(1, height - rules.overlap), step):
        for left in range(0, max(1, width - rules.overlap), step):
            bottom, right = min(height, top + rules.tile), min(width, left + rules.tile)
            padded = np.full((_up(bottom - top), _up(right - left)), raster.WHITE, dtype=np.uint8)
            padded[: bottom - top, : right - left] = grey[top:bottom, left:right]
            found = detector.probabilities(padded)[: bottom - top, : right - left]
            dy, dx = (half if top else 0), (half if left else 0)
            out[top + dy : bottom, left + dx : right] = found[dy:, dx:]
    return out


def _up(n: int) -> int:
    return -(-n // SIDE) * SIDE


def text_cores(prob: NDArray[np.float32], rules: OcrDetector) -> list[Box]:
    """The boxes of the cores of lines on a map of the detector, in its pixels."""
    return [
        (x0, y0, x1, y1)
        for (x0, y0, x1, y1), count, total in components(prob > rules.threshold, prob)
        if total / count >= rules.box_threshold
    ]


def components(
    mask: NDArray[np.bool_], values: NDArray[np.float32]
) -> list[tuple[tuple[int, int, int, int], int, float]]:
    """The groups of True pixels of ``mask`` joined by their sides: the box of each, its number of pixels and the sum
    of ``values`` over them. A run of a row joins the runs of the row above that it touches."""
    parent: list[int] = []

    def root(k: int) -> int:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    runs: list[tuple[int, int, int, int]] = []  # row, start, end, label
    above: list[tuple[int, int, int]] = []
    for y in np.flatnonzero(mask.any(axis=1)).tolist():
        if runs and runs[-1][0] != y - 1:
            above = []
        row = []
        j = 0
        for a, b in ppocr.runs(mask[y]):
            while j < len(above) and above[j][1] <= a:
                j += 1
            label, k = -1, j
            while k < len(above) and above[k][0] < b:
                r = root(above[k][2])
                if label < 0:
                    label = r
                elif r != label:
                    parent[r] = label
                k += 1
            if label < 0:
                label = len(parent)
                parent.append(label)
            row.append((a, b, label))
            runs.append((y, a, b, label))
        above = row
    groups: dict[int, tuple[int, int, int, int, int, float]] = {}  # x0, y0, x1, y1, pixels, sum
    for y, a, b, label in runs:
        r = root(label)
        x0, y0, x1, y1, n, total = groups.get(r, (a, y, b, y + 1, 0, 0.0))
        groups[r] = (min(x0, a), y0, max(x1, b), y + 1, n + b - a, total + float(values[y, a:b].sum()))
    return [((x0, y0, x1, y1), n, total) for x0, y0, x1, y1, n, total in groups.values()]


def _read_core(
    grey: Image.Image,
    core: Box,
    scale: float,
    origin: tuple[float, float],
    settings: Settings,
    recognizer: ppocr.Recognizer,
) -> list[Line]:
    """The line of a ``core`` of the detector in pixels of the page image; a core much taller than wide is read turned
    either way too, and the most confident reading is kept."""
    rules = settings.models.ocr.detector
    x0, y0, x1, y1 = core
    w, h = x1 - x0, y1 - y0
    box = (x0 - rules.ends * h, y0 - rules.margin * h, x1 + rules.ends * h, y1 + rules.margin * h)
    readings = [_read_cut(grey, box, core, None, scale, origin, settings, recognizer)]
    if h > rules.upright * w:
        box = (x0 - rules.margin * w, y0 - rules.ends * w, x1 + rules.margin * w, y1 + rules.ends * w)
        readings += [
            _read_cut(grey, box, core, turn, scale, origin, settings, recognizer)
            for turn in (Image.Transpose.ROTATE_270, Image.Transpose.ROTATE_90)  # text running up, then down
        ]
    best: list[Line] = []
    score = -1.0
    for lines in readings:
        chars = sum(len(ln.text) for ln in lines)
        mean = sum((ln.confidence or 0) * len(ln.text) for ln in lines) / chars if chars else 0.0
        if mean > score:
            best, score = lines, mean
    return best


def _read_cut(
    grey: Image.Image,
    box: Box,
    core: Box,
    turn: Image.Transpose | None,
    scale: float,
    origin: tuple[float, float],
    settings: Settings,
    recognizer: ppocr.Recognizer,
) -> list[Line]:
    """The line cut from ``box`` of the page image, turned by ``turn`` before it is read. Its words are placed by their
    ink across the ``core`` and half the ``margin`` beside it: the box holds the edges of the lines next to it, and
    a word placed by them would join two items of technical requirements into one row."""
    crop = (
        max(0, round(box[0])),
        max(0, round(box[1])),
        min(grey.width, round(box[2])),
        min(grey.height, round(box[3])),
    )
    if crop[2] <= crop[0] or crop[3] <= crop[1]:
        return []
    image = grey.crop(crop)
    width, height = image.size

    def page(x: float, y: float) -> tuple[float, float]:
        return origin[0] + (crop[0] + x) * scale, origin[1] + (crop[1] + y) * scale

    place: Place = page
    if turn is Image.Transpose.ROTATE_270:  # a quarter clockwise
        place = lambda x, y: page(y, height - x)  # noqa: E731
    elif turn is Image.Transpose.ROTATE_90:
        place = lambda x, y: page(width - y, x)  # noqa: E731
    ocr = settings.models.ocr
    ink = np.asarray(raster.ink_mask(image, raster.otsu(image.histogram()))).copy()
    across = (core[0] - crop[0], core[2] - crop[0]) if turn is not None else (core[1] - crop[1], core[3] - crop[1])
    pad = ocr.detector.margin / 2 * (across[1] - across[0])
    a, b = max(0, round(across[0] - pad)), round(across[1] + pad)
    if turn is not None:
        ink[:, :a], ink[:, b:] = 0, 0
    else:
        ink[:a], ink[b:] = 0, 0
    mask = Image.fromarray(ink)
    if turn is not None:
        image, mask = image.transpose(turn), mask.transpose(turn)
    lines = ppocr.read(
        recognizer,
        image,
        mask,
        place,
        ocr.ppocr,
        low=0,
        min_ink=0,
        min_confidence=ocr.min_word_confidence,
        characters=ocr.ppocr.page_characters,
        lookalikes=ocr.ppocr.page_lookalikes,
        whole=True,
    )
    return [replace(ln, vertical=True) for ln in lines] if turn is not None else lines
