"""Lines of a drawing outside its title block finished by PP-OCRv5 (ADR-0030, ADR-0036).

The lines of a page image are found and read by PP-OCRv5 (:mod:`kdcheck.ocr.page`), or by Tesseract without its files.
A line Tesseract read is read again by PP-OCRv5, and the two readings are weighed: PP-OCRv5 reads the same lines right
far more often, and the two err differently. Tesseract takes the GOST lettering of «в» for «б» and loses letters,
PP-OCRv5 drops a full stop or two dots of «...» and reads «О» inside a word as «0». So the weighed reading is that of
PP-OCRv5 with the signs only Tesseract read. Then, whoever read a line, the rules of the dictionaries: a digit between
Cyrillic letters is its letter, a range read with two dots gets three.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from kdcheck.config import OcrLines, Settings
from kdcheck.ingest.text import Line, Word
from kdcheck.layout.raster import WHITE, Placement
from kdcheck.ocr.lexicon import Lexicon, correct, latin_words, lexicon

if TYPE_CHECKING:
    from kdcheck.ocr.ppocr import Recognizer

CYRILLIC = re.compile(r"[А-Яа-яЁё]")
ITEM_NUMBER = re.compile(r"^\s*\d{1,2}\s?[.)]\s")  # «3. », the start of an item of technical requirements
# the start of an item whose number OCR read as a letter or lost, «В. Острые», «. Покрытие»: a capital follows
WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+")
NUMBER_GOES_ON = re.compile(r"\d|[.,]\d")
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
    """``text`` with a digit of ``lookalikes`` between two Cyrillic letters, or starting a word before two, read as its
    letter, in the case of the letter after it: «Г0СТ» → «ГОСТ», «Б0лт» → «Болт», «0бщие» → «общие»."""
    chars = list(text)
    for i in range(len(chars) - 1):
        letter = lookalikes.get(chars[i])
        after = chars[i + 1]
        if not letter or not CYRILLIC.match(after):
            continue
        if (i and CYRILLIC.match(chars[i - 1])) or (
            (not i or not chars[i - 1].isalnum()) and i + 2 < len(chars) and CYRILLIC.match(chars[i + 2])
        ):
            chars[i] = letter.lower() if after.islower() else letter.upper()
    return "".join(chars)


def cyrillic_words(text: str, latin: Mapping[str, str], lettering: Mapping[str, str]) -> str:
    """``text`` with the Latin letters of a word with a Cyrillic letter read as their Cyrillic lookalikes of ``latin``,
    or of ``lettering``, those of the GOST type: «doпуски» → «допуски», «nоверхности» → «поверхности». A word of Latin
    letters, «HRC», stays, and so does a word with a Latin letter of no lookalike, «Rа»."""

    def fix(m: re.Match[str]) -> str:
        word = m.group(0)
        foreign = [ch for ch in word if ch.isascii()]
        if not foreign or len(foreign) == len(word) or any(ch not in latin and ch not in lettering for ch in foreign):
            return word
        return "".join(latin.get(ch) or lettering.get(ch) or ch if ch.isascii() else ch for ch in word)

    return WORD.sub(fix, text)


def digits_for_letters(text: str, digits: Mapping[str, str], latin: Mapping[str, str]) -> str:
    """``text`` with a letter of ``digits`` read as its digit where a number goes on after it, a digit or a decimal
    sign and a digit, and no Cyrillic letter stands before it: «R0,5» read «RО,5», «0,04» read «О,04», «30893» read
    «З0893». A Latin letter is first taken for its Cyrillic lookalike of ``latin``. «ГОСТ» and «Ст3сп» stay."""
    chars = list(text)
    for i in reversed(range(len(chars))):
        letter = latin.get(chars[i], chars[i])
        digit = digits.get(letter) or digits.get(letter.upper())
        if digit is None or (i and CYRILLIC.match(chars[i - 1])):
            continue
        if NUMBER_GOES_ON.match("".join(chars[i + 1 : i + 3])):
            chars[i] = digit
    return "".join(chars)


def code_digits(text: str, patterns: Iterable[str], digits: Mapping[str, str]) -> str:
    """``text`` with the letters of ``digits`` read as their digits in the group «digits» of each code of
    ``patterns``: «Цбхр» → «Ц6хр», «ФЛ-ОЗК» → «ФЛ-03К»."""
    table = str.maketrans(dict(digits))

    def fix(m: re.Match[str]) -> str:
        a, b = m.start("digits") - m.start(), m.end("digits") - m.start()
        return m.group(0)[:a] + m.group("digits").translate(table) + m.group(0)[b:]

    for pattern in patterns:
        text = re.sub(pattern, fix, text)
    return text


def document_code(text: str, codes: Sequence[str], lookalikes: Mapping[str, str]) -> str:
    """A designation ending with a document code read with a lookalike, «АБВГ.110.00 С5», with the code: the one of
    ``codes`` that ``lookalikes`` make of it, after a space. A code, or a number of a designation, stays."""
    m = re.search(r"(?<=[\d.])\s?([А-ЯЁ][А-ЯЁ0-9]{1,2})$", text)
    if m is None or m.group(1) in codes:
        return text
    token = m.group(1)
    found = {
        c
        for c in codes
        if len(c) == len(token) and all(a == b or lookalikes.get(a) == b for a, b in zip(token, c, strict=True))
    }
    return f"{text[: m.start()]} {found.pop()}" if len(found) == 1 else text


def finish(text: str, settings: Settings, vocabulary: Lexicon | None) -> str:
    """``text`` of a line outside the title block with the rules of the dictionaries: lookalikes of letters and digits
    in their places, a range with three dots, a half grade with its sign, and letters of the GOST type corrected by
    the ``vocabulary`` when there is one (ADR-0037)."""
    words = settings.dictionaries
    text = cyrillic_words(letters_for_digits(text, words.letter_lookalikes), words.latin_lookalikes, words.lettering)
    text = digits_for_letters(text, words.digit_lookalikes, words.latin_lookalikes)
    text = code_digits(text, words.code_digits, words.digit_lookalikes)
    text = re.sub(words.half_grade, "±IT", re.sub(words.range_dots, "...", text))
    if vocabulary is None:
        return text
    rules, lookalikes = settings.models.ocr.lexicon, {**words.lettering, **words.latin_lookalikes}
    text = latin_words(text, vocabulary, lookalikes, words.lettering_pairs, rules.min_length, rules.max_changes)
    return correct(text, vocabulary, words.lettering_pairs, rules.min_length, rules.max_changes)


def reread(
    lines: list[Line],
    image: Image.Image,
    scale: float,
    origin: tuple[float, float],
    block: Placement,
    settings: Settings,
) -> list[Line]:
    """``lines`` of a page image with those outside the title block at ``block`` finished: read again by PP-OCRv5 and
    weighed when Tesseract read them, a note read from its start, the rules of the dictionaries applied; page =
    ``origin`` + pixels × ``scale``. As they were without the files of the recognizer. A line keeps its words: their
    boxes place labels of the form, and its text is what the extractors read."""
    from kdcheck.ocr import ppocr

    rules = settings.models.ocr
    reader = ppocr.recognizer(rules.ppocr)
    if reader is None:
        return lines
    words = settings.dictionaries
    vocabulary = lexicon(settings)
    note = re.compile(words.note_words)
    grey = image.convert("L")
    engine = (reader.name, reader.version)
    limit = ppocr.allowed(reader.alphabet, rules.ppocr.page_characters, tuple(rules.ppocr.page_lookalikes.items()))
    out = []
    widened = []  # the boxes notes were read from, left of their lines
    for ln in lines:
        if ln.vertical or (ln.cx >= block.x0 and ln.cy >= block.y0):
            out.append(ln)
            continue
        x0, y0, x1, y1 = ln.bbox
        if note.search(ln.text):
            x0 = note_start(grey, ln, scale, origin, rules.lines)
        text, confidence = ln.text, ln.confidence
        if ln.engine != engine or x0 < ln.bbox[0]:
            m = rules.lines.margin * (y1 - y0)
            crop = grey.crop(
                (
                    (x0 - m - origin[0]) / scale,
                    (y0 - m - origin[1]) / scale,
                    (x1 + m - origin[0]) / scale,
                    (y1 + m - origin[1]) / scale,
                )
            )
            chars = ppocr.decode(reader.probabilities(crop, rules.ppocr.height), reader.alphabet, limit)
            read = "".join(c.text for c in chars).strip()
            if not read:
                out.append(ln)
                continue
            text = read if ln.engine == engine else weigh(ln.text, read)
            confidence = round(sum(c.probability for c in chars) / len(chars), 2)
            if x0 < ln.bbox[0]:
                widened.append((x0, y0, ln.bbox[0], y1))
        text = finish(text, settings, vocabulary)
        out.append(dataclasses.replace(ln, bbox=(x0, y0, x1, y1), text=text, confidence=confidence, engine=engine))
    out = [ln for ln in out if not any(_inside(ln.bbox, box) for box in widened)]
    out = fractions(out, words.numerator, words.fraction_rest, rules.lines.fraction_reach)
    return item_numbers(out, grey, scale, origin, block, settings, reader)


def fractions(lines: list[Line], numerator: str, rest: str, reach: float) -> list[Line]:
    """``lines`` with «±IT14/2» written in two storeys put back together. The detector takes the numerator «IT14», a
    line above its denominator, for a line of its own or for the end of the short line above, «*Размеры для справок.
    IT14», and leaves «± 2.» on its line. A numerator word standing within ``reach`` line heights above the last word
    of a line ending so goes back into it; a line left empty goes."""
    top, end = re.compile(numerator), re.compile(rest)
    out = list(lines)
    for i, low in enumerate(out):
        found = end.search(low.text) if not low.vertical and low.words else None
        if found is None:
            continue
        h, last = low.bbox[3] - low.bbox[1], max(low.words, key=lambda w: w.bbox[2])
        above = [
            (j, w, m)
            for j, up in enumerate(out)
            if j != i and not up.vertical
            for w in up.words
            if (m := top.fullmatch(w.text.strip()))
            and abs(w.cx - last.cx) <= reach * h
            and low.bbox[1] - reach * h <= w.cy <= low.bbox[1] + h / 2
        ]
        if not above:
            continue
        j, word, m = min(above, key=lambda a: abs(a[1].cx - last.cx))
        up = out[j]
        at = up.text.rfind(word.text.strip())
        text = (up.text[:at] + up.text[at + len(word.text.strip()) :]).strip() if at >= 0 else up.text
        out[j] = dataclasses.replace(up, text=text, words=[w for w in up.words if w is not word])
        out[i] = dataclasses.replace(low, text=f"{low.text[: found.start()].rstrip()} ±IT{m.group(1)}/2{found['tail']}")
    return [ln for ln in out if ln.text]


def _inside(bbox: tuple[float, float, float, float], box: tuple[float, float, float, float]) -> bool:
    """Whether a line at ``bbox`` lies within ``box`` along it, and across it by half its height at least: the
    designation of a note read apart from it."""
    across = min(bbox[3], box[3]) - max(bbox[1], box[1])
    return box[0] <= bbox[0] and bbox[2] <= box[2] and across > (bbox[3] - bbox[1]) / 2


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
    """``lines`` with the numbers of items of technical requirements read as digits. Left of each line above the title
    block at ``block`` and within the width of the requirements a number is looked for: a short mark that starts the
    line, «В.» or «_» before a capital, a mark that is a line of its own within ``number_gap`` heights of the line, or,
    where no line was read there, ink of a digit's height. PP-OCRv5 reads it as digits, and «3.» or «3» read so is a
    number when another one stands in the same column: GOST 2.316 numbers the items only when there are two of them or
    more, and a stroke of the field read as «1» stands alone. A number in a column of its own is a line of its own, as
    a text layer gives it (``tech_requirements.column_numbers``); the detector finds it apart from its text, and
    Tesseract does not find it at all."""
    tt, gap = settings.forms.tech_requirements, settings.forms.tech_requirements.number_gap
    region = [
        ln
        for ln in lines
        if not ln.vertical
        and ln.cy < block.y0
        and block.x0 + (tt.left - tt.left_reach) * block.s <= ln.bbox[0]
        and ln.cx <= block.x0 + tt.right * block.s
    ]
    found: list[tuple[Line, Line]] = []  # a number read, and the line whose mark it replaces or which it precedes
    witnesses: list[Line] = []  # numbers read right
    for ln in region:
        x0, y0, x1, y1 = ln.bbox
        if ITEM_NUMBER.match(ln.text) or _NUMBER.fullmatch(ln.text.strip()):
            witnesses.append(ln)
            continue
        if len(ln.words) > 1 and _MARK.fullmatch(ln.words[0].text) and ln.words[1].text[:1].isupper():
            first = ln.words[0].bbox  # with paper left of it: a stroke across the whole cut is a ruled line
            if number := _read_number(grey, (first[0] - (y1 - y0), y0, first[2], y1), scale, origin, settings, reader):
                found.append((number, ln))
            continue
        if _MARK.fullmatch(ln.text.strip()):
            text = min(
                (
                    o
                    for o in region
                    if o is not ln
                    and x0 < o.bbox[0] <= x1 + gap * (o.bbox[3] - o.bbox[1])
                    and min(o.bbox[3], y1) > max(o.bbox[1], y0)
                ),
                key=lambda o: o.bbox[0],
                default=None,
            )
            if text is not None:
                area = (x0 - (text.bbox[3] - text.bbox[1]), text.bbox[1], x1, text.bbox[3])
                if number := _read_number(grey, area, scale, origin, settings, reader):
                    found.append((number, ln))
            continue
        if MISREAD_NUMBER.match(ln.text):
            continue
        left = x0 - gap * (y1 - y0)
        if any(
            o is not ln and o.bbox[0] < x0 and o.bbox[2] > left and min(o.bbox[3], y1) > max(o.bbox[1], y0)
            for o in region
        ):
            continue
        if number := _read_number(grey, (left, y0, x0, y1), scale, origin, settings, reader):
            found.append((number, ln))
    numbers = [n for n, _ in found]
    kept = {
        id(ln): n
        for n, ln in found
        if any(o is not n and abs(o.cx - n.cx) <= n.bbox[3] - n.bbox[1] for o in numbers + witnesses)
    }
    out: list[Line] = []
    for ln in lines:
        number = kept.get(id(ln))
        if number is None:
            out.append(ln)
        elif len(ln.words) > 1 and _MARK.fullmatch(ln.words[0].text) and ln.words[1].text[:1].isupper():
            digits = number.text if number.text[-1] in ".)" else number.text + "."  # «3» of «3. Покрытие»
            words = [dataclasses.replace(number.words[0], text=digits, bbox=ln.words[0].bbox), *ln.words[1:]]
            out.append(dataclasses.replace(ln, text=" ".join(w.text for w in words), words=words))
        elif _MARK.fullmatch(ln.text.strip()):
            out.append(number)
        else:
            out += [ln, number]
    return out


def _read_number(
    grey: Image.Image,
    area: tuple[float, float, float, float],
    scale: float,
    origin: tuple[float, float],
    settings: Settings,
    reader: Recognizer,
) -> Line | None:
    """The number of an item, «3.» or «3», read by PP-OCRv5 as digits from the ink in ``area`` of the page, with
    the frame of the sheet and the ruled lines across it wiped; None for another reading or ink lower than a digit."""
    from kdcheck.ocr import ppocr

    rules = settings.models.ocr.lines
    x0, y0, x1, y1 = area
    height = y1 - y0
    m = rules.margin * height
    box = (
        (x0 - origin[0]) / scale,
        (y0 - m - origin[1]) / scale,
        (x1 - origin[0]) / scale,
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
        return None
    pad = m / scale
    digit = (cols[0] - pad, rows[0] - pad, cols[-1] + 1 + pad, rows[-1] + 1 + pad)
    probs = reader.probabilities(Image.fromarray(paper).crop(digit), settings.models.ocr.ppocr.height)
    chars = ppocr.decode(probs, reader.alphabet, ppocr.allowed(reader.alphabet, "0123456789.)", ()))
    text = "".join(c.text for c in chars).strip()
    if not _NUMBER.fullmatch(text):
        return None
    x, y = origin[0] + round(box[0]) * scale, origin[1] + round(box[1]) * scale
    bbox = (x + cols[0] * scale, y + rows[0] * scale, x + (cols[-1] + 1) * scale, y + (rows[-1] + 1) * scale)
    confidence = round(sum(c.probability for c in chars) / len(chars), 2)
    engine = (reader.name, reader.version)
    return Line(text, bbox, bbox[3] - bbox[1], words=[Word(text, bbox, engine)], confidence=confidence, engine=engine)


# a number of an item read as letters or signs: «В.», «_», «B.I»
_MARK = re.compile(r"[\dIl|!ВBЗбОOсc_.,:)]{1,4}")


_NUMBER = re.compile(r"\d{1,2}[.)]?")
