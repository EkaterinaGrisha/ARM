"""Letters of the GOST type that OCR reads one for the other corrected by a lexicon of Russian word forms (ADR-0037).

The type of GOST 2.304 draws «б» and «д», «у» and «ц», «т» and «п» alike, and both letters of a pair are letters, so
no rule of characters tells them apart: «Шерохобатость», «цлучшение», «необрадотанных». A word of a value read by OCR
that the lexicon lacks becomes the one word of it that the pairs ``lettering_pairs`` turn it into, changing
``max_changes`` letters at most; with two such words it stays. Only a word of ``min_length`` letters or more is
corrected, written in lower case or with a capital first, and standing apart from digits and points: an abbreviation
«дет.», a code «ГОСТа», a grade «БрО5Ц5С5» or a coating «Хим.Фос.прм» is not in the lexicon either. A word starting
with ``lexicon_stems`` is a word of drawings the dictionary lacks, «Бобышка».

The lexicon is the word forms of the Hunspell dictionary that ``scripts/fetch_lexicon.py`` puts in ``models/lexicon``,
in an SQLite table read in place: the processes of a job share it through the page cache. Without the file
:func:`lexicon` gives None and the values stay as read.
"""

from __future__ import annotations

import functools
import hashlib
import itertools
import logging
import re
import sqlite3
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from kdcheck.config import Settings, models_dir

log = logging.getLogger(__name__)

WORD = re.compile(r"[А-Яа-яЁё]+")
LATIN = re.compile(r"[A-Za-z]+")
HASH_DIGITS = 12  # of the SHA-256 of the table in the report


@dataclass(eq=False)
class Lexicon:
    """Word forms in an SQLite table, looked up by one connection under a lock: documents may be read in threads."""

    path: Path
    name: str
    version: str
    stems: tuple[str, ...] = ()
    _db: sqlite3.Connection = field(init=False, repr=False)
    _lock: threading.Lock = field(init=False, repr=False, default_factory=threading.Lock)
    _known: dict[str, bool] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)

    def knows(self, word: str) -> bool:
        with self._lock:
            if word not in self._known:
                self._known[word] = word.lower().startswith(self.stems) or any(
                    self._db.execute("SELECT 1 FROM words WHERE w = ?", (w,)).fetchone() for w in {word, word.lower()}
                )
            return self._known[word]


def correct(
    text: str,
    lexicon: Lexicon,
    pairs: Iterable[str],
    min_length: int,
    max_changes: int,
    terms: tuple[str, ...] = (),
) -> str:
    """``text`` with each word the lexicon lacks replaced by the one word its letters of ``pairs`` turn it into. With
    ``terms``, stems of words of drawings, a word of the lexicon that is no term is replaced too, by the one term its
    letters turn it into: OCR makes «Труба» a word, «Труда», and «Сталь» one, «Столь»."""
    partners: dict[str, str] = {}
    for pair in pairs:
        a, b = pair[0], pair[1]
        partners[a] = partners.get(a, "") + b
        partners[b] = partners.get(b, "") + a

    def one(m: re.Match[str]) -> str:
        word, a, b = m.group(0), m.start(), m.end()
        if (a and (text[a - 1].isdigit() or text[a - 1] == ".")) or text[b : b + 1].isdigit():
            return word
        if text[b : b + 1] == "." and text[b + 1 : b + 2].isalpha():
            return word
        return _word(word, lexicon, tuple(sorted(partners.items())), min_length, max_changes, terms)

    return WORD.sub(one, text)


def latin_words(
    text: str,
    lexicon: Lexicon,
    lookalikes: Mapping[str, str],
    pairs: Iterable[str],
    min_length: int,
    max_changes: int,
) -> str:
    """``text`` with each word of Latin letters only that reads as a word of the lexicon through ``lookalikes`` and the
    pairs written in Cyrillic: the slanted «т» of the GOST type is read «m», «Pomop» → «Ротор». A word with a letter
    of no lookalike, «LOCTITE», a short one, «HRC», or one next to a digit stays."""
    pairs = tuple(pairs)

    def one(m: re.Match[str]) -> str:
        word, a, b = m.group(0), m.start(), m.end()
        if len(word) < min_length or (a and text[a - 1].isdigit()) or text[b : b + 1].isdigit():
            return word
        if any(ch not in lookalikes for ch in word):
            return word
        cyrillic = correct("".join(lookalikes[ch] for ch in word), lexicon, pairs, min_length, max_changes)
        return cyrillic if lexicon.knows(cyrillic) else word

    return LATIN.sub(one, text)


@functools.cache  # each job is a process of its own (ADR-0006): the cache ends with it
def _word(
    word: str,
    lexicon: Lexicon,
    partners: tuple[tuple[str, str], ...],
    min_length: int,
    max_changes: int,
    terms: tuple[str, ...] = (),
) -> str:
    """The one word of the lexicon ``word`` turns into by the fewest changes of ``partners``, or ``word``; for a word
    of the lexicon, the one term of ``terms`` it turns into, or ``word``."""
    capital = word[:1].isupper() and word[1:].islower()
    if len(word) < min_length or not (word.islower() or capital):
        return word
    known = lexicon.knows(word)
    if known and (not terms or word.lower().startswith(terms)):
        return word
    swaps = dict(partners)
    low = word.lower()
    spots = [i for i, ch in enumerate(low) if ch in swaps]
    for k in range(1, max_changes + 1):
        found = set()
        for places in itertools.combinations(spots, k):
            for letters in itertools.product(*(swaps[low[i]] for i in places)):
                chars = list(low)
                for i, ch in zip(places, letters, strict=True):
                    chars[i] = ch
                candidate = "".join(chars)
                candidate = candidate[:1].upper() + candidate[1:] if capital else candidate
                if (not known or candidate.lower().startswith(terms)) and lexicon.knows(candidate):
                    found.add(candidate)
        if found:
            return found.pop() if len(found) == 1 else word
    return word


def lexicon(settings: Settings) -> Lexicon | None:
    """The lexicon of the settings from ``models_dir()/lexicon``; None, with a warning once, without its file."""
    return _load(str(models_dir() / "lexicon"), settings.models.ocr.lexicon.model, settings.dictionaries.lexicon_stems)


@functools.cache
def _load(folder: str, model: str, stems: tuple[str, ...]) -> Lexicon | None:
    table = Path(folder) / f"{model}.sqlite"
    if not table.is_file():
        log.warning("Нет словаря %s в %s (scripts/fetch_lexicon.py): буквы шрифта ГОСТ не исправляются", model, folder)
        return None
    digest = hashlib.sha256(table.read_bytes()).hexdigest()
    return Lexicon(table, f"hunspell {model}", f"sqlite sha256:{digest[:HASH_DIGITS]}", stems)
