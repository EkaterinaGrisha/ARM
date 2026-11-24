"""The model reads the drawing field in fragments of the sheet (ADR-0034); here a stub plays the model."""

from itertools import count
from pathlib import Path

from kdcheck.ingest.document import LoadedDocument, Page
from kdcheck.ingest.text import Line
from kdcheck.params.parameters import Parser
from kdcheck.schemas import DocumentInfo
from kdcheck.vlm import field
from kdcheck.vlm.client import VlmError
from PIL import Image

DOC = LoadedDocument(info=DocumentInfo(id="d1", file_name="a.jpg", path="a.jpg"), abs_path=Path("a.jpg"))
WIDTH, HEIGHT = 4960, 3508  # A3 at 300 dpi
TITLE_BLOCK = (4000, 3000, 4900, 3450)


def _page(*lines: Line) -> Page:
    page = Page(number=1, width=WIDTH, height=HEIGHT, unit="px", dpi=300, method="ocr", lines=list(lines))
    page.engine, page.confidence = "tesseract", 0.8
    return page


def _read(settings, page: Page, answers: list[str | Exception], have=()):
    asked = iter(answers)

    def ask(crop: Image.Image) -> str:
        answer = next(asked)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ids = count(1)
    have = list(have)
    return field.read(
        DOC,
        page,
        ask=ask,
        engine=("test/vlm", "drawing_field.v1"),
        rects=field.tiles(page.width, page.height, settings.models.vlm.field.overlap),
        raster=(Image.new("L", (WIDTH, HEIGHT), 255), (0.0, 0.0), 1.0),
        parser=Parser(settings.dictionaries, settings.tolerances),
        have=have,
        aside=lambda pg, ln: ln.bbox == TITLE_BLOCK,
        next_id=lambda: f"m{next(ids)}",
        settings=settings,
    )


def test_a_record_takes_the_region_of_its_line_or_else_of_the_fragment(settings):
    line = Line(text="26", bbox=(500, 400, 620, 440), size=40, confidence=0.9)
    reading = _read(settings, _page(line), ["26+1\nØ75+0,074", "", "", ""])
    sizes = {p.name: p for p in reading.added}
    assert set(sizes) == {"26+1", "Ø75+0,074"}
    near = sizes["26+1"].source
    assert near is not None and near.bbox == _page().norm_bbox(line.bbox)
    assert (near.method, near.engine, near.confidence) == ("vlm", "test/vlm", settings.ingest.confidence.vlm)
    far = sizes["Ø75+0,074"]
    assert far.id in reading.unlocated and far.source is not None and far.source.bbox[:2] == (0.0, 0.0)
    assert (far.it_grade, far.value_max) == (9, 75.074)


def test_a_record_on_the_title_block_is_dropped(settings):
    stamp = Line(text="Ra 3,2", bbox=TITLE_BLOCK, size=40)
    reading = _read(settings, _page(stamp), ["", "", "", "Ra 3,2"])
    assert reading.added == []


def test_a_second_reading_of_a_line_takes_the_place_of_ocr_and_one_alike_is_left_out(settings):
    parser = Parser(settings.dictionaries, settings.tolerances)
    page = _page(
        Line(text="51+0,095", bbox=(500, 400, 700, 440), size=40, confidence=0.9),
        Line(text="Ra 3,2", bbox=(900, 400, 1040, 440), size=40, confidence=0.9),
    )
    ids = count(1)
    ocr = [
        p for ln in page.lines for p in parser.annotation(DOC, page, ln, lambda: f"o{next(ids)}", general_zone=False)
    ]
    reading = _read(settings, page, ["51±0,095\nRa 3,2", "", "", ""], have=ocr)
    assert [p.name for p in reading.added] == ["51±0,095"]
    assert reading.replaced == {next(p.id for p in ocr if p.name == "51+0,095")}
    assert reading.conflicts == [("dimension_tolerance", "51+0,095", "51±0,095")]


def test_a_server_that_stops_answering_leaves_the_rest_of_the_page_unread(settings):
    reading = _read(settings, _page(), ["Ra 3,2", VlmError("сервер не отвечает", fatal=True)])
    assert [p.name for p in reading.added] == ["Ra 3,2"]
    assert reading.fatal == "сервер не отвечает" and len(reading.failed) == 3
