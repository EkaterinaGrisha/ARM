"""Annotations of the drawing field read by a model in fragments of the sheet (ADR-0034).

OCR finds few sizes with tolerances on a raster: the deviations are small, often in two rows, and it reads «26» of
«26+1». The model writes each annotation with its accuracy as a record, and the parser of the field makes parameters of
it. A record takes the region of the line of OCR it lies in or is alike to, and is dropped when that line is aside —
the title block or the technical requirements; with no such line its region is the fragment. A record on a line where
OCR already gave a parameter of its category is a second reading of the line: when it reads otherwise, it takes the
place of the parameter of OCR, keeps its region and counts as a conflict.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from PIL import Image

from kdcheck.config import Settings
from kdcheck.ingest.document import LoadedDocument, Page
from kdcheck.ingest.text import Line
from kdcheck.params.parameters import Parser
from kdcheck.schemas import Parameter
from kdcheck.vlm.client import VlmError

BBox = tuple[float, float, float, float]
Raster = tuple[Image.Image, tuple[float, float], float]


@dataclass
class Reading:
    added: list[Parameter] = field(default_factory=list)
    replaced: set[str] = field(default_factory=set)  # ids of parameters of OCR a second reading replaces
    unlocated: set[str] = field(default_factory=set)  # ids of parameters whose region is a fragment
    conflicts: list[tuple[str, str, str]] = field(default_factory=list)  # category, OCR, model
    failed: list[str] = field(default_factory=list)  # why a fragment was not read
    fatal: str | None = None  # the server stopped answering: no fragment after it was asked


def tiles(width: float, height: float, overlap: float) -> list[BBox]:
    """Four fragments of a page, two by two, each overlapping the next by ``overlap`` of the page."""
    xs = [(0.0, width * (0.5 + overlap / 2)), (width * (0.5 - overlap / 2), width)]
    ys = [(0.0, height * (0.5 + overlap / 2)), (height * (0.5 - overlap / 2), height)]
    return [(x0, y0, x1, y1) for y0, y1 in ys for x0, x1 in xs]


def _overlap(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def read(
    doc: LoadedDocument,
    page: Page,
    *,
    ask: Callable[[Image.Image], str],
    engine: tuple[str, str | None],
    rects: list[BBox],
    raster: Raster,
    parser: Parser,
    have: list[Parameter],
    aside: Callable[[Page, Line], bool],
    next_id: Callable[[], str],
    settings: Settings,
) -> Reading:
    """The parameters of the records ``ask`` gives for the fragments ``rects`` of ``page``, but those already in
    ``have``; ``engine`` is the model and its version, written into the region of each parameter it gave."""
    words = settings.dictionaries.latin_lookalikes
    fold = str.maketrans(words | dict.fromkeys("‐‑‒–—−", "-") | dict.fromkeys("Øø⌀", "") | {"×": "х"})

    def norm(text: str) -> str:
        return "".join(text.translate(fold).lower().replace("ё", "е").replace(",", ".").split())

    image, (ox, oy), scale = raster
    top, right = settings.forms.sheet.general_roughness_zone
    line_match = settings.models.vlm.field.line_match
    confidence = settings.ingest.confidence.vlm
    lines = [ln for ln in page.lines if not ln.vertical]
    boxes = [page.norm_bbox(ln.bbox) for ln in lines]
    read_by_ocr: dict[int, dict[str, dict[str, str]]] = defaultdict(lambda: defaultdict(dict))
    known = set()
    names = {p.id: p.name for p in have}
    for p in have:
        if p.source is None or p.source.page != page.number:
            continue
        known.add((p.category, norm(p.name)))
        if p.source.bbox is not None:
            cx, cy = (p.source.bbox[0] + p.source.bbox[2]) / 2, (p.source.bbox[1] + p.source.bbox[3]) / 2
            index = next((i for i, b in enumerate(boxes) if b[0] <= cx <= b[2] and b[1] <= cy <= b[3]), None)
            if index is not None:
                read_by_ocr[index][p.category][norm(p.name)] = p.id
    modelled: dict[int, set[str]] = defaultdict(set)  # line → categories the model gave on it
    reading = Reading()
    for k, rect in enumerate(rects):
        x0, y0, x1, y1 = rect
        crop = image.crop(((x0 - ox) / scale, (y0 - oy) / scale, (x1 - ox) / scale, (y1 - oy) / scale))
        try:
            answer = ask(crop)
        except VlmError as exc:
            if exc.fatal:  # this fragment and the rest of the page stay unread
                reading.fatal = str(exc)
                reading.failed += [str(exc)] * (len(rects) - k)
                break
            reading.failed.append(str(exc))
            continue
        except (OSError, ValueError, KeyError) as exc:  # one fragment lost, not the drawing
            reading.failed.append(f"{type(exc).__name__}: {exc}")
            continue
        for record in (r.strip(" |#*-\t") for r in answer.splitlines()):
            if not record:
                continue
            a = norm(record)
            near = [i for i, ln in enumerate(lines) if _overlap(ln.bbox, rect)]
            ((contained, ratio), index) = max(
                (((bool(a) and a in (b := norm(lines[i].text)), SequenceMatcher(None, a, b).ratio()), i) for i in near),
                default=((False, 0.0), -1),
            )
            located = index >= 0 and (contained or ratio >= line_match)
            if located and aside(page, lines[index]):
                continue
            bbox = lines[index].bbox if located else rect
            line = Line(text=record, bbox=bbox, size=lines[index].size if located else bbox[3] - bbox[1])
            cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
            general = cy < top * page.mm and cx > page.width - right * page.mm
            for param in parser.annotation(doc, page, line, next_id, general_zone=general):
                key = (param.category, norm(param.name))
                if located:
                    if param.category in modelled[index]:
                        continue  # read already in an overlapping fragment
                    modelled[index].add(param.category)
                    ocr = read_by_ocr[index][param.category]
                    if ocr and (key[1] in ocr or len(ocr) > 1):
                        continue  # read alike, or several of the category on the line to tell apart
                    if ocr:
                        [ocr_id] = ocr.values()
                        reading.conflicts.append((param.category, names[ocr_id], param.name))
                        reading.replaced.add(ocr_id)
                elif key in known:
                    continue
                known.add(key)
                if param.source is not None:
                    param.source = param.source.model_copy(
                        update={
                            "method": "vlm",
                            "confidence": confidence,
                            "engine": engine[0],
                            "engine_version": engine[1],
                        }
                    )
                param.confidence = confidence
                reading.added.append(param)
                if not located:
                    reading.unlocated.add(param.id)
    return reading
