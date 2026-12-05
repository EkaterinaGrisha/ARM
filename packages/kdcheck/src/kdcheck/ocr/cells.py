"""Regions of a page image found by their ruled lines (:mod:`kdcheck.layout.raster`), and their cells read one by one.

The title block of a raster or a scan is placed by the lines of its form, so its cells are known even when the
recognizer misses the column labels; the table of a specification is placed by the frame and the block under it, its
columns and rows by GOST 2.106, or by a group form of GOST 2.113 with a column of quantities for each variant
(ADR-0025). Each cell of the block and each cell of a row is cut from the straightened image inside
its ruled lines, the lines that still cross it are wiped, and an empty one is not read. The rest is brought to the text
height the recognizer reads best and recognized in the languages of the cells. Text goes to the page in page units,
where the title block and the specification parsers take it from (:mod:`kdcheck.extract`). The cells are read by the
PP-OCRv5 recognizer when it is installed (:mod:`kdcheck.ocr.ppocr`, ADR-0024), else by Tesseract.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from kdcheck.config import RegionRules, Settings
from kdcheck.ingest.text import Line, Word
from kdcheck.layout import raster
from kdcheck.ocr import tesseract
from kdcheck.ocr.lexicon import correct, latin_words, lexicon
from kdcheck.ocr.lines import cyrillic_words, digits_for_letters, document_code, letters_for_digits

if TYPE_CHECKING:
    from kdcheck.ocr.ppocr import Recognizer

log = logging.getLogger(__name__)
Place = Callable[[float, float], tuple[float, float]]  # a pixel of the straightened image → a page point
Row = dict[str, list[Word]]  # the words of a specification row by column; «q0», «q1»… the quantities of the variants


@dataclass(frozen=True)
class FoundBlock:
    """A title block found on a page image: its form (None for form 2a of a later sheet) and where it sits."""

    form: int | None
    placement: raster.Placement


@dataclass
class FoundTable:
    """The table of a specification found on a page image: its rows read, and in a group one of GOST 2.113 by variant
    B the words at the top of each column of quantities, the number of its variant (ADR-0025)."""

    rows: list[Row] = field(default_factory=list)
    variants: list[list[Word]] = field(default_factory=list)
    top: float | None = None  # page units: the top line of its headers


@dataclass
class Regions:
    block: FoundBlock
    cells: dict[str, list[Line]] = field(default_factory=dict)  # title block cells read one by one, by field
    blank: set[str] = field(default_factory=set)  # title block cells with less ink than a digit
    table: FoundTable | None = None


def find(
    image: Image.Image, scale: float, origin: tuple[float, float], ppmm: float, settings: Settings
) -> Regions | None:
    """The regions of a page image placed on a page, with the cells of the title block and the rows of the table
    read: page = ``origin`` + pixels × ``scale``; ``ppmm`` is pixels per mm of the image."""
    gray = image.convert("L")
    forms = settings.forms
    corner = raster.find_corner(gray, ppmm, forms, settings.ingest.regions)
    if corner is None:
        return None
    block, turn = corner.block, corner.turn

    def place(x: float, y: float) -> tuple[float, float]:
        """A pixel of the straightened image on the page."""
        ox, oy = turn.original(x, y)
        return origin[0] + ox * scale, origin[1] + oy * scale

    x0, y0 = place(block.x0, block.y0)
    found = Regions(FoundBlock(block.form, raster.Placement(x0, y0, block.s * scale, turn.angle)))
    template = forms.title_block
    shape = template.continuation if block.form is None else template.forms[block.form]
    for name, (u0, v0, u1, v1) in shape.cells.model_dump(exclude_none=True).items():
        box = (block.x0 + u0 * block.s, block.y0 + v0 * block.s, block.x0 + u1 * block.s, block.y0 + v1 * block.s)
        found.cells[name] = read_cell(gray, corner, box, settings, place, name)
        if not found.cells[name] and _cut(gray, corner, box, settings) is None:
            found.blank.add(name)
    for name, box in raster.find_margin(gray, corner, template.margin, settings.ingest.regions).items():
        found.cells[name] = read_cell(gray, corner, box, settings, place, name, upward=True)
    table = raster.find_table(gray, corner, forms, settings.ingest.regions)
    if table is not None:
        found.table = FoundTable()
        if table.subheads is not None:
            top, bottom = table.subheads
            found.table.variants = [
                [w for line in read_cell(gray, corner, box, settings, place, "variant") for w in line.words]
                for box in _boxes(table, table.variants, top, bottom)
            ]
        found.table.rows = [
            row for row in (_read_row(gray, corner, table, r, settings, place) for r in table.rows) if row
        ]
        if table.rows:
            found.table.top = place(table.left, table.rows[0][0] - forms.specification.header_height * table.s)[1]
    return found


CODE = "code"  # the column of the designation read with every character, for a code of a maker


def _boxes(table: raster.Table, spans: list[tuple[float, float]], top: float, bottom: float) -> list[raster.Box]:
    return [(table.left + left * table.s, top, table.left + right * table.s, bottom) for left, right in spans]


def _read_row(
    gray: Image.Image,
    corner: raster.Corner,
    table: raster.Table,
    row: tuple[float, float],
    settings: Settings,
    place: Place,
) -> Row:
    """The words of a specification row, column by column; none for an empty row. The quantity of each variant of a
    group specification is the column «q0», «q1»… in the order of the variants. The designation is read once more
    with every character of the recognizer, as the column «code»: in a section of purchased items it is the code of
    a maker, which the parse of the specification takes there (dictionaries.yaml, code_sections)."""
    top, bottom = row
    names = [*table.columns, *(f"q{k}" for k in range(len(table.variants)))]
    spans = [*table.columns.values(), *table.variants]
    words: Row = {}
    for name, box in zip(names, _boxes(table, spans, top, bottom), strict=True):
        field = "quantity" if name.startswith("q") and name[1:].isdigit() else name
        if found := [w for line in read_cell(gray, corner, box, settings, place, field) for w in line.words]:
            words[name] = found
            if name == "designation":
                words[CODE] = [w for line in read_cell(gray, corner, box, settings, place, CODE) for w in line.words]
    return words


def _cut(
    gray: Image.Image, corner: raster.Corner, box: raster.Box, settings: Settings, *, upward: bool = False
) -> tuple[Image.Image, Image.Image] | None:
    """The cell at ``box`` cut inside its ruled lines, with the lines across it wiped, and its ink; none when it
    holds less ink than a digit. An ``upward`` cell is turned a quarter clockwise."""
    cells, s, level = settings.models.ocr.cells, corner.block.s, corner.level
    m = cells.margin * s
    image = wipe_lines(
        corner.turn.crop(gray, (box[0] + m, box[1] + m, box[2] - m, box[3] - m)), level, s, settings.ingest.regions
    )
    if upward:
        image = image.transpose(Image.Transpose.ROTATE_270)
    ink = raster.ink_mask(image, level)
    edge = settings.ingest.regions.line_band * s  # the edge of a ruled line may still lie along the cell: not text
    middle = raster.crop(ink, (edge, edge, ink.width - edge, ink.height - edge), fill=0)
    if raster.ink_share(middle) * middle.width * middle.height / s**2 < cells.min_ink:
        return None
    return image, ink


def read_cell(
    gray: Image.Image,
    corner: raster.Corner,
    box: raster.Box,
    settings: Settings,
    place: Place,
    field: str,
    *,
    upward: bool = False,
) -> list[Line]:
    """The lines of the cell ``field`` at ``box`` of the straightened image; none when it holds less ink than a digit.

    The cell is cut inside its ruled lines, the lines across it are wiped, and its tallest line of text is brought to
    the height the recognizer reads best, in black on white. The text of an ``upward`` cell, a column of the binding
    field, runs up the sheet: the cell is turned a quarter clockwise to be read.
    """
    cut = _cut(gray, corner, box, settings, upward=upward)
    if cut is None:
        return []
    image, ink = cut
    cells, s = settings.models.ocr.cells, corner.block.s
    m = cells.margin * s
    x0, y0 = box[0] + m, box[1] + m
    height = image.width if upward else image.height
    low, high = cells.text_range
    heights = [h for h in _bands(raster.profile(ink, vertical=False)) if low * s <= h <= high * s]
    f = cells.text_height / max(heights) if heights else cells.pixels_per_mm / s
    image = image.resize((max(1, round(image.width * f)), max(1, round(image.height * f))), Image.Resampling.LANCZOS)
    mask = raster.ink_mask(image, raster.otsu(image.histogram()))
    pad = round(cells.pixels_per_mm)  # a millimetre of paper around the text

    def to_page(x: float, y: float) -> tuple[float, float]:
        u, v = (x - pad) / f, (y - pad) / f
        if upward:  # back from the quarter turn clockwise
            u, v = v, height - u
        return place(u + x0, v + y0)

    if (reader := ppocr_reader(settings)) is not None:  # reads the grey image, cut to the lines of the mask (ADR-0024)
        from kdcheck.ocr import ppocr

        grey, ink = ImageOps.expand(image, border=pad, fill=raster.WHITE), ImageOps.expand(mask, border=pad, fill=0)
        rules, low_px, min_px = settings.models.ocr.ppocr, low * s * f, cells.min_ink * (s * f) ** 2
        parts = [(0, grey.width)]
        if field == "material" and (
            at := ppocr.fraction_split(np.asarray(ink) > 0, rules, low_px, min_px, cells.fraction_bar)
        ):
            parts = [(0, at), (at, grey.width)]  # the word of the sortament, then the fraction: read apart
        found = []
        for a, b in parts:

            def moved(x: float, y: float, a: int = a) -> tuple[float, float]:
                return to_page(x + a, y)

            found += ppocr.read(
                reader,
                grey.crop((a, 0, b, grey.height)),
                ink.crop((a, 0, b, ink.height)),
                moved,
                rules,
                low=low_px,
                min_ink=min_px,
                min_confidence=cells.min_word_confidence,
                characters=cells.characters.get(field),
                lookalikes=settings.dictionaries.latin_lookalikes,
            )
    else:
        found = tesseract.words(
            ImageOps.expand(mask.point(lambda v: raster.WHITE - v), border=pad, fill=raster.WHITE),
            cells.languages,
            cells.page_segmentation,
            cells.min_word_confidence,
            to_page,
            cells.characters.get(field),
        )
    if field in ("designation", "first_use"):
        return [_coded(ln, finish(field, ln.text, settings)) for ln in found]
    if field == "archive_number":
        return [replace(ln, text=finish(field, ln.text, settings)) for ln in found]
    if field not in cells.letters:
        return found
    return [
        replace(
            ln,
            text=finish(field, ln.text, settings),
            words=[replace(w, text=finish(field, w.text, settings)) for w in ln.words],
        )
        for ln in found
    ]


def finish(field: str, text: str, settings: Settings) -> str:
    """``text`` of a cell of ``field`` with the rules of the dictionaries for that cell: the code of a document, the
    digits of an inventory number, lookalikes of letters and the letters of the GOST type corrected by the lexicon
    (ADR-0037). The reading of the model goes through them as the reading of OCR does."""
    words = settings.dictionaries
    if field in ("designation", "first_use"):
        return document_code(text, words.document_codes, words.code_lookalikes)
    if field == "archive_number":
        return digits_for_letters(text, words.digit_lookalikes, words.latin_lookalikes)
    if field not in settings.models.ocr.cells.letters:
        return text
    text = cyrillic_words(letters_for_digits(text, words.letter_lookalikes), words.latin_lookalikes, words.lettering)
    vocabulary = lexicon(settings)
    if vocabulary is None:
        return text
    limits, lookalikes = settings.models.ocr.lexicon, {**words.lettering, **words.latin_lookalikes}
    text = latin_words(text, vocabulary, lookalikes, words.lettering_pairs, limits.min_length, limits.max_changes)
    return correct(text, vocabulary, words.lettering_pairs, limits.min_length, limits.max_changes, words.drawing_terms)


def _coded(line: Line, text: str) -> Line:
    """``line`` with ``text``, its document code read with a lookalike made the code; a row of a table takes its
    words."""
    return line if text == line.text else replace(line, text=text, words=[Word(text, line.bbox, line.engine)])


def ppocr_reader(settings: Settings) -> Recognizer | None:
    """The PP-OCRv5 recognizer when the cells are to be read by it and it is installed (ADR-0024); else Tesseract
    reads them."""
    if settings.models.ocr.cells.engine != "ppocr":
        return None
    try:
        from kdcheck.ocr import ppocr
    except ImportError:  # numpy is missing: kdcheck without the ppocr extra
        _no_ppocr()
        return None
    return ppocr.recognizer(settings.models.ocr.ppocr)


@functools.cache
def _no_ppocr() -> None:
    log.warning("Нет numpy и onnxruntime (kdcheck[ppocr]): ячейки читает Tesseract")


def _bands(rows: list[float]) -> list[int]:
    """Heights of the runs of rows with ink: the lines of text of a cell."""
    heights, run = [], 0
    for share in [*rows, 0.0]:
        if share > 0:
            run += 1
        elif run:
            heights.append(run)
            run = 0
    return heights


def wipe_lines(image: Image.Image, level: int, s: float, rules: RegionRules) -> Image.Image:
    """``image`` (``s`` pixels per mm) with the ruled lines that cross it from edge to edge painted over with paper,
    their blurred edges as far as ``line_band`` too."""
    mask = raster.ink_mask(image, level)
    clean = image.copy()
    draw = ImageDraw.Draw(clean)
    band = round(rules.line_band * s)
    for x in raster.runs(raster.profile(mask, vertical=True), rules.wipe_ink, rules.max_line_width * s):
        draw.rectangle([(x - band, 0), (x + band, image.height)], fill=raster.WHITE)
    for y in raster.runs(raster.profile(mask, vertical=False), rules.wipe_ink, rules.max_line_width * s):
        draw.rectangle([(0, y - band), (image.width, y + band)], fill=raster.WHITE)
    return clean
