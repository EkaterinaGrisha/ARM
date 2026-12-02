"""Lines of a drawing read again by PP-OCRv5 and weighed with the reading of Tesseract (ADR-0030).

Tesseract finds the lines of a page image outside its tables: the technical requirements and the notes of the field.
PP-OCRv5 reads the same lines right far more often, and the two err differently: Tesseract takes the GOST lettering of
«в» for «б» and loses letters, PP-OCRv5 drops a full stop or two dots of «...» and reads «О» inside a word as «0». So
the weighed reading is that of PP-OCRv5 with the signs only Tesseract read, and then the rules of the dictionaries: a
digit between Cyrillic letters is its letter, a range read with two dots gets three.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from kdcheck.config import OcrLines, Settings
from kdcheck.ingest.text import Line, Word
from kdcheck.layout.raster import WHITE, Placement

if TYPE_CHECKING:
    from kdcheck.ocr.ppocr import Recognizer

CYRILLIC = re.compile(r"[А-Яа-яЁё]")
ITEM_NUMBER = re.compile(r"^\s*\d{1,2}\s?[.)]\s")  # «3. », the start of an item of technical requirements
# the start of an item whose number OCR read as a letter or lost, «В. Острые», «. Покрытие»: a capital follows
MISREAD_NUMBER = re.compile(r"^\s*[\dIl|!ВBЗбОO]{0,2}\s?\.\s+(?=[А-ЯЁ])")


def weigh(tesseract: str, ppocr: str) -> str:
    """The reading of PP-OCRv5 with the signs it left out where Tesseract read them, a sign being neither a letter nor
    a digit, and with the number of an item Tesseract read: PP-OCRv5 reads «3.» at the start of a line as «В.», and
    the item would run into the one before it."""
    number = ITEM_NUMBER.match(tesseract)
    if number and not ITEM_NUMBER.match(ppocr):
        first, _, rest = ppocr.strip().partition(" ")
        ppocr = number.group(0) + (rest if len(first) <= 3 else ppocr.strip())
        tesseract = number.group(0) + tesseract[number.end() :]
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, tesseract, ppocr, autojunk=False).get_opcodes():
        cut = tesseract[i1:i2]
        if tag != "delete":
            out.append(ppocr[j1:j2])
        elif cut.strip() and not any(c.isalnum() for c in cut):
            out.append(cut)
    return "".join(out)


def letters_for_digits(text: str, lookalikes: Mapping[str, str]) -> str:
    """``text`` with a digit of ``lookalikes`` between two Cyrillic letters read as its letter, in the case of the
    letter after it: «Г0СТ» → «ГОСТ», «Б0лт» → «Болт»."""
    chars = list(text)
    for i in range(1, len(chars) - 1):
        letter = lookalikes.get(chars[i])
        before, after = chars[i - 1], chars[i + 1]
        if letter and CYRILLIC.match(before) and CYRILLIC.match(after):
            chars[i] = letter.lower() if after.islower() else letter.upper()
    return "".join(chars)


def reread(
    lines: list[Line],
    image: Image.Image,
    scale: float,
    origin: tuple[float, float],
    block: Placement,
    settings: Settings,
) -> list[Line]:
    """``lines`` of a page image with those outside the title block at ``block`` read again by PP-OCRv5 and weighed;
    page = ``origin`` + pixels × ``scale``. As they were without the files of the recognizer. A line keeps the words
    of Tesseract: their boxes place labels of the form, and its text is what the extractors read."""
    from kdcheck.ocr import ppocr

    rules = settings.models.ocr
    reader = ppocr.recognizer(rules.ppocr)
    if reader is None:
        return lines
    words = settings.dictionaries
    note = re.compile(words.note_words)
    grey = image.convert("L")
    out = []
    for ln in lines:
        if ln.vertical or (ln.cx >= block.x0 and ln.cy >= block.y0):
            out.append(ln)
            continue
        x0, y0, x1, y1 = ln.bbox
        if note.search(ln.text):
            x0 = note_start(grey, ln, scale, origin, rules.lines)
        m = rules.lines.margin * (y1 - y0)
        crop = grey.crop(
            (
                (x0 - m - origin[0]) / scale,
                (y0 - m - origin[1]) / scale,
                (x1 + m - origin[0]) / scale,
                (y1 + m - origin[1]) / scale,
            )
        )
        chars = ppocr.decode(reader.probabilities(crop, rules.ppocr.height), reader.alphabet)
        read = "".join(c.text for c in chars).strip()
        if not read:
            out.append(ln)
            continue
        text = letters_for_digits(weigh(ln.text, read), words.letter_lookalikes)
        text = re.sub(words.range_dots, "...", text)
        confidence = round(sum(c.probability for c in chars) / len(chars), 2)
        engine = (reader.name, reader.version)
        out.append(dataclasses.replace(ln, bbox=(x0, y0, x1, y1), text=text, confidence=confidence, engine=engine))
    return out + item_numbers(out, grey, scale, origin, block, settings, reader)


def note_start(grey: Image.Image, ln: Line, scale: float, origin: tuple[float, float], rules: OcrLines) -> float:
    """Where the ink of a note begins left of its line: Tesseract loses a designation set in the slanted type of GOST
    in front of the word of a note, «АРМ.303411.201-10 зеркальное изображение». The ink goes on left while no gap in it
    is wider than ``note_gap`` heights of the line, within ``note_reach`` heights and up to a ruled line."""
    x0, y0, _, y1 = ln.bbox
    height = y1 - y0
    left = max(origin[0], x0 - rules.note_reach * height)
    box = ((left - origin[0]) / scale, (y0 - origin[1]) / scale, (x0 - origin[0]) / scale, (y1 - origin[1]) / scale)
    ink = np.asarray(grey.crop(box)) < rules.ink_level
    ruled = np.flatnonzero(ink.sum(axis=0) >= rules.rule_height * ink.shape[0])
    columns = np.flatnonzero(ink.any(axis=0))
    start, edge = None, ink.shape[1]
    for c in columns[columns > (ruled[-1] if len(ruled) else -1)][::-1]:
        if (edge - c - 1) * scale > rules.note_gap * height:
            break
        start = edge = int(c)
    return x0 if start is None else origin[0] + (round(box[0]) + start) * scale


def item_numbers(
    lines: list[Line],
    grey: Image.Image,
    scale: float,
    origin: tuple[float, float],
    block: Placement,
    settings: Settings,
    reader: Recognizer,
) -> list[Line]:
    """Numbers of items of technical requirements written in a column of their own, which Tesseract does not find
    on a page image. Left of each line above the title block at ``block`` and within the width of the requirements,
    within ``number_gap`` heights of the line, where no line was read and there is ink of a digit's height, PP-OCRv5
    reads digits. «3.» or «3» read there is a line of its own, as a text layer gives it
    (``tech_requirements.column_numbers``), when another number stands in the same column: GOST 2.316 numbers the
    items only when there are two of them or more, and a stroke of the field read as «1» stands alone."""
    from kdcheck.ocr import ppocr

    tt, rules = settings.forms.tech_requirements, settings.models.ocr.lines
    limit = ppocr.allowed(reader.alphabet, "0123456789.)", ())
    found: list[Line] = []
    for ln in lines:
        x0, y0, x1, y1 = ln.bbox
        if ln.vertical or ln.cy >= block.y0 or not block.x0 + (tt.left - tt.left_reach) * block.s <= x0:
            continue
        if ln.cx > block.x0 + tt.right * block.s or ITEM_NUMBER.match(ln.text) or MISREAD_NUMBER.match(ln.text):
            continue
        height, left = y1 - y0, x0 - tt.number_gap * (y1 - y0)
        if any(
            o is not ln and o.bbox[0] < x0 and o.bbox[2] > left and min(o.bbox[3], y1) > max(o.bbox[1], y0)
            for o in lines
        ):
            continue
        m = rules.margin * height
        box = (
            (left - origin[0]) / scale,
            (y0 - m - origin[1]) / scale,
            (x0 - origin[0]) / scale,
            (y1 + m - origin[1]) / scale,
        )
        paper = np.asarray(grey.crop(box)).copy()
        ink = paper < rules.ink_level
        ruled = np.flatnonzero(ink.sum(axis=0) >= rules.rule_height * ink.shape[0])
        if len(ruled):  # the frame of the sheet: the number is right of it, the binding field left
            paper[:, : ruled[-1] + 1] = WHITE
            ink[:, : ruled[-1] + 1] = False
        width = ink.shape[1] - (ruled[-1] + 1 if len(ruled) else 0)
        across = ink.sum(axis=1) >= rules.rule_height * width  # a ruled line of a cell of the frame
        paper[across], ink[across] = WHITE, False
        rows, cols = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
        if not len(rows) or (rows[-1] - rows[0] + 1) * scale < rules.number_height * height:
            continue
        pad = m / scale
        digit = (cols[0] - pad, rows[0] - pad, cols[-1] + 1 + pad, rows[-1] + 1 + pad)
        probs = reader.probabilities(Image.fromarray(paper).crop(digit), settings.models.ocr.ppocr.height)
        chars = ppocr.decode(probs, reader.alphabet, limit)
        text = "".join(c.text for c in chars).strip()
        if not _NUMBER.fullmatch(text):
            continue
        x, y = origin[0] + round(box[0]) * scale, origin[1] + round(box[1]) * scale
        bbox = (x + cols[0] * scale, y + rows[0] * scale, x + (cols[-1] + 1) * scale, y + (rows[-1] + 1) * scale)
        confidence = round(sum(c.probability for c in chars) / len(chars), 2)
        engine = (reader.name, reader.version)
        words = [Word(text, bbox, engine)]
        found.append(Line(text, bbox, bbox[3] - bbox[1], words=words, confidence=confidence, engine=engine))
    return [n for n in found if any(o is not n and abs(o.cx - n.cx) <= n.bbox[3] - n.bbox[1] for o in found)]


_NUMBER = re.compile(r"\d{1,2}[.)]?")
