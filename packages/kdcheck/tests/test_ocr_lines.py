"""Lines of a drawing finished by PP-OCRv5: read again and weighed when Tesseract read them (ADR-0030), kept when
PP-OCRv5 found and read them (ADR-0036)."""

import json
import re
from pathlib import Path

import numpy as np
import pytest
from kdcheck.config import Settings, load_settings
from kdcheck.extract import title_block
from kdcheck.ingest.document import load_document, page_raster
from kdcheck.ingest.pdf import get_backend
from kdcheck.ingest.text import Line, Word
from kdcheck.layout.raster import Placement
from kdcheck.normalize.designations import Designations
from kdcheck.ocr import lines, ppocr, tesseract
from PIL import Image, ImageDraw

SETTINGS = load_settings(use_ocr=True)


def by(engine: str) -> Settings:
    """The settings with the page images read by ``engine``."""
    ocr = SETTINGS.models.ocr.model_copy(update={"engine": engine})
    return SETTINGS.model_copy(update={"models": SETTINGS.models.model_copy(update={"ocr": ocr})})


KIT = Path(__file__).resolve().parents[3] / "samples" / "demo_kit"
TRUTH = json.loads((KIT.parent / "demo_kit_truth.json").read_text(encoding="utf-8"))["documents"]
SCANS = sorted(p for p, t in TRUTH.items() if t.get("origin") == "scan" and t.get("requirements"))


def test_the_weighed_reading_takes_the_signs_only_tesseract_read():
    assert lines.weigh("Закалить 45...50 HRC.", "Закалить 45.50 HRC") == "Закалить 45...50 HRC."


def test_the_weighed_reading_takes_no_letter_only_tesseract_read():
    assert lines.weigh("Острые кромки притупить", "Острые кромк притупить") == "Острые кромк притупить"
    assert lines.weigh("Размеры для спрабок", "Размеры для справок") == "Размеры для справок"


def test_the_number_of_an_item_comes_from_tesseract_when_ppocr_reads_it_as_a_letter():
    assert lines.weigh("3. Маркиробать обозначение", "В. Маркировать обозначение") == "3. Маркировать обозначение"
    assert lines.weigh("3. Маркиробать", "3. Маркировать") == "3. Маркировать"
    assert lines.weigh("Маркиробать обозначение", "В. Маркировать обозначение") == "В. Маркировать обозначение"


def test_a_digit_between_cyrillic_letters_is_its_letter():
    twins = SETTINGS.dictionaries.letter_lookalikes
    assert lines.letters_for_digits("Подшипник 205 Г0СТ 8338-75", twins) == "Подшипник 205 ГОСТ 8338-75"
    assert lines.letters_for_digits("Б0лт", twins) == "Болт"


def test_a_latin_letter_of_the_gost_type_inside_a_russian_word_is_its_cyrillic_letter():
    words = SETTINGS.dictionaries
    fix = lambda text: lines.cyrillic_words(text, words.latin_lookalikes, words.lettering)  # noqa: E731
    assert fix("Шайба 8 65Г FОСТ 6402-70") == "Шайба 8 65Г ГОСТ 6402-70"
    assert fix("Рyкав в сдоpe") == "Рукав в сдоре"
    assert fix("F 402, HRC 40") == "F 402, HRC 40"


def test_a_digit_of_a_grade_or_beside_a_digit_stays():
    twins = SETTINGS.dictionaries.letter_lookalikes
    for text in ("Ст3сп ГОСТ 380-2005", "12Х18Н10Т", "Болт М12х40", "АД0"):
        assert lines.letters_for_digits(text, twins) == text


def _line(text: str, words: list[tuple[str, float, float]], top: float) -> Line:
    """A line of ``words`` (text, left, right) whose box spans ``top`` to ``top`` + 4."""
    return Line(
        text=text,
        bbox=(words[0][1], top, words[-1][2], top + 4),
        size=3.5,
        words=[Word(text=t, bbox=(a, top, b, top + 4)) for t, a, b in words],
    )


def _fractions(found: list[Line]) -> list[str]:
    words = SETTINGS.dictionaries
    return [ln.text for ln in lines.fractions(found, words.numerator, words.fraction_rest, 2)]


def test_the_numerator_of_a_half_grade_in_two_storeys_goes_back_to_its_fraction():
    above = _line("2. *Размеры для справок. IT14", [("2.", 10, 14), ("*Размеры", 16, 40), ("IT14", 101, 109)], 100)
    below = _line("3. Общие допуски: H14, h14, ± 2.", [("3.", 10, 14), ("Общие", 16, 30), ("2.", 102, 108)], 104.5)
    assert _fractions([above, below]) == ["2. *Размеры для справок.", "3. Общие допуски: H14, h14, ±IT14/2."]
    alone = _line("/T12", [("/T12", 60, 68)], 96)
    rest = _line("валов h12, остальных +-", [("валов", 10, 20), ("+-", 62, 66)], 100)
    assert _fractions([alone, rest]) == ["валов h12, остальных ±IT12/2"]


def test_a_numerator_far_from_the_rest_of_a_fraction_stays():
    above = _line("2. *Размеры для справок. IT14", [("2.", 10, 14), ("IT14", 30, 38)], 100)
    below = _line("3. Общие допуски: H14, h14, ± 2.", [("3.", 10, 14), ("2.", 102, 108)], 104.5)
    lonely = _line("3. Общие допуски: H14, h14, ± 2.", [("3.", 10, 14), ("2.", 102, 108)], 104.5)
    assert _fractions([above, below]) == [above.text, below.text]
    assert _fractions([lonely]) == [lonely.text]


def test_digits_of_a_plating_and_a_paint_read_as_letters_are_digits():
    words = SETTINGS.dictionaries
    fix = lambda text: lines.code_digits(text, words.code_digits, words.digit_lookalikes)  # noqa: E731
    assert fix("Покрытие: Цбхр.") == "Покрытие: Ц6хр."
    assert fix("Покрытие Цб.хр, Кд9.хр") == "Покрытие Ц6.хр, Кд9.хр"
    assert fix("Грунтовка ФЛ-ОЗК ГОСТ 9109-81") == "Грунтовка ФЛ-03К ГОСТ 9109-81"
    for text in ("Покрытие Хим.Окс.прм", "Обработать по ОСТ 23.2", "Цапфа хромировать", "ГФ-ОБРАЗНЫЙ"):
        assert fix(text) == text


def test_a_document_code_read_with_a_lookalike_is_the_code():
    words = SETTINGS.dictionaries
    fix = lambda text: lines.document_code(text, words.document_codes, words.code_lookalikes)  # noqa: E731
    assert fix("АБВГ.110.00 С5") == "АБВГ.110.00 СБ"
    assert fix("АБВГ.120.00СВ") == "АБВГ.120.00 СБ"
    for text in ("АБВГ.120.00 ВО", "АБВГ.715211.005", "АБВГ.02.131-10", "ФН-2 (24В)"):
        assert fix(text) == text


def test_a_mark_left_of_a_name_goes():
    eskd = Designations(SETTINGS.dictionaries)
    for text in ("D Втулка", "п Втулка", '" Втулка'):
        assert title_block.cell_value("name", text, eskd) == "Втулка"
    for text in ("Втулка распорная", "В сборе", "Кожух с уплотнителем"):
        assert title_block.cell_value("name", text, eskd) == text


def test_a_range_read_with_two_dots_gets_three_and_a_number_of_a_standard_keeps_its_dot():
    dots = SETTINGS.dictionaries.range_dots
    assert re.sub(dots, "...", "Закалить 45..50 HRC, h 2…3 мм") == "Закалить 45...50 HRC, h 2...3 мм"
    assert re.sub(dots, "...", "Общие допуски по ГОСТ 30893.1, Ra 3,2") == "Общие допуски по ГОСТ 30893.1, Ra 3,2"


def test_without_the_recognizer_the_lines_stay(monkeypatch):
    monkeypatch.setattr(ppocr, "recognizer", lambda rules: None)
    found = [Line(text="1. Размеры для спрабок", bbox=(10, 10, 100, 14), size=4)]
    image = Image.new("L", (200, 200), 255)
    assert lines.reread(found, image, 1.0, (0.0, 0.0), Placement(150, 150, 1.0), SETTINGS) == found


class Digits:
    """A session that spells «7.» along whatever it is given: a number the reader found left of a line."""

    def run(self, output_names, input_feed):
        n = max(4, input_feed["x"].shape[3] // 8)
        probs = np.full((n, 3), 0.01, dtype=np.float32)
        probs[:, 0] = 0.98
        probs[n // 4] = (0.01, 0.98, 0.01)
        probs[3 * n // 4] = (0.01, 0.01, 0.98)
        return [probs[None]]


FAKE = ("fake", "1")  # the lines were read by the recognizer: not read again


def _sheet(*numbers: int) -> tuple[Image.Image, list[Line], Placement]:
    """A page image of 1 px a unit: the frame at x 10, a text line of items at x 100 in rows 40 px apart, and a blot
    of ink at x 70 left of the rows ``numbers``; the title block below row 400."""
    image = Image.new("L", (600, 600), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 0, 12, 599), fill=0)
    found = []
    for row in range(4):
        top = 100 + 40 * row
        found.append(Line(text=f"Текст пункта {row}", bbox=(100, top, 300, top + 20), size=20, engine=FAKE))
        if row in numbers:
            draw.rectangle((70, top + 2, 80, top + 18), fill=0)
    return image, found, Placement(50, 400, 1.0)


def _numbers(image, found, block, monkeypatch) -> list[str]:
    reader = ppocr.Recognizer(Digits(), ("", "7", "."), "fake", "1")
    monkeypatch.setattr(ppocr, "recognizer", lambda rules: reader)
    return [ln.text for ln in lines.reread(found, image, 1.0, (0.0, 0.0), block, SETTINGS) if ln.bbox[0] < 100]


def test_numbers_in_a_column_of_their_own_are_read_left_of_their_lines(monkeypatch):
    """Tesseract does not find a lone «2.» 14 mm left of its text; PP-OCRv5 reads it there, right of the frame."""
    assert _numbers(*_sheet(0, 1, 2), monkeypatch) == ["7.", "7.", "7."]


def test_a_number_alone_in_its_column_is_no_number(monkeypatch):
    """GOST 2.316 numbers items only when there are two or more: a lone stroke of the field read as a digit is none."""
    assert _numbers(*_sheet(1), monkeypatch) == []


def test_a_line_that_starts_with_its_number_is_not_read_left_of(monkeypatch):
    image, found, block = _sheet(0, 1)
    found = [Line(text=f"{i + 1}. {ln.text}", bbox=ln.bbox, size=ln.size) for i, ln in enumerate(found)]
    assert _numbers(image, found, block, monkeypatch) == []


def test_a_number_read_as_a_mark_is_read_again_as_digits(monkeypatch):
    """The detector finds a number apart from its text or with it, and the recognizer reads it «_» or «В.»."""
    image, found, block = _sheet(0, 1)
    mark = Line(text="_", bbox=(70, 102, 80, 118), size=16, words=[Word("_", (70, 102, 80, 118))], engine=FAKE)
    words = [Word("В.", (70, 142, 80, 158)), Word("Текст", (100, 140, 150, 160))]
    found[1] = Line(text="В. Текст", bbox=(70, 140, 300, 160), size=20, words=words, engine=FAKE)
    reader = ppocr.Recognizer(Digits(), ("", "7", "."), "fake", "1")
    monkeypatch.setattr(ppocr, "recognizer", lambda rules: reader)
    texts = [ln.text for ln in lines.reread([*found, mark], image, 1.0, (0.0, 0.0), block, SETTINGS)]
    assert "7. Текст" in texts and "7." in texts
    assert "В. Текст" not in texts and "_" not in texts


def test_a_note_is_read_from_the_ink_left_of_its_line(monkeypatch):
    """Tesseract loses the designation in front of «зеркальное изображение»: the line of a note reaches left over its
    ink through gaps narrower than ``note_gap`` heights, up to the frame; a line of other text keeps its box."""
    image = Image.new("L", (900, 600), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 0, 12, 599), fill=0)  # the frame
    for x0, top in ((30, 100), (200, 100), (240, 100), (240, 200), (16, 300)):
        draw.rectangle((x0, top + 2, x0 + 30, top + 18), fill=0)
    found = [
        Line(text="зеркальное изображение.", bbox=(300, 100, 500, 120), size=20),  # a word far left stays out
        Line(text="Сталь 45", bbox=(300, 200, 400, 220), size=20),
        Line(text="-10 зеркально", bbox=(60, 300, 200, 320), size=20),  # the ink starts right of the frame
    ]
    reader = ppocr.Recognizer(Digits(), ("", "7", "."), "fake", "1")
    monkeypatch.setattr(ppocr, "recognizer", lambda rules: reader)
    got = lines.reread(found, image, 1.0, (0.0, 0.0), Placement(50, 400, 1.0), SETTINGS)
    assert [ln.bbox[0] for ln in got[:3]] == [200, 300, 16]


needs_ocr = pytest.mark.skipif(not tesseract.available(SETTINGS.models.ocr.languages), reason="нужен Tesseract")


@needs_ocr
@pytest.mark.parametrize("path", SCANS)
def test_lines_above_the_title_block_are_read_again_and_those_in_it_stay(ppocr_models, path):
    settings = by("tesseract")
    doc = load_document(KIT / path, KIT, settings)
    page = doc.pages[0]
    assert page.regions is not None
    block = page.regions.block.placement
    reader = ppocr.recognizer(settings.models.ocr.ppocr)
    assert reader is not None
    inside = [ln for ln in page.lines if ln.cx >= block.x0 and ln.cy >= block.y0]
    above = [ln for ln in page.lines if not ln.vertical and ln.cy < block.y0]
    assert above and all(ln.engine == (reader.name, reader.version) for ln in above)
    assert all(ln.engine is None for ln in inside)
    image, origin, scale = page_raster(doc, page, settings, get_backend("pdfium"))
    assert lines.reread(inside, image, scale, origin, block, settings) == inside


@pytest.mark.parametrize("path", SCANS)
def test_lines_found_and_read_by_ppocr_are_not_read_again(ppocr_models, path):
    """Without Tesseract too: the detector finds the lines and the recognizer reads them, those in the title block
    and above it; a line outside it gets the rules of the dictionaries only."""
    doc = load_document(KIT / path, KIT, by("ppocr"))
    page = doc.pages[0]
    assert page.regions is not None
    reader = ppocr.recognizer(SETTINGS.models.ocr.ppocr)
    assert reader is not None and page.lines
    assert all(ln.engine == (reader.name, reader.version) for ln in page.lines)
    assert page.engine == reader.name
    image, origin, scale = page_raster(doc, page, SETTINGS, get_backend("pdfium"))
    again = lines.reread(page.lines, image, scale, origin, page.regions.block.placement, SETTINGS)
    assert [ln.text for ln in again[: len(page.lines)]] == [ln.text for ln in page.lines]
