"""Title block cells read by a vision-language model (ADR-0014).

The GOST template of ``forms.yaml`` gives the rectangle of each cell. The model reads the text of that rectangle only,
and the text goes through the rules of the dictionaries of OCR text of the cell (:func:`kdcheck.ocr.cells.finish`) and
:func:`kdcheck.extract.title_block.cell_value`, so the cell is the evidence of the value. The model reads the cells the
rules left empty, and with ``verify`` every one, but not a cell that holds less ink than a digit: OCR found it empty,
and a value the model gives there is made up. A value the model reads the same as OCR gets the confidence
``ingest.confidence.agreed``: two readers agree. When its value differs from the one read before, the cell gets the
``conflict`` status and keeps the reading ``vlm.conflict`` names (ADR-0019): the model's, with the evidence of the
model, or the one read before; the other reading goes to the notes of the document. A value that closes a finding by
itself, «См. табл.» for the mass, read by the model alone in a cell the rules read empty, is a conflict too: it does not
close the finding.
"""

from __future__ import annotations

from PIL import Image

from kdcheck.config import Settings
from kdcheck.extract.title_block import Geometry, cell_value
from kdcheck.ingest.document import LoadedDocument, Page
from kdcheck.layout.raster import Turn
from kdcheck.normalize.designations import Designations
from kdcheck.ocr import cells as ocr_cells
from kdcheck.schemas import Extracted, SourceRef, TitleBlock
from kdcheck.vlm.client import VlmClient, VlmError

# The image the page was read from, where it sits on the page and page units per pixel, as ``page_raster`` gives.
Raster = tuple[Image.Image, tuple[float, float], float]


def read_cells(
    doc: LoadedDocument,
    page: Page,
    geom: Geometry,
    tb: TitleBlock,
    *,
    client: VlmClient,
    raster: Raster,
    settings: Settings,
    eskd: Designations,
) -> list[str]:
    """Read the cells of ``vlm.fields`` into ``tb``; return notes for the document.

    A reply the model gives in a wrong form costs one cell. A server that stops answering raises the fatal
    :class:`VlmError`, so the caller stops asking.
    """
    vlm = settings.models.vlm
    cells = settings.forms.title_block.forms[geom.form].cells
    labels = settings.forms.title_block.label_words
    notes: list[str] = []
    for field, label in vlm.fields.items():
        cell = getattr(cells, field)
        current: Extracted | None = getattr(tb, field)
        if cell is None or (current is not None and not vlm.verify):
            continue
        if current is None and page.regions is not None and field in page.regions.blank:
            continue
        rect = geom.rect(cell)
        try:
            text = client.read(_crop(raster, geom, cell), label)
        except VlmError as exc:
            if exc.fatal:
                raise
            notes.append(f"Ячейку «{label}» модель не прочитала: {exc}")
            continue
        text = ocr_cells.finish(field, text, settings)
        value = cell_value(field, text, eskd, labels)
        if value is None:
            continue
        if current is not None and _same(field, current.value, value, eskd):
            current.confidence = max(current.confidence or 0, settings.ingest.confidence.agreed)
            current.agreed = True
            continue
        confidence = settings.ingest.confidence.vlm
        source = SourceRef(
            document_id=doc.id,
            page=page.number,
            bbox=page.norm_bbox(rect),
            text=text,
            method="vlm",
            confidence=confidence,
            engine=vlm.model,
            engine_version=client.version,
        )
        read = Extracted(value=value, raw=text, confidence=confidence, source=source)
        if current is None:
            if _closes_a_finding(field, value, eskd):
                read.status = "conflict"
                notes.append(
                    f"Основная надпись, «{label}»: ячейка не прочитана, модель прочла «{value}»; "
                    "прочтение одной модели находку не снимает"
                )
            setattr(tb, field, read)
            continue
        note = f"Основная надпись, «{label}»: прочитано «{current.value}», модель прочла «{value}»"
        if vlm.conflict == "model":
            read.status, read.other_reading = "conflict", str(current.value)
            setattr(tb, field, read)
            notes.append(f"{note}; в отчёте — прочтение модели")
        else:
            current.status, current.other_reading = "conflict", str(value)
            notes.append(note)
    return notes


def _closes_a_finding(field: str, value: object, eskd: Designations) -> bool:
    """Whether the value of a cell closes a finding by itself: «См. табл.» for the mass makes the drawing a group one,
    which draws the variants without drawings of their own (GOST 2.113). A reading of the model alone, where the rules
    read nothing, is set against the empty cell as a conflict, so the finding stays, preliminary (Block 1)."""
    return field == "mass" and value == eskd.words.see_table.name


def _crop(raster: Raster, geom: Geometry, cell: tuple[float, float, float, float]) -> Image.Image:
    """The cell of the page image, straightened when the block was found turned with the sheet."""
    image, (ox, oy), scale = raster
    x0, y0 = (geom.x0 - ox) / scale, (geom.y0 - oy) / scale  # the corner of the block on the image
    s, pad = geom.s / scale, geom.pad
    box = (x0 + (cell[0] - pad) * s, y0 + (cell[1] - pad) * s, x0 + (cell[2] + pad) * s, y0 + (cell[3] + pad) * s)
    return Turn(pivot=(x0, y0), angle=geom.angle).crop(image.convert("L"), box)


def _same(field: str, a: object, b: object, eskd: Designations) -> bool:
    """Whether two values of a cell agree: both went through ``cell_value``, so only the writing may differ."""
    if field in ("name", "material"):
        return eskd.normalize_name(str(a)) == eskd.normalize_name(str(b))
    return str(a).replace(",", ".") == str(b).replace(",", ".")
