"""Doc set file intake: format detection, integrity check, text extraction.

Each file becomes a :class:`LoadedDocument` with pages and text lines with coordinates. A read error never stops
the run: the file gets the ``damaged``, ``encrypted``, ``unsupported`` or ``unreadable`` status and its own report
category. A byte copy of a file read before gets ``duplicate_file`` and is not read again. A page that fails to
read keeps its problem and the other pages of the file are read; a file with no page read is ``damaged``. A blank
page, nothing but paper, is not recognized and keeps that as its problem; a file of blank pages only is ``blank``.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageFilter, ImageStat

from kdcheck import limits
from kdcheck.config import BlankSheet, FileNames, ScanQuality, Settings, Sheet
from kdcheck.ingest.pdf import EncryptedPdfError, PdfBackend, PdfPage, get_backend
from kdcheck.ingest.text import BBox, Engine, Line
from kdcheck.layout import raster
from kdcheck.ocr import cells, page_reader, ppocr_readers, tesseract
from kdcheck.ocr import lines as ocr_lines
from kdcheck.schemas import DocumentInfo, PageInfo, SourceRef

log = logging.getLogger(__name__)

PT_PER_INCH = 72
MM_PER_INCH = 25.4
MM_PT = PT_PER_INCH / MM_PER_INCH
PX_PER_MPX = 1_000_000

TextMethod = Literal["text_layer", "ocr"]
BLANK = "пустой лист: ни текста, ни линий, только бумага"

# Pillow refuses an image over 179 Mpx as if the file were broken, and A1 and A0 sheets scanned at 600 dpi are larger.
# The core checks the size of each image of a raster file against ``ingest.max_image_pixels`` instead, from its header,
# before decoding it: :func:`too_large`. PDFium has no such guard, so the images of a PDF page are checked by the sizes
# the PDF declares before the page is scanned or rendered: :func:`page_too_large`.
Image.MAX_IMAGE_PIXELS = None

_pdfium = threading.Lock()


class ImageTooLarge(Exception):
    """No frame of a raster file, or page of a PDF, has its images within ``ingest.max_image_pixels``: none is
    decoded, so memory is not run out."""


def too_large(size: tuple[int, int], max_pixels: int) -> str | None:
    """Why an image of ``size`` is not decoded, or None: it has more than ``max_pixels`` pixels, 0 — no limit."""
    width, height = size
    if not max_pixels or width * height <= max_pixels:
        return None
    return (
        f"изображение {width}×{height} пикс. ({width * height / PX_PER_MPX:.4g} Мп) больше "
        f"{max_pixels / PX_PER_MPX:.4g} Мп и не читается: лимит max_image_pixels в configs/ingest.yaml"
    )


def page_too_large(pg: PdfPage, max_pixels: int) -> str | None:
    """Why a PDF page is neither scanned nor rendered, or None: its largest image, by the sizes the PDF declares, has
    more than ``max_pixels`` pixels."""
    if not max_pixels:
        return None
    largest = max(pg.image_sizes(), key=lambda size: size[0] * size[1], default=None)
    return too_large(largest, max_pixels) if largest else None


@dataclass
class Page:
    number: int
    width: float
    height: float
    unit: Literal["pt", "px"] = "pt"
    lines: list[Line] = field(default_factory=list)
    method: TextMethod | None = None  # None: no text extracted
    image_only: bool = False
    dpi: float | None = None  # of an image page: from its metadata or estimated
    engine: str | None = None  # what read the text, and its version
    engine_version: str | None = None
    confidence: float | None = None  # of values read by ``method`` when the lines give none
    format: str | None = None  # GOST 2.301 sheet format by the size of the page
    problem: str | None = None  # why the page was not read or parsed; the other pages were
    blank: bool = False  # nothing but paper on it; ``problem`` says so
    regions: cells.Regions | None = None  # of a page image read by OCR: found by their ruled lines

    @property
    def mm(self) -> float:
        """Page units per millimetre."""
        if self.unit == "pt":
            return MM_PT
        if not self.dpi:
            raise ValueError("an image page needs its resolution")
        return self.dpi / MM_PER_INCH

    def read_by(self, method: TextMethod, engine: str, version: str, confidence: float) -> None:
        self.method, self.engine, self.engine_version, self.confidence = method, engine, version, confidence

    def norm_bbox(self, bbox: BBox) -> BBox:
        x0, y0, x1, y1 = bbox
        return (
            round(max(0.0, x0 / self.width), 4),
            round(max(0.0, y0 / self.height), 4),
            round(min(1.0, x1 / self.width), 4),
            round(min(1.0, y1 / self.height), 4),
        )


@dataclass
class LoadedDocument:
    info: DocumentInfo
    abs_path: Path
    pages: list[Page] = field(default_factory=list)
    quality: dict[str, float] = field(default_factory=dict)
    unreadable: str | None = None  # why the scan is unreadable

    @property
    def id(self) -> str:
        return self.info.id

    @property
    def has_text(self) -> bool:
        return any(p.lines for p in self.pages)

    def page_failed(self, page: Page, problem: str) -> None:
        """Keep why ``page`` was not read or parsed, here and in the report; the other pages stay."""
        page.problem = problem
        for info in self.info.pages:
            if info.number == page.number:
                info.problem = problem

    def source(
        self,
        page: Page,
        bbox: BBox | None,
        text: str | None = None,
        confidence: float | None = None,
        engine: Engine | None = None,
    ) -> SourceRef:
        """Where a value is on ``page``; ``engine`` names what read it when that is not what read the page, such as the
        recognizer of the cells of a scan."""
        name, version = engine if engine is not None else (page.engine, page.engine_version)
        return SourceRef(
            document_id=self.id,
            page=page.number,
            bbox=page.norm_bbox(bbox) if bbox else None,
            text=text,
            method=page.method,
            confidence=page.confidence if confidence is None else confidence,
            engine=name,
            engine_version=version,
        )


def kit_files(folder: Path, names: FileNames) -> tuple[list[Path], list[Path]]:
    """The files of a kit folder, in order, and the service files of a system or an editor left out of it."""
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    ignored = [p for p in files if names.is_ignored(p.relative_to(folder))]
    return [p for p in files if p not in set(ignored)], ignored


def document_id(rel_path: str) -> str:
    return "d" + hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:10]


FORMATS = {
    ".pdf": "PDF",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".bmp": "BMP",
}


def sniff_media_type(head: bytes) -> str | None:
    if head.startswith(b"%PDF") or b"%PDF-" in head[:1024]:
        return "application/pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    if head.startswith(b"BM"):
        return "image/bmp"
    return None


def load_document(
    path: Path,
    root: Path,
    settings: Settings,
    *,
    pdf_backend: PdfBackend | None = None,
    known: Mapping[str, str] | None = None,
) -> LoadedDocument:
    """Read one file of the kit. ``known`` maps the SHA-256 of the files of the kit to the first file with those bytes:
    a later one is a byte copy of it."""
    rel = path.relative_to(root).as_posix()
    try:
        data = path.read_bytes()
    except OSError as exc:  # no access, or the file is gone: the kit goes on
        info = DocumentInfo(id=document_id(rel), file_name=path.name, path=rel, status="damaged")
        info.problem = f"Файл не читается: {_read_error(exc)}"
        return LoadedDocument(info=info, abs_path=path)
    digest = hashlib.sha256(data).hexdigest()
    info = DocumentInfo(id=document_id(rel), file_name=path.name, path=rel, size_bytes=len(data), sha256=digest)
    doc = LoadedDocument(info=info, abs_path=path)
    if not data:
        info.status, info.problem = "damaged", "Пустой файл (0 байт)"
        return doc
    info.media_type = sniff_media_type(data[:2048])
    if known and known.get(digest, rel) != rel:
        info.status = "duplicate_file"
        info.problem = f"Побайтовая копия файла {known[digest]}: повторно не разбирается"
        return doc
    if info.media_type is None and (expected := FORMATS.get(path.suffix.lower())):
        info.status = "damaged"
        info.problem = f"Файл повреждён: расширение {path.suffix}, но в начале файла нет заголовка {expected}"
        return doc
    if info.media_type is None:
        info.status = "unsupported"
        info.problem = (
            f"Формат файла не поддерживается ({path.suffix or 'без расширения'}): ожидаются PDF или изображения"
        )
        return doc
    # A missing PDF backend is a broken installation, not a broken file: let it fail the run.
    pdf = info.media_type == "application/pdf"
    backend = (pdf_backend or get_backend(settings.models.pdf.backend)) if pdf else None
    try:
        if backend is not None:
            _load_pdf(doc, data, backend, settings)
        else:
            _load_image(doc, data, settings)
    except Exception as exc:  # a damaged file must not stop the doc set
        if isinstance(exc, EncryptedPdfError):
            info.status, info.problem = "encrypted", "PDF защищён паролем: без пароля содержимое не прочитать"
        elif isinstance(exc, ImageTooLarge):  # the file is whole: it is larger than the service reads
            text = str(exc)
            info.status, info.problem = "unsupported", text[:1].upper() + text[1:]
        else:
            log.info("Не удалось прочитать %s: %s", rel, exc)
            info.status = "damaged"
            info.problem = f"Файл повреждён или не открывается: {_short(exc)}"
        doc.pages = []
        info.pages = []
    return doc


def _read_error(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "нет прав на чтение"
    if isinstance(exc, FileNotFoundError):
        return "файл удалён во время обработки"
    return _short(exc)


def _short(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) < 160 else text[:157] + "…"


def _use_ocr(settings: Settings) -> bool:
    return page_reader(settings) is not None


def _ocr(page: Page, image: Image.Image, settings: Settings, scale: float, origin: tuple[float, float]) -> None:
    ocr = settings.models.ocr
    readers = ppocr_readers(settings) if ocr.engine == "ppocr" else None
    if readers is not None:  # ADR-0036
        from kdcheck.ocr import page as page_ocr

        detector, recognizer = readers
        lines = page_ocr.read(image, scale, origin, page.mm / scale, settings, detector, recognizer)
        engine, version = recognizer.name, recognizer.version
    else:
        lines = tesseract.recognize(image, ocr, settings.ingest.text, scale=scale, origin=origin)
        engine, version = "tesseract", tesseract.version()
    if lines:
        page.lines = lines
        page.read_by("ocr", engine, version, settings.ingest.confidence.ocr)
        try:
            page.regions = cells.find(image, scale, origin, page.mm / scale, settings)
        except limits.SheetTimeout:
            raise
        except Exception:  # the page keeps the text read from the whole of it
            log.warning("Страница %s: области по линиям не найдены из-за ошибки", page.number, exc_info=True)
        regions = page.regions
        if regions is not None and regions.table is None and ocr.lines.engine == "ppocr":
            page.lines = ocr_lines.reread(page.lines, image, scale, origin, regions.block.placement, settings)


def _pages_to_read(doc: LoadedDocument, count: int, max_pages: int) -> int:
    if not max_pages or count <= max_pages:  # 0: no limit
        return count
    doc.info.notes.append(f"Прочитано страниц: {max_pages} из {count}, остальные пропущены по лимиту на файл")
    return max_pages


def _load_pdf(doc: LoadedDocument, data: bytes, backend: PdfBackend, settings: Settings) -> None:
    ingest = settings.ingest
    use_ocr = _use_ocr(settings)
    pdf = backend.open(data)
    if pdf.page_count == 0:
        raise ValueError("в документе нет страниц")
    count = _pages_to_read(doc, pdf.page_count, ingest.max_pages_per_file)
    version = backend.versions()[backend.name]
    layered: list[int] = []
    oversized = 0
    for index in range(count):
        page = Page(number=index + 1, width=0.0, height=0.0, unit="pt")
        doc.pages.append(page)
        try:
            with limits.sheet_limit(ingest.page_timeout_sec):
                pg = pdf.page(index)
                page.width, page.height = pg.width, pg.height
                page.format = sheet_format(pg.width / MM_PT, pg.height / MM_PT, settings.forms.sheet)
                # One large image costs only its page, text layer or not: the viewer could not show the page either.
                if problem := page_too_large(pg, ingest.max_image_pixels):
                    page.problem = problem
                    oversized += 1
                    continue
                page.lines = pg.lines(ingest.text)
                if page.lines and pg.image_cover() >= ingest.scan.min_coverage:
                    # Text over images that cover the page is a recognition layer over a scan: someone's OCR, garbled
                    # as a rule, so the page is read as a scan (plan item 4.1). On the real sheets with such a layer it
                    # holds 2 of their 23 values.
                    page.lines = []
                    layered.append(page.number)
                if page.lines:
                    page.read_by("text_layer", backend.name, version, ingest.confidence.text_layer)
                    continue
                page.image_only = pg.has_images()
                image, origin, scale = _page_image(pg, settings)
                if is_blank(image, MM_PT / scale, ingest.blank):
                    page.blank, page.problem = True, BLANK
                    continue
                if not doc.quality:  # the first page with something on it tells the scan quality of the file
                    doc.quality = image_quality(image, ingest.quality)
                    doc.unreadable = unreadable_reason(doc.quality, ingest.quality)
                if use_ocr and not doc.unreadable:
                    _ocr(page, image, settings, scale, origin)
        except limits.SheetTimeout:  # one slow page never costs the others
            _timed_out(page, ingest.page_timeout_sec)
        except Exception as exc:  # one bad page never costs the others
            _read_failed(page, exc)
    if oversized and oversized == len(doc.pages):  # the file is whole, only its images are larger than the limit
        raise ImageTooLarge(doc.pages[0].problem)
    if layered:
        pages = ", ".join(map(str, layered))
        note = f"Скан со слоем распознавания, страницы {pages}: слой не используется, листы читаются как скан"
        doc.info.notes.append(note)
    read = _pages_read(doc)
    text_pages = sum(1 for p in read if p.method == "text_layer")
    if not read:  # blank pages only: a scan when they are images
        doc.info.origin = "scan" if any(p.image_only for p in doc.pages) else "vector"
    else:
        doc.info.origin = "vector" if text_pages == len(read) else "scan" if text_pages == 0 else "mixed"
    _fill_page_info(doc)


def _page_image(pg: PdfPage, settings: Settings) -> tuple[Image.Image, tuple[float, float], float]:
    """Image to read a page without text: the scan itself when possible, else a render. Also where it sits."""
    ingest = settings.ingest
    found = pg.scan(ingest.scan)
    if found is None:
        image = pg.render(ingest.render_dpi / PT_PER_INCH)
        return image, (0.0, 0.0), pg.width / image.width
    image, (x0, y0, x1, _) = found
    limit = round((x1 - x0) / PT_PER_INCH * ingest.scan.max_dpi)
    if image.width > limit:
        image = image.resize((limit, round(image.height * limit / image.width)), Image.Resampling.LANCZOS)
    return image, (x0, y0), (x1 - x0) / image.width


def page_raster(
    doc: LoadedDocument, page: Page, settings: Settings, pdf_backend: PdfBackend
) -> tuple[Image.Image, tuple[float, float], float]:
    """The image the page was read from, read again: page = ``origin`` + pixels × ``scale``.

    Pages are not kept in memory after reading, so a later stage that needs the pixels, such as a vision-language
    model reading a cell, gets them here.
    """
    data = doc.abs_path.read_bytes()
    if doc.info.media_type == "application/pdf":
        with _pdfium:  # documents may be parsed in threads (ADR-0032), and PDFium is not safe in two at once
            return _page_image(pdf_backend.open(data).page(page.number - 1), settings)
    image = Image.open(io.BytesIO(data))
    image.seek(page.number - 1)
    return image.convert("L"), (0.0, 0.0), 1.0


def _load_image(doc: LoadedDocument, data: bytes, settings: Settings) -> None:
    ingest = settings.ingest
    use_ocr = _use_ocr(settings)
    with Image.open(io.BytesIO(data)) as probe:
        probe.verify()
    image = Image.open(io.BytesIO(data))  # the header only: the pixels are decoded on load
    if too_large(image.size, ingest.max_image_pixels) is None:
        image.load()  # a broken first image makes the file damaged
    frames = _pages_to_read(doc, getattr(image, "n_frames", 1), ingest.max_pages_per_file)
    raw_dpi = image.info.get("dpi")
    dpi = float(raw_dpi[0]) if raw_dpi and raw_dpi[0] and float(raw_dpi[0]) > ingest.min_image_dpi else None
    doc.info.origin = "scan"
    oversized = 0
    for index in range(frames):
        page = Page(number=index + 1, width=0.0, height=0.0, unit="px", image_only=True)
        doc.pages.append(page)
        try:
            with limits.sheet_limit(ingest.page_timeout_sec):
                image.seek(index)
                if problem := too_large(image.size, ingest.max_image_pixels):  # one large frame costs only its page
                    page.width, page.height, page.problem = image.width, image.height, problem
                    oversized += 1
                    continue
                frame = image.convert("L")
                page.width, page.height = frame.width, frame.height
                page.dpi = dpi or estimated_dpi(frame.width, frame.height, settings)
                if dpi:  # an estimated resolution assumes a format, so only a known one tells it
                    size = (frame.width / dpi * MM_PER_INCH, frame.height / dpi * MM_PER_INCH)
                    page.format = sheet_format(*size, settings.forms.sheet)
                if is_blank(frame, page.mm, ingest.blank):
                    page.blank, page.problem = True, BLANK
                    continue
                if not doc.quality:  # the first page with something on it tells the scan quality of the file
                    doc.quality = image_quality(frame, ingest.quality)
                    doc.unreadable = unreadable_reason(doc.quality, ingest.quality)
                if use_ocr and not doc.unreadable:
                    _ocr(page, frame, settings, 1.0, (0.0, 0.0))
        except limits.SheetTimeout:  # one slow frame never costs the others
            _timed_out(page, ingest.page_timeout_sec)
        except Exception as exc:  # one bad frame never costs the others
            _read_failed(page, exc)
    if oversized and oversized == len(doc.pages):  # the file is whole, only larger than the limit
        raise ImageTooLarge(doc.pages[0].problem)
    _pages_read(doc)
    _fill_page_info(doc)


def _read_failed(page: Page, exc: Exception) -> None:
    log.info("Страница %s не прочитана: %s", page.number, exc)
    page.lines, page.method, page.engine, page.engine_version, page.confidence = [], None, None, None, None
    page.problem = f"ошибка чтения: {_short(exc)}"


def _timed_out(page: Page, limit: float) -> None:
    log.info("Страница %s читалась дольше %s с и не дочитана", page.number, limit)
    page.lines, page.method, page.engine, page.engine_version, page.confidence = [], None, None, None, None
    page.regions = None
    page.problem = f"лист читался дольше {limit:g} с и не дочитан: лимит page_timeout_sec в configs/ingest.yaml"


def _pages_read(doc: LoadedDocument) -> list[Page]:
    """The pages read without a problem. A file of blank pages only is blank; with no page read otherwise, damaged."""
    read = [p for p in doc.pages if p.problem is None]
    if not read and all(p.blank for p in doc.pages):
        count = len(doc.pages)
        doc.info.status = "blank"
        doc.info.problem = (
            "Пустой лист: на нём нет ни текста, ни линий"
            if count == 1
            else (f"Пустые листы: ни на одном из {count} нет ни текста, ни линий")
        )
    elif not read:
        first = next(p for p in doc.pages if not p.blank)
        raise ValueError(f"не прочитана ни одна страница, первая — {first.problem}")
    return read


def sheet_format(width_mm: float, height_mm: float, sheet: Sheet) -> str | None:
    """The GOST 2.301 format of a sheet this size in either orientation, the closest one within the tolerance."""
    short, long_ = sorted((width_mm, height_mm))
    best, best_err = None, sheet.format_tolerance
    for name, (f_short, f_long) in sheet.formats.items():
        err = max(abs(short - f_short) / f_short, abs(long_ - f_long) / f_long)
        if err <= best_err:
            best, best_err = name, err
    return best


def estimated_dpi(width: float, height: float, settings: Settings) -> float:
    """Resolution of an image without metadata: the paper format and typical scan resolution that fit it best."""
    rules, formats = settings.ingest.page_scale, settings.forms.sheet.formats
    short, long_ = sorted((width, height))
    best, best_err = short / formats[rules.fallback_format][0], float("inf")
    for f_short, f_long in formats.values():
        if abs(f_long / f_short - long_ / short) > rules.aspect_tolerance:
            continue
        dpi = short / f_short * MM_PER_INCH
        err = min(abs(dpi - typical) / typical for typical in rules.typical_dpi)
        if err < best_err:
            best, best_err = short / f_short, err
    return best * MM_PER_INCH


def _fill_page_info(doc: LoadedDocument) -> None:
    doc.info.pages = [
        PageInfo(
            number=p.number,
            width=round(p.width, 2),
            height=round(p.height, 2),
            unit=p.unit,
            has_text=bool(p.lines),
            format=p.format,
            problem=p.problem,
        )
        for p in doc.pages
    ]


def image_quality(image: Image.Image, rules: ScanQuality) -> dict[str, float]:
    """Readability of a scan whatever share of the sheet the drawing inks: contrast, sharpness and brightness.

    Contrast is how far the ink is from the paper: the median grey levels either side of the Otsu threshold, as
    eval/scan_quality.py measures them. Sharpness is the mean difference between neighbouring pixels on the ink and
    next to it. Both stay put on a sparse sheet, where the spread of grey over the whole sheet is mostly paper. The
    edges of the image, where the lid and the shadow of a scanner lie around the sheet, are left out.
    """
    gray = image.convert("L")
    if gray.width > rules.sample_width:
        gray = gray.resize((rules.sample_width, round(gray.height * rules.sample_width / gray.width)))
    cut = round(rules.margin * min(gray.size))
    gray = gray.crop((cut, cut, gray.width - cut, gray.height - cut))
    hist = gray.histogram()
    level = raster.otsu(hist)
    near = raster.ink_mask(gray, level).filter(ImageFilter.MaxFilter(3))
    steps = ImageChops.add(
        ImageChops.difference(gray, ImageChops.offset(gray, 1, 0)),
        ImageChops.difference(gray, ImageChops.offset(gray, 0, 1)),
    )
    sharpness = ImageStat.Stat(steps, near).mean[0] if near.getbbox() else 0.0
    contrast = _median(hist, level + 1, len(hist) - 1) - _median(hist, 0, level)
    return {
        "contrast": round(contrast, 2),
        "sharpness": round(sharpness, 2),
        "brightness": round(ImageStat.Stat(gray).mean[0], 2),
    }


def _median(hist: list[int], low: int, high: int) -> float:
    """The median grey level of the pixels from ``low`` to ``high``."""
    part = hist[low : high + 1]
    seen, half = 0, sum(part) / 2
    for i, count in enumerate(part):
        seen += count
        if seen >= half:
            return float(low + i)
    return float(high)


def is_blank(image: Image.Image, px_per_mm: float, rules: BlankSheet) -> bool:
    """Whether a page image holds nothing but paper: marks in no more than ``rules.max_cells`` cells of the sheet, a
    page number or a speck of dirt (plan item 4.1, eval/blank_sheets.py).

    The image is measured at ``rules.scale`` pixels per millimetre, whatever its own resolution and format, without the
    edges where the lid of a scanner, binding holes and the edge of a neighbouring sheet lie. A mark is dark detail
    narrower than ``rules.detail`` pixels of that copy against the paper around it, the image closed by a square of
    that size (a black top-hat): stains, the shadow of a fold, holes and an uneven scan are wider than any line, so
    they count as paper, while lines, letters and faint pencil stay marks. A drawing spreads its marks over the sheet:
    the frame, the title block, the views; dirt keeps to a few places. A dark image is no blank: its paper is not paper,
    and the quality of the scan decides.
    """
    factor = rules.scale / px_per_mm
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    gray = image.convert("L").resize(size, Image.Resampling.BOX)
    cut = round(rules.margin * rules.scale)
    if gray.width > 2 * cut and gray.height > 2 * cut:  # a page smaller than the margins is measured whole
        gray = gray.crop((cut, cut, gray.width - cut, gray.height - cut))
    if ImageStat.Stat(gray).median[0] < rules.min_paper:
        return False
    paper = gray
    for _ in range(rules.detail // 2):  # a closing by 3×3 steps: a k×k rank filter costs k² a pixel, a 3×3 one 9
        paper = paper.filter(ImageFilter.MaxFilter(3))
    for _ in range(rules.detail // 2):
        paper = paper.filter(ImageFilter.MinFilter(3))
    level = math.ceil(rules.min_darkness)
    marks = ImageChops.subtract(paper, gray).point(lambda v: raster.WHITE if v >= level else 0)
    side = round(rules.cell * rules.scale)
    cells = [
        marks.crop((x, y, min(marks.width, x + side), min(marks.height, y + side)))
        for x in range(0, marks.width, side)
        for y in range(0, marks.height, side)
    ]
    cells = [c for c in cells if c.width * c.height * 4 >= side * side]  # a sliver at the far edge is too small to tell
    if len(cells) < rules.min_cells:  # no sheet, a placeholder page or a small picture: it is measured whole
        return marks.histogram()[raster.WHITE] < rules.cell_marks * marks.width * marks.height
    marked = sum(c.histogram()[raster.WHITE] >= rules.cell_marks * c.width * c.height for c in cells)
    return marked <= rules.max_cells


def unreadable_reason(quality: dict[str, float], rules: ScanQuality) -> str | None:
    """Why the scan is unreadable, or None."""
    if not quality:
        return None
    if quality["contrast"] < rules.min_contrast:
        return "низкий контраст изображения"
    if quality["brightness"] < rules.min_brightness:
        return "слишком тёмное изображение"
    if quality["sharpness"] < rules.min_sharpness:
        return "изображение размыто"
    return None
