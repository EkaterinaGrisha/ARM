"""Words and lines of page text with coordinates, shared by the PDF text layer and OCR."""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

BBox = tuple[float, float, float, float]
Engine = tuple[str, str]  # the name and version of what read a word or a line, when not what read its page


def no_surrogates(text: str) -> str:
    """``text`` with each lone surrogate as U+FFFD: a broken ToUnicode map can give one, and UTF-8 cannot hold it."""
    return "".join("\ufffd" if unicodedata.category(ch) == "Cs" else ch for ch in text)


@dataclass
class Word:
    text: str
    bbox: BBox
    engine: Engine | None = None

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


@dataclass
class Line:
    text: str
    bbox: BBox
    size: float
    vertical: bool = False
    words: list[Word] = field(default_factory=list)
    confidence: float | None = None  # OCR confidence 0..1; None for the text layer
    engine: Engine | None = None

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


def misencoded_fonts(chars: Iterable[tuple[str, str]], min_letters: int) -> set[str]:
    """The fonts of (text, font) pairs that give Cyrillic as cp1251 bytes read as Latin-1, «Ðàçìåð» for «Размер».

    A simple font without a map to Unicode gives the codes of its glyphs, and a CAD font that keeps Cyrillic in cp1251
    then reads as Latin-1 letters. It gives more of them than ASCII letters, and at least ``min_letters``. «×», «÷» and
    the diameter «Ø», «ø» are signs of a Latin font too and do not count: a font of dimensions gives «Ø90H8»."""
    latin1: Counter[str] = Counter()
    ascii_letters: Counter[str] = Counter()
    for text, font in chars:
        for ch in text:
            if "\xc0" <= ch <= "\xff" and ch not in "×÷Øø":
                latin1[font] += 1
            elif ch.isascii() and ch.isalpha():
                ascii_letters[font] += 1
    return {font for font, n in latin1.items() if n >= min_letters and n > ascii_letters[font]}


def from_cp1251(text: str) -> str:
    """``text`` of a misencoded font: each character U+0080–U+00FF read as the cp1251 byte of its code."""
    return "".join(bytes([ord(ch)]).decode("cp1251", errors="replace") if "\x80" <= ch <= "\xff" else ch for ch in text)


def lines_confidence(lines: Iterable[Line]) -> float | None:
    """Lowest OCR confidence among the lines; None for the text layer."""
    values = [ln.confidence for ln in lines if ln.confidence is not None]
    return round(min(values), 2) if values else None


def split_wide_lines(lines: list[Line], gap: float) -> list[Line]:
    """Split a line at gaps wider than ``gap`` font sizes: these are neighbouring table cells, not one phrase."""
    result: list[Line] = []
    for ln in lines:
        if ln.vertical or len(ln.words) < 2:
            result.append(ln)
            continue
        words = sorted(ln.words, key=lambda w: w.bbox[0])
        groups = [[words[0]]]
        for w in words[1:]:
            if w.bbox[0] - groups[-1][-1].bbox[2] > ln.size * gap:
                groups.append([w])
            else:
                groups[-1].append(w)
        if len(groups) == 1:
            result.append(ln)
            continue
        for g in groups:
            bbox = (g[0].bbox[0], min(w.bbox[1] for w in g), g[-1].bbox[2], max(w.bbox[3] for w in g))
            result.append(
                Line(
                    text=" ".join(w.text for w in g),
                    bbox=bbox,
                    size=ln.size,
                    words=g,
                    confidence=ln.confidence,
                    engine=ln.engine,
                )
            )
    return result
