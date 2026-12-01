"""Names, signatures and dates masked on a sheet image before it leaves the machine (eval/mask_people.py)."""

from pathlib import Path

import mask_people
import numpy as np
import pytest
from kdcheck.config import load_settings
from kdcheck.layout import raster
from PIL import Image, ImageDraw

DEMO = Path(__file__).resolve().parents[2] / "samples" / "demo_kit"
DRAWING = DEMO / "Чертежи" / "АРМ.303411.001 Шестерня солнечная.pdf"


@pytest.fixture(scope="module")
def settings():
    return load_settings(use_ocr=False)


@pytest.fixture(scope="module")
def sheet():
    [(_, gray, ppmm)] = list(mask_people.page_images(DRAWING, 200, 300))
    return gray, ppmm


def _ink(gray: Image.Image, box: raster.Box) -> int:
    """Dark pixels of ``box``."""
    part = raster.crop(gray, box)
    return sum(part.histogram()[:128])


def _mm(corner: raster.Corner, u0: float, v0: float, u1: float, v1: float) -> raster.Box:
    """A box mm from the top left corner of the block, on the image (the synthetic sheet is not turned)."""
    b = corner.block
    return (b.x0 + u0 * b.s, b.y0 + v0 * b.s, b.x0 + u1 * b.s, b.y0 + v1 * b.s)


def _masked(sheet, settings):
    gray, ppmm = sheet
    corner = mask_people.find_block(gray, ppmm, settings)
    return gray, mask_people.mask_sheet(gray, corner, settings), corner


def test_the_names_of_the_signers_and_the_change_record_are_masked(sheet, settings):
    gray, masked, corner = _masked(sheet, settings)
    signers = _mm(corner, 17.5, 25, 64.5, 54.5)  # names, signatures and dates of the signers in form 1
    assert _ink(gray, signers) > 0 and _ink(masked, signers) == 0


def test_the_fields_the_case_reads_stay(sheet, settings):
    gray, masked, corner = _masked(sheet, settings)
    for box in (
        _mm(corner, 66, 1, 184, 14),  # designation
        _mm(corner, 66, 16, 134, 39),  # name
        _mm(corner, 136, 21, 184, 34),  # litera, mass, scale
        _mm(corner, 0.5, 0.5, 6.5, 19.5),  # «Изм.»: the number of the last change
    ):
        assert raster.crop(masked, box).tobytes() == raster.crop(gray, box).tobytes()


def test_the_signature_columns_of_the_binding_field_are_masked_and_the_archive_number_stays(sheet, settings):
    gray, masked, corner = _masked(sheet, settings)
    b, s = corner.block, corner.block.s
    signature = (0, b.y1 - 59 * s, 20 * s, b.y1 - 26 * s)  # column 20 «Подп. и дата»
    archive = (0, b.y1 - 24 * s, 20 * s, b.y1 - 1 * s)  # column 19 «Инв. № подл.»
    assert _ink(gray, signature) > 0 and _ink(masked, signature) == 0
    assert raster.crop(masked, archive).tobytes() == raster.crop(gray, archive).tobytes()


def test_the_ruled_lines_come_back_and_the_names_do_not(sheet, settings):
    gray, masked, corner = _masked(sheet, settings)
    lines = mask_people.ruled(gray, sheet[1])
    kept = np.asarray(mask_people.keep_lines(gray, masked, lines))
    x0, y0, x1, y1 = (round(v) for v in _mm(corner, 17.5, 25, 64.5, 54.5))
    grid, ink = lines[y0:y1, x0:x1], np.asarray(gray)[y0:y1, x0:x1] < 128
    left = kept[y0:y1, x0:x1] < 128
    assert (left & grid).sum() == (ink & grid).sum() > 0
    assert (ink & ~grid).any() and not (left & ~grid).any()


def test_a_word_read_over_ruled_lines_alone_is_not_a_name(monkeypatch):
    sheet = Image.new("L", (200, 100), 255)
    draw = ImageDraw.Draw(sheet)
    draw.line((0, 50, 199, 50), fill=0, width=2)
    for x in range(120, 160, 8):  # strokes of a name, each shorter than a ruled line
        draw.rectangle((x, 10, x + 3, 30), fill=0)
    over_line, over_name = (10.0, 45.0, 60.0, 55.0), (120.0, 10.0, 160.0, 30.0)
    chars = [over_line] * 6 + [None] + [over_name] * 6
    monkeypatch.setattr(mask_people, "read_words", lambda *_: ("Иванов Петров", chars))
    lines = mask_people.ruled(sheet, 10)
    assert mask_people.names_left(sheet, lines, 10, 150, {"иванов", "петров"}) == [over_name]


def test_a_copy_keeps_the_ruled_lines_and_the_resolution_of_its_original(sheet, settings, tmp_path, monkeypatch):
    gray, ppmm = sheet
    kit, out = tmp_path / "kit", tmp_path / "out"
    kit.mkdir()
    gray.save(kit / "с dpi.png", dpi=(200, 200))
    gray.save(kit / "без dpi.png")
    monkeypatch.setattr(mask_people, "read_people", lambda *_: "")
    monkeypatch.setattr(mask_people, "read_sheet", lambda *_: "")
    monkeypatch.setattr(mask_people, "read_words", lambda *_: ("", []))
    sheets = mask_people.mask_kit(kit, out, settings, pdf_dpi=200, image_dpi=200, check_dpi=150)
    assert [s.written for s in sheets] == ["без dpi.png", "с dpi.png"]
    lines = mask_people.ruled(gray, ppmm)
    with Image.open(out / "с dpi.png") as copy, Image.open(out / "без dpi.png") as bare:
        assert copy.info["dpi"] == pytest.approx((200, 200), abs=0.01) and "dpi" not in bare.info
        assert np.array_equal(np.asarray(copy)[lines], np.asarray(gray)[lines])


def test_a_sheet_without_a_title_block_has_no_block_to_mask(settings):
    assert mask_people.find_block(Image.new("L", (1700, 1200), 255), 200 / 25.4, settings) is None


def test_names_with_initials_are_found_and_other_text_is_not():
    text = "Разраб. Иванов И.И.\nПров. П. С. Петров\nН.контр. СИДОРОВА А. Б.\nУтв. Кузнецов"
    assert mask_people.count_names(text) == 3  # without initials, a surname is searched among those of the kit
    assert mask_people.count_names("Сталь 45 ГОСТ 1050-2013\nАРМ.303411.001 СБ\nМасса 3,01 М 1:2") == 0


def test_the_surnames_of_a_people_column_are_its_capitalised_words_but_the_labels(settings):
    people = settings.forms.title_block.people
    column = "Изм. Лист № докум. Подп. Дата\nРазраб. Иванов\nПров. ПЕТРОВ 12.03 ГАЗ\nН.контр. Сидорова\nУтв. Сдо"
    assert mask_people.surnames_in(column, people) == {"иванов", "петров", "сидорова"}  # «ГАЗ», «Сдо» are too short


def test_a_surname_of_the_kit_is_found_anywhere_on_the_sheet():
    surnames = {"иванов", "сидорова"}
    assert mask_people.count_kit_names("Согласовано ИВАНОВ\nСталь 45", surnames) == 1
    assert mask_people.count_kit_names("Утв. П. С. Петров", surnames) == 1  # a name with initials, not of the kit
    assert mask_people.count_kit_names("Иванова\nСталь 45 ГОСТ 1050-2013", surnames) == 0


def test_masked_sheets_stay_out_of_git(tmp_path):
    assert mask_people._outside_git(tmp_path)
    assert mask_people._outside_git(mask_people.ROOT / "data" / "arm" / "masked" / "arm-1")
    assert not mask_people._outside_git(mask_people.ROOT / "eval" / "masked")


def test_the_surnames_of_the_text_layer_lie_in_the_people_columns(sheet, settings):
    gray, masked, corner = _masked(sheet, settings)
    text, chars = mask_people.text_layer(DRAWING, 1, sheet[1])
    boxes = mask_people.name_boxes(text, chars, {"иванов", "петров", "сидорова", "кузнецов"})
    x0, y0, x1, y1 = _mm(corner, 17, 25, 65, 55)
    assert len(boxes) == 4
    assert all(x0 <= b[0] and b[2] <= x1 and y0 <= b[1] and b[3] <= y1 for b in boxes)


def test_a_page_without_its_block_found_loses_the_names_of_its_text_layer_alone(sheet):
    gray, ppmm = sheet
    text, chars = mask_people.text_layer(DRAWING, 1, ppmm)
    boxes = mask_people.name_boxes(text, chars, {"иванов"})
    masked = gray.copy()
    mask_people.fill(masked, boxes, mask_people.PAD_MM * ppmm)
    [(x0, y0, x1, y1)] = boxes
    assert _ink(gray, (x0, y0, x1, y1)) > 0 and _ink(masked, (x0, y0, x1, y1)) == 0
    below = (x0, y1 + 2 * ppmm, x1, y1 + 8 * ppmm)  # «Петров» in the next row
    assert raster.crop(masked, below).tobytes() == raster.crop(gray, below).tobytes()


def test_a_box_covers_the_characters_of_a_name_and_a_surname_of_the_kit():
    text = "Разраб. Иванов И.И.\nСталь 45\nСОГЛ. СИДОРОВА"
    chars = [(float(i), 0.0, i + 1.0, 1.0) if c != "\n" else None for i, c in enumerate(text)]
    boxes = mask_people.name_boxes(text, chars, {"сидорова"})
    assert boxes == [(8.0, 0.0, 19.0, 1.0), (35.0, 0.0, 43.0, 1.0)]


def test_the_surnames_of_names_with_initials_are_taken_from_a_text_layer(settings):
    people = settings.forms.title_block.people
    text = "Разраб. Иванов И.И.\nПров. П. С. Петров\nУтв. Кузнецов\nЛит. Ли А.Б."
    assert mask_people.text_surnames(text, people) == {"иванов", "петров"}


def test_the_words_of_a_reading_keep_their_lines_and_boxes():
    data = {
        "text": ["", "Разраб.", "Иванов", "И.И.", "Сталь"],
        "block_num": [1, 1, 1, 1, 2],
        "par_num": [1, 1, 1, 1, 1],
        "line_num": [1, 1, 1, 1, 1],
        "left": [0, 10, 40, 70, 10],
        "top": [0, 5, 5, 5, 30],
        "width": [100, 25, 25, 15, 20],
        "height": [100, 8, 8, 8, 8],
    }
    text, chars = mask_people.joined(data, 0.5)
    assert text == "Разраб. Иванов И.И.\nСталь"
    assert mask_people.name_boxes(text, chars, set()) == [(80.0, 10.0, 170.0, 26.0)]
