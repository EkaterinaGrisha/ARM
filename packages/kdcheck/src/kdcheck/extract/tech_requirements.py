"""Technical requirements block: the text above the title block, split into numbered items."""

from __future__ import annotations

import re

from kdcheck.config import TechRequirementsTemplate
from kdcheck.extract.title_block import Geometry
from kdcheck.ingest.document import LoadedDocument, Page
from kdcheck.ingest.text import Line, Word, lines_confidence
from kdcheck.ocr.lines import MISREAD_NUMBER
from kdcheck.schemas import Extracted


def requirement_lines(
    page: Page, geom: Geometry, block: TechRequirementsTemplate, *, numbered: bool = True
) -> list[Line]:
    """Requirement lines: the text block right above the title block. ``numbered``: only when one of its lines starts
    with the number of an item, as OCR reads it. The model reads the block again and needs no such sign (ADR-0023);
    without it the block ends at a row that starts ``row_indent`` right of the rows below: text of the field."""
    s = geom.s
    left, right = geom.x0 + block.left * s, geom.x0 + block.right * s
    candidates = [
        ln
        for ln in page.lines
        if not ln.vertical
        and ln.bbox[3] <= geom.y0 + block.bottom_tolerance * s
        and ln.bbox[0] >= left - block.left_reach * s
        and ln.cx <= right
        and ln.bbox[2] > left
    ]
    if page.method == "text_layer":  # OCR boxes put a storey into the row above or below, not by its fraction
        candidates = fractions(candidates, block.storey_chars, block.storey_overlap)
    candidates.sort(key=lambda ln: -ln.bbox[3])
    picked: list[Line] = []
    edge = geom.y0
    for ln in candidates:
        gap = edge - ln.bbox[3]
        limit = (
            block.first_gap * s
            if not picked
            else max(block.line_gap * (ln.bbox[3] - ln.bbox[1]), block.min_line_gap * s)
        )
        if gap > limit:
            if picked:
                break
            continue
        picked.append(ln)
        edge = min(edge, ln.bbox[1])
    if not numbered:
        picked = _aligned(picked, block, s)
    picked.sort(key=lambda ln: (ln.bbox[1], ln.bbox[0]))
    numbers = {id(n) for n in column_numbers(picked, block).values()}
    if numbered and not numbers and not any(_NUMBERED.match(ln.text) for ln in picked):
        return []
    if not numbers:
        return picked
    # a row read by OCR comes in pieces whose tops differ: one with a number in its column is read left to right
    ordered: list[Line] = []
    for row in block_rows(picked, block.row_overlap):
        ordered += row if any(id(ln) in numbers for ln in row) else sorted(row, key=lambda ln: (ln.bbox[1], ln.bbox[0]))
    return ordered


def fractions(lines: list[Line], storey_chars: int, overlap: float) -> list[Line]:
    """``lines`` with each fraction in two storeys, «IT14» over «2», written as «IT14/2» in its row.

    The denominator is a short line right under the numerator. A text layer may join the numerator to the end of its
    row, «±IT14»: then the denominator starts above the bottom of that line, where a row below never starts. A
    numerator of a line of its own is short too, and a taller row passes between the two storeys; the fraction goes
    level with that row, as sorted by its top it would go to the row above."""
    lines = list(lines)
    storeys = [ln for ln in lines if len(ln.text.strip()) <= storey_chars and not _ITEM_NUMBER.match(ln.text)]
    for bottom in storeys:
        if not any(ln is bottom for ln in lines):  # joined to a fraction already
            continue
        height = bottom.bbox[3] - bottom.bbox[1]
        found: list[tuple[Line, Word, Line | None]] = []
        for ln in lines:
            if ln is bottom:
                continue
            for w in ln.words:
                if not (w.bbox[0] <= bottom.cx <= w.bbox[2] and w.cy < bottom.cy):
                    continue
                if bottom.bbox[1] < w.bbox[3] - overlap * height:
                    found.append((ln, w, None))
                elif any(ln is o for o in storeys) and bottom.bbox[1] - w.bbox[3] <= height / 2:
                    rows = [o for o in lines if o.bbox[3] - o.bbox[1] > height and ln.cy < o.cy < bottom.cy]
                    if rows:
                        found.append((ln, w, rows[0]))
        if not found:
            continue
        top, word, row = max(found, key=lambda f: f[1].bbox[3])
        joined = Word(f"{word.text}/{bottom.text.strip()}", _union([word.bbox, bottom.bbox]), word.engine)
        bbox = top.bbox  # the denominator hangs below the row; it must not reach the row under it
        if row is not None:
            bbox = (min(top.bbox[0], bottom.bbox[0]), row.bbox[1], max(top.bbox[2], bottom.bbox[2]), row.bbox[3])
        at = top.text.rfind(word.text)
        confidences = [c for c in (top.confidence, bottom.confidence) if c is not None]
        line = Line(
            text=top.text[:at] + joined.text + top.text[at + len(word.text) :] if at >= 0 else joined.text,
            bbox=bbox,
            size=top.size,
            vertical=top.vertical,
            words=[joined if w is word else w for w in top.words],
            confidence=min(confidences) if confidences else None,
            engine=top.engine,
        )
        lines = [line if ln is top else ln for ln in lines if ln is not bottom]
    return lines


def _union(boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def block_rows(lines: list[Line], overlap: float) -> list[list[Line]]:
    """``lines`` joined into rows, top to bottom, each row left to right: OCR splits a row into pieces, and pieces of
    one row share ``overlap`` of the height of the lower one."""
    rows: list[list[Line]] = []
    for ln in sorted(lines, key=lambda ln: (ln.bbox[1], ln.bbox[0])):
        if rows:
            top, bottom = min(p.bbox[1] for p in rows[-1]), max(p.bbox[3] for p in rows[-1])
            if min(ln.bbox[3], bottom) - max(ln.bbox[1], top) > overlap * min(ln.bbox[3] - ln.bbox[1], bottom - top):
                rows[-1].append(ln)
                continue
        rows.append([ln])
    return [sorted(row, key=lambda p: p.bbox[0]) for row in rows]


def _aligned(lines: list[Line], block: TechRequirementsTemplate, s: float) -> list[Line]:
    """``lines`` by rows from the bottom up, to a row whose leftmost piece starts more than ``row_indent`` right of
    the rows below."""
    kept: list[Line] = []
    edge: float | None = None
    for row in reversed(block_rows(lines, block.row_overlap)):
        start = row[0].bbox[0]
        if edge is not None and start > edge + block.row_indent * s:
            break
        edge = start if edge is None else min(edge, start)
        kept += row
    return kept


_ITEM_NUMBER = re.compile(r"^\s*\d{1,2}\s?[.)]\s*$")  # «2.» in a column of its own: never a storey of a fraction
_NUMBERED = re.compile(r"^\s*\S{0,2}\d{1,2}\s?[.)]\s")
_NUMBER_ALONE = re.compile(r"^\s*[il|]?\s?\d{1,2}\s?[.)]?\s*$")  # OCR loses the point after a number now and then


def column_numbers(lines: list[Line], block: TechRequirementsTemplate) -> dict[int, Line]:
    """Numbers of items written in a column of their own, by the id of the line of text each one numbers.

    A CAD system may write «1.» left of its text as a line of its own. Such a number is the leftmost piece of its
    row, and the text of its item starts at most ``number_gap`` heights of the number right of it, on the same row."""
    found: dict[int, Line] = {}
    for ln in lines:
        if not _NUMBER_ALONE.match(ln.text):
            continue
        height = ln.bbox[3] - ln.bbox[1]
        row = [
            o
            for o in lines
            if o is not ln
            and min(o.bbox[3], ln.bbox[3]) - max(o.bbox[1], ln.bbox[1])
            > block.row_overlap * min(height, o.bbox[3] - o.bbox[1])
        ]
        if any(o.bbox[0] < ln.bbox[0] for o in row):
            continue
        right = [o for o in row if 0 <= o.bbox[0] - ln.bbox[2] <= block.number_gap * height]
        text = min(right, key=lambda o: o.bbox[0], default=None)
        if text is not None and not _NUMBER_ALONE.match(text.text):
            found.setdefault(id(text), ln)
    return found


# the number of an item: «2.» or «2)», never the start of «48...53 HRC» or «2,5 мм» that continues the item before
_ITEM_START = re.compile(r"^\s*(?:[il|]?\s?)?(\d{1,2})\s?(?:\.(?![.\d])|\))\s*")


def item_texts(
    texts: list[str], block: TechRequirementsTemplate, numbers: frozenset[int] = frozenset(), *, ocr: bool = False
) -> list[tuple[str, list[int]]]:
    """The items of a block from its lines in order: the text of each and the indices of its lines. A line that starts
    with a number starts an item, and so does each line of ``numbers``, a number in a column of its own, even without
    its point; the others continue the item before. The heading is no item."""
    heading = re.compile(re.escape(block.heading), re.IGNORECASE)
    items: list[tuple[str, list[int]]] = []
    for i, raw in enumerate(texts):
        text = raw.strip()
        if not text or heading.fullmatch(text):
            continue
        m = _NUMBER_ALONE.match(text) if i in numbers else _ITEM_START.match(text)
        if m is None and ocr and items:
            m = MISREAD_NUMBER.match(text)
        if m or not items:
            items.append((text[m.end() :] if m else re.sub(r"^\S{1,3}\.\s", "", text), [i]))
        else:
            prev_text, prev_lines = items[-1]
            items[-1] = (f"{prev_text} {text}", prev_lines + [i])
    return items


def requirement_items(
    doc: LoadedDocument, page: Page, lines: list[Line], block: TechRequirementsTemplate
) -> list[Extracted]:
    result = []
    numbers = {id(n) for n in column_numbers(lines, block).values()}
    starts = frozenset(i for i, ln in enumerate(lines) if id(ln) in numbers)
    for text, indices in item_texts([ln.text for ln in lines], block, starts, ocr=page.method == "ocr"):
        lns = [lines[i] for i in indices]
        bbox = (
            min(ln.bbox[0] for ln in lns),
            min(ln.bbox[1] for ln in lns),
            max(ln.bbox[2] for ln in lns),
            max(ln.bbox[3] for ln in lns),
        )
        raw = " ".join(ln.text for ln in lns)
        conf = lines_confidence(lns)
        source = doc.source(page, bbox, raw, conf, lns[0].engine)
        result.append(Extracted(value=text.strip(), raw=raw, confidence=conf, source=source))
    return result
