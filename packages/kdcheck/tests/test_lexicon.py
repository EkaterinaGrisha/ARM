"""Letters of the GOST type corrected by a lexicon of word forms (ADR-0037), and the word forms unfolded from the
suffix rules of a Hunspell dictionary."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest
from kdcheck.config import load_settings
from kdcheck.ocr import lexicon

SETTINGS = load_settings(use_ocr=True)
PAIRS = SETTINGS.dictionaries.lettering_pairs
SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "fetch_lexicon.py"


@pytest.fixture
def words(tmp_path: Path) -> lexicon.Lexicon:
    table = tmp_path / "ru.sqlite"
    db = sqlite3.connect(table)
    db.execute("CREATE TABLE words (w TEXT PRIMARY KEY) WITHOUT ROWID")
    forms = ("улучшение", "необработанных", "поверхности", "шероховатость", "кронштейн", "батка", "вапка", "ротор")
    forms += ("труба", "труда", "сталь", "столь", "лист", "охрана")
    db.executemany("INSERT INTO words VALUES (?)", ((w,) for w in forms))
    db.commit()
    db.close()
    return lexicon.Lexicon(table, "test", "1", ("бобышк",))


def fix(text: str, words: lexicon.Lexicon) -> str:
    return lexicon.correct(text, words, PAIRS, min_length=4, max_changes=2)


def test_a_word_the_lexicon_lacks_becomes_the_one_word_its_letters_turn_into(words):
    assert fix("Термообработка — цлучшение, 241...285 HB.", words) == "Термообработка — улучшение, 241...285 HB."
    assert fix("Покрытие необрадотанных поберхности", words) == "Покрытие необработанных поверхности"


def test_a_capital_stays_a_capital(words):
    assert fix("Шерохобатость", words) == "Шероховатость"


def test_a_word_of_the_lexicon_or_of_its_stems_stays(words):
    assert fix("Кронштейн Бобышка", words) == "Кронштейн Бобышка"


def test_a_word_that_turns_into_two_words_stays(words):
    """«бапка» gives «батка» by т–п and «вапка» by б–в: no reading is surer than the other."""
    assert fix("бапка", words) == "бапка"


def test_codes_abbreviations_and_short_words_stay(words):
    for text in ("Хим.Фос.прм", "Бронза БрО5Ц5С5", "по дет.", "ГОСТа", "Ц6хр", "оси"):
        assert fix(text, words) == text


def test_a_word_of_latin_lookalikes_that_reads_as_a_russian_word_is_written_in_cyrillic(words):
    words_of = SETTINGS.dictionaries
    lookalikes = {**words_of.lettering, **words_of.latin_lookalikes}
    fix = lambda text: lexicon.latin_words(text, words, lookalikes, PAIRS, min_length=4, max_changes=2)  # noqa: E731
    assert fix("Pomop") == "Ротор"  # the slanted «т» read «m», turned back by the pair т–м
    for text in ("LOCTITE 243", "HRC 40", "TOPO", "Ra 1,6", "M8x20"):
        assert fix(text) == text


def test_in_a_cell_a_word_of_the_lexicon_that_turns_into_a_term_of_drawings_is_the_term(words):
    terms = SETTINGS.dictionaries.drawing_terms
    fix = lambda text: lexicon.correct(text, words, PAIRS, min_length=4, max_changes=2, terms=terms)  # noqa: E731
    assert fix("Труда 60х80х5") == "Труба 60х80х5"
    assert fix("Столь 40 ГОСТ 1050-2013") == "Сталь 40 ГОСТ 1050-2013"
    assert fix("Луст Б-ПН-О-3,0") == "Лист Б-ПН-О-3,0"  # no word, the pair и–у
    assert fix("Охрана") == "Охрана"  # a word of the lexicon no pair turns into a term
    assert lexicon.correct("охрана труда", words, PAIRS, min_length=4, max_changes=2) == "охрана труда"  # no terms


def test_without_its_file_there_is_no_lexicon(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ARM_MODELS_DIR", str(tmp_path))
    assert lexicon.lexicon(SETTINGS) is None
    assert "fetch_lexicon" in caplog.text


def test_word_forms_are_unfolded_by_the_suffix_rules_of_their_flags():
    spec = importlib.util.spec_from_file_location("fetch_lexicon", SCRIPT)
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    aff = "SET UTF-8\nSFX A Y 2\nSFX A а ы [^к]а\nSFX A а и ка\nSFX B Y 1\nSFX B 0 ов [^а]\n"
    dic = "3\nвтулка/A\nшайба/A\nвал/B\n"
    assert script.unfold(dic, aff) == {"втулка", "втулки", "шайба", "шайбы", "вал", "валов"}
