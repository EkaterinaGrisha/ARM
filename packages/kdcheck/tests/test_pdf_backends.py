"""Both PdfBackend implementations keep one contract: text, size and render share the displayed page (ADR-0007)."""

import sys
import zlib
from importlib.util import find_spec
from pathlib import Path

import pytest
from kdcheck.ingest.document import load_document
from kdcheck.ingest.pdf import EncryptedPdfError, get_backend
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

# PyMuPDF (AGPL) is only for a rollback; without it the PDFium half of every test still runs.
needs_pymupdf = pytest.mark.skipif(find_spec("pymupdf") is None, reason="PyMuPDF is optional: kdcheck[pymupdf]")
BACKENDS = ["pdfium", pytest.param("pymupdf", marks=needs_pymupdf)]


def _canvas(path: Path, rotation: int = 0, password: str | None = None) -> Canvas:
    """A portrait 595×842 page turned by /Rotate. reportlab takes the displayed size, so a quarter turn swaps it."""
    canvas = Canvas(str(path), pagesize=(842, 595) if rotation % 180 else (595, 842), encrypt=password)
    canvas.setPageRotation(rotation)
    return canvas


def _text_pdf(path: Path, rotation: int = 0, password: str | None = None) -> Path:
    canvas = _canvas(path, rotation, password)
    canvas.drawString(100, 642, "ROT TEST")
    canvas.save()
    return path


def _scan_pdf(path: Path, size: tuple[int, int] = (1240, 1754), rotation: int = 0) -> Path:
    scan = Image.new("L", size, 255)
    scan.paste(0, (100, 100, 400, 160))
    canvas = _canvas(path, rotation)
    canvas.drawImage(ImageReader(scan), 0, 0, 595, 842)
    canvas.save()
    return path


def _stream(data: bytes, entries: bytes = b"") -> bytes:
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (entries, len(data), data)


def _font_pdf(path: Path, codes: str, font: list[bytes]) -> Path:
    """A page showing the character codes ``codes`` (hex) in the font of objects 5 onwards.

    Written by hand: reportlab cannot make the fonts other PDF writers make.
    """
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        _stream(b"BT /F1 12 Tf 72 700 Td <%s> Tj ET" % codes.encode()),
        *font,
    ]
    return _write_pdf(path, objects)


def _write_pdf(path: Path, objects: list[bytes]) -> Path:
    """A PDF of ``objects``, numbered from 1: the catalog first."""
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(out)
    return path


def _image_pdf(path: Path, depth: int, *, stamp: bool = False, size: tuple[int, int] = (300, 200)) -> Path:
    """A page drawing one grey image through ``depth`` forms nested one in another; with ``stamp``, the appearance of
    a stamp annotation draws them instead of the page's content."""
    width, height = size
    image = _stream(
        zlib.compress(b"\xff" * (width * height)),
        b"/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8"
        b" /Filter /FlateDecode" % size,
    )
    form = b"/Type /XObject /Subtype /Form /BBox [0 0 595 842] /Resources << /XObject << /X %d 0 R >> >>"
    forms = [_stream(b"/X Do", form % (7 + level)) for level in range(depth - 1)]
    forms.append(_stream(b"q 595 0 0 842 0 0 cm /X Do Q", form % 5))
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
    if stamp:
        page += b" /Annots [%d 0 R] >>" % (6 + depth)
    else:
        page += b" /Resources << /XObject << /X 6 0 R >> >> >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        page,
        _stream(b"" if stamp else b"/X Do"),
        image,
        *forms,
    ]
    if stamp:
        objects.append(b"<< /Type /Annot /Subtype /Stamp /Rect [0 0 595 842] /AP << /N 6 0 R >> >>")
    return _write_pdf(path, objects)


# The UTF-8 CMap of the Haru library cut to ASCII, Cyrillic and «№»; its CIDs are the code points.
HARU_CMAP = b"""/CIDInit /ProcSet findresource begin 12 dict begin begincmap
/CIDSystemInfo << /Registry (Haru) /Ordering (Modern1) /Supplement 0 >> def
/CMapName /Modern-UTF8-H def /CMapType 1 def
4 begincodespacerange <00> <7F> <C280> <DFBF> <E0A080> <E0BFBF> <E18080> <EFBFBF> endcodespacerange
4 begincidrange <00> <7F> 0 <D080> <D0BF> 1024 <D180> <D1BF> 1088 <E28480> <E284BF> 8448 endcidrange
endcmap CMapName currentdict /CMap defineresource pop end end"""
HARU_INFO = b"/CIDSystemInfo << /Registry (Haru) /Ordering (Modern1) /Supplement 0 >>"


def _haru_font() -> list[bytes]:
    """A Type0 font as KOMPAS-3D writes it through Haru: the UTF-8 CMap is its encoding and its ToUnicode map."""
    return [
        b"<< /Type /Font /Subtype /Type0 /BaseFont /GOSTTypeA /Encoding 6 0 R /ToUnicode 6 0 R"
        b" /DescendantFonts [7 0 R] >>",
        _stream(HARU_CMAP, b"/Type /CMap /CMapName /Modern-UTF8-H " + HARU_INFO),
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /GOSTTypeA %s /FontDescriptor 8 0 R /DW 500 >>" % HARU_INFO,
        b"<< /Type /FontDescriptor /FontName /GOSTTypeA /Flags 32 /FontBBox [0 -200 1000 800] /ItalicAngle 0"
        b" /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>",
    ]


def _unicode_font(*targets: str) -> list[bytes]:
    """Helvetica whose ToUnicode map gives the codes 01, 02… the UTF-16 ``targets``."""
    pairs = b" ".join(b"<%02X> <%s>" % (n, target.encode()) for n, target in enumerate(targets, start=1))
    cmap = (
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap"
        b" /CMapName /Adobe-Identity-UCS def /CMapType 2 def"
        b" 1 begincodespacerange <00> <FF> endcodespacerange %d beginbfchar %s endbfchar"
        b" endcmap CMapName currentdict /CMap defineresource pop end end" % (len(targets), pairs)
    )
    return [b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>", _stream(cmap)]


def _ink(image: Image.Image) -> tuple[int, int, int, int]:
    box = image.convert("L").point(lambda v: 255 if v < 128 else 0).getbbox()
    assert box is not None
    return box


@pytest.mark.parametrize("name", BACKENDS)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_text_sits_where_the_render_shows_it(tmp_path, settings, name, rotation):
    page = get_backend(name).open(_text_pdf(tmp_path / "t.pdf", rotation).read_bytes()).page(0)
    portrait = rotation in (0, 180)
    assert (round(page.width), round(page.height)) == ((595, 842) if portrait else (842, 595))
    [line] = page.lines(settings.ingest.text)
    assert line.text == "ROT TEST" and line.vertical is not portrait
    x0, y0, x1, y1 = _ink(page.render(1.0))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    assert line.bbox[0] <= cx <= line.bbox[2] and line.bbox[1] <= cy <= line.bbox[3]


@pytest.mark.parametrize("name", BACKENDS)
def test_password_protected_pdf(tmp_path, name):
    with pytest.raises(EncryptedPdfError, match="документ защищён паролем"):
        get_backend(name).open(_text_pdf(tmp_path / "s.pdf", password="x").read_bytes())


@pytest.mark.parametrize("name", BACKENDS)
def test_broken_pdf_is_damaged(tmp_path, settings, name):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.7\n" + b"\x00garbage" * 50)
    doc = load_document(path, tmp_path, settings, pdf_backend=get_backend(name))
    assert doc.info.status == "damaged" and doc.info.problem.startswith("Файл повреждён или не открывается")


@pytest.mark.parametrize("name", BACKENDS)
def test_kompas_export_reads_as_text(tmp_path, settings, name):
    """PDFium reported this text as Hangul syllables and a code beyond Unicode, and the page was lost."""
    text = "Инв. № подл."
    pdf = _font_pdf(tmp_path / "kompas.pdf", text.encode().hex(), _haru_font())
    [line] = get_backend(name).open(pdf.read_bytes()).page(0).lines(settings.ingest.text)
    assert line.text == text


@pytest.mark.parametrize("name", BACKENDS)
def test_korean_text_stays_korean(tmp_path, settings, name):
    """킞 is D0 9E, the UTF-8 bytes of «О»; next to 가, which is no UTF-8, the page is real Korean text."""
    pdf = _font_pdf(tmp_path / "ko.pdf", "0102", _unicode_font("D09E", "AC00"))
    [line] = get_backend(name).open(pdf.read_bytes()).page(0).lines(settings.ingest.text)
    assert line.text == "킞가"


@pytest.mark.parametrize("name", BACKENDS)
def test_lone_surrogate_becomes_a_replacement_character(tmp_path, settings, name):
    pdf = _font_pdf(tmp_path / "surrogate.pdf", "010203", _unicode_font("0041", "D800", "0042"))
    [line] = get_backend(name).open(pdf.read_bytes()).page(0).lines(settings.ingest.text)
    assert line.text == "A\ufffdB"


def test_a_code_that_is_no_character_does_not_cost_the_page(tmp_path, settings):
    """ED A0 80 encodes a surrogate, which UTF-8 forbids; as a code it lies beyond Unicode and broke chr()."""
    pdf = _font_pdf(tmp_path / "bad.pdf", "41EDA08042", _haru_font())
    doc = load_document(pdf, tmp_path, settings, pdf_backend=get_backend("pdfium"))
    assert doc.info.status != "damaged"
    assert [ln.text for ln in doc.pages[0].lines] == ["A\ufffdB"]


def test_pdfium_reads_a_scan_at_its_own_pixels(tmp_path, settings):
    page = get_backend("pdfium").open(_scan_pdf(tmp_path / "scan.pdf").read_bytes()).page(0)
    image, box = page.scan(settings.ingest.scan)
    assert image.size == (1240, 1754) and image.mode == "L"
    assert [round(v) for v in box] == [0, 0, 595, 842]
    assert _ink(image) == (100, 100, 400, 160)


def test_no_scan_on_a_text_page_or_a_rotated_page(tmp_path, settings):
    pdfium, rules = get_backend("pdfium"), settings.ingest.scan
    assert pdfium.open(_text_pdf(tmp_path / "t.pdf").read_bytes()).page(0).scan(rules) is None
    assert pdfium.open(_scan_pdf(tmp_path / "rotated.pdf", rotation=90).read_bytes()).page(0).scan(rules) is None


@needs_pymupdf
def test_pymupdf_renders_scans_as_before(tmp_path, settings):
    """A rollback reproduces the old results: PyMuPDF renders a scan instead of reading its own pixels."""
    page = get_backend("pymupdf").open(_scan_pdf(tmp_path / "scan.pdf").read_bytes()).page(0)
    assert page.scan(settings.ingest.scan) is None


def test_missing_pymupdf_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymupdf", None)  # import pymupdf now fails as if it were not installed
    monkeypatch.delitem(sys.modules, "kdcheck.ingest.pymupdf_backend", raising=False)
    with pytest.raises(RuntimeError, match=r"install kdcheck\[pymupdf\]"):
        get_backend("pymupdf")


def test_unknown_backend_name():
    with pytest.raises(ValueError, match="pdfium, pymupdf"):
        get_backend("acrobat")


def _layered_pdf(path: Path, logo_only: bool = False) -> Path:
    """Text over a scan that covers the page, as an archive keeps a scan with its recognition layer; with
    ``logo_only``, a vector page with a small picture in a corner."""
    scan = Image.new("L", (1240, 1754), 255)
    scan.paste(0, (100, 100, 400, 160))
    canvas = _canvas(path)
    if logo_only:
        canvas.drawImage(ImageReader(scan.resize((62, 88))), 20, 20, 62, 88)
    else:
        canvas.drawImage(ImageReader(scan), 0, 0, 595, 842)
    canvas.drawString(100, 642, "AB-CD 12")
    canvas.save()
    return path


@pytest.mark.parametrize("name", BACKENDS)
def test_both_backends_measure_how_much_of_the_page_images_cover(tmp_path, name):
    backend = get_backend(name)
    assert backend.open(_layered_pdf(tmp_path / "scan.pdf").read_bytes()).page(0).image_cover() == pytest.approx(1)
    vector = backend.open(_layered_pdf(tmp_path / "logo.pdf", logo_only=True).read_bytes()).page(0)
    assert vector.image_cover() == pytest.approx(62 * 88 / (595 * 842), rel=0.01)
    assert backend.open(_text_pdf(tmp_path / "text.pdf").read_bytes()).page(0).image_cover() == 0


def test_text_over_a_scan_is_a_recognition_layer_and_the_page_reads_as_a_scan(tmp_path, settings):
    doc = load_document(_layered_pdf(tmp_path / "scan.pdf"), tmp_path, settings)
    assert doc.info.origin == "scan" and doc.pages[0].lines == [] and doc.pages[0].method is None
    assert doc.info.notes == ["Скан со слоем распознавания, страницы 1: слой не используется, листы читаются как скан"]
    vector = load_document(_layered_pdf(tmp_path / "logo.pdf", logo_only=True), tmp_path, settings)
    assert vector.info.origin == "vector" and [ln.text for ln in vector.pages[0].lines] == ["AB-CD 12"]
    assert vector.info.notes == []


def test_a_scan_kept_in_layers_is_rendered_whole(tmp_path, settings):
    """MRC compression keeps a scan as a background picture and a mask of the ink over it: each layer alone
    misses the sheet, so the page is rendered."""
    paper, ink = Image.new("L", (620, 877), 235), Image.new("L", (1240, 1754), 255)
    ink.paste(0, (100, 100, 400, 160))
    canvas = _canvas(tmp_path / "mrc.pdf")
    canvas.drawImage(ImageReader(paper), 0, 0, 595, 842)
    canvas.drawImage(ImageReader(ink), 0, 0, 595, 842)
    canvas.save()
    page = get_backend("pdfium").open((tmp_path / "mrc.pdf").read_bytes()).page(0)
    assert page.image_cover() == pytest.approx(2) and page.scan(settings.ingest.scan) is None


@pytest.mark.parametrize("name", BACKENDS)
def test_both_backends_give_the_size_of_each_image_the_page_draws(tmp_path, name):
    """From the PDF's own dictionary, in forms deeper than has_images looks and in the appearance of an annotation,
    which renders with the page: the loader and the viewer check them against max_image_pixels before PDFium decodes
    anything."""
    backend = get_backend(name)
    assert backend.open(_scan_pdf(tmp_path / "scan.pdf").read_bytes()).page(0).image_sizes() == [(1240, 1754)]
    assert backend.open(_text_pdf(tmp_path / "text.pdf").read_bytes()).page(0).image_sizes() == []
    nested = backend.open(_image_pdf(tmp_path / "forms.pdf", depth=40).read_bytes()).page(0)
    assert nested.image_sizes() == [(300, 200)]
    stamp = backend.open(_image_pdf(tmp_path / "stamp.pdf", depth=3, stamp=True).read_bytes()).page(0)
    assert stamp.image_sizes() == [(300, 200)]


@pytest.mark.parametrize("name", BACKENDS)
def test_a_font_that_keeps_cyrillic_in_cp1251_reads_as_cyrillic(tmp_path, settings, name):
    """The sheets of arm-3 keep the text of GOST type A in cp1251 with no map to Unicode: «Ðàçìåð» is «Размер». A font
    of the same page whose «Ø» is a sign stays as it is."""
    canvas = _canvas(tmp_path / "cp1251.pdf")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(100, 700, "Ðàçìåð äëÿ ñïðàâîê")
    canvas.setFont("Courier", 10)
    canvas.drawString(100, 600, "Ø42 h6 ±IT14/2")
    canvas.save()
    lines = get_backend(name).open((tmp_path / "cp1251.pdf").read_bytes()).page(0).lines(settings.ingest.text)
    assert sorted(ln.text for ln in lines) == ["Ø42 h6 ±IT14/2", "Размер для справок"]


@pytest.mark.parametrize("name", BACKENDS)
def test_latin_letters_of_a_latin_font_stay(tmp_path, settings, name):
    canvas = _canvas(tmp_path / "latin.pdf")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(100, 700, "Ø90H8 Ø110H7 Ø42 M8×25")  # more diameters than Latin letters, as on a field
    canvas.save()
    [line] = get_backend(name).open((tmp_path / "latin.pdf").read_bytes()).page(0).lines(settings.ingest.text)
    assert line.text == "Ø90H8 Ø110H7 Ø42 M8×25"
