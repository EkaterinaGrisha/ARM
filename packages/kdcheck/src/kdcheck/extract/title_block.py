"""Title block parsing (GOST 2.104): form 1 for drawings, form 2 for specifications.

The block is located by the column labels («Лит.», «Масса», «Масштаб», «Листов») and scaled by the distance
between them. Values are then read from cells by the form geometry of ``forms.yaml``, so parsing works the same way
for vector PDFs and recognized scans. :func:`cell_value` turns the text of a cell into its value by the same rules
whoever read the text: the PDF text layer, OCR or a vision-language model (ADR-0014).
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from kdcheck.config import ChangesTable, Forms, MarginColumns, TitleBlockTemplate
from kdcheck.ingest.document import LoadedDocument, Page
from kdcheck.ingest.text import BBox, Line, lines_confidence
from kdcheck.layout.raster import Placement
from kdcheck.normalize.designations import Designations
from kdcheck.schemas import Extracted, TitleBlock

Point = tuple[float, float]


@dataclass
class Geometry:
    form: int  # 1: drawing, 2: specification
    x0: float
    y0: float
    s: float  # page units per mm
    anchored: bool
    width: float  # mm
    height: float  # mm
    pad: float  # mm added around each cell
    angle: float = 0.0  # degrees: a scanned sheet turned on the glass, found by the ruled lines of the block

    @property
    def placement(self) -> Placement:
        return Placement(self.x0, self.y0, self.s, self.angle)

    def rect(self, cell: BBox, pad: float | None = None) -> BBox:
        """The page box of ``cell`` (mm from the top left corner of the block) with ``pad`` mm around it."""
        pad = self.pad if pad is None else pad
        x0, y0, x1, y1 = cell
        return self.placement.rect((x0 - pad, y0 - pad, x1 + pad, y1 + pad))

    @property
    def bbox(self) -> BBox:
        return self.rect((0, 0, self.width, self.height), pad=0)


_EDGE_NOISE = " |[]{}‚„`_~^*!?;:<>"  # what ruled lines and specks leave at the edges of a recognized name, never a name


def _key(word: str) -> str:
    return re.sub(r"[^а-яё]", "", word.lower())


def locate(page: Page, forms: Forms) -> Geometry | None:
    """Locate the title block on the page: on a page image by the ruled lines of its form, else by the column
    labels; None without either."""
    template = forms.title_block
    ruled = page.regions.block if page.regions is not None else None
    if ruled is not None and ruled.form in template.forms:
        p = ruled.placement
        return _placed(template, ruled.form, p.x0, p.y0, p.s, anchored=True, angle=p.angle)
    labels = template.label_words
    zone_x, zone_y = template.label_zone
    found: dict[str, list[Point]] = {}
    for line in page.lines:
        if line.vertical:
            continue
        for w in line.words:
            k = _key(w.text)
            if k in labels and w.cx > page.width * zone_x and w.cy > page.height * zone_y:
                found.setdefault(k, []).append((w.cx, w.cy))
    for form, spec in template.forms.items():
        hits = _best_row(found, spec.labels, tol=template.label_row_tolerance * page.mm)
        if len(hits) >= spec.min_labels or (spec.sufficient_label is not None and spec.sufficient_label in hits):
            return _geometry(page, template, form, hits)
    return None


def _best_row(found: dict[str, list[Point]], anchors: dict[str, Point], tol: float) -> dict[str, Point]:
    """Labels on one row; the row with the most matches wins."""
    best: dict[str, Point] = {}
    for key in anchors:
        for cx, cy in found.get(key, []):
            row = {key: (cx, cy)}
            for other in anchors:
                if other == key:
                    continue
                for ox, oy in found.get(other, []):
                    if abs(oy - cy) < tol and (ox - cx) * (anchors[other][0] - anchors[key][0]) > 0:
                        row[other] = (ox, oy)
                        break
            if len(row) > len(best):
                best = row
    return best


def _geometry(page: Page, template: TitleBlockTemplate, form: int, hits: dict[str, Point]) -> Geometry:
    anchors = template.forms[form].labels
    s = page.mm
    keys = sorted(hits, key=lambda k: anchors[k][0])
    if len(keys) >= 2:  # two labels give the scale
        a, b = keys[0], keys[-1]
        est = (hits[b][0] - hits[a][0]) / (anchors[b][0] - anchors[a][0])
        low, high = template.scale_range
        if low * s < est < high * s:
            s = est
    k = keys[-1]
    x0 = hits[k][0] - anchors[k][0] * s
    y0 = hits[k][1] - anchors[k][1] * s
    return _placed(template, form, x0, y0, s, anchored=True)


def _placed(
    template: TitleBlockTemplate, form: int, x0: float, y0: float, s: float, *, anchored: bool, angle: float = 0.0
) -> Geometry:
    height = template.forms[form].height
    return Geometry(form, x0, y0, s, anchored, template.width, height, template.cell_padding, angle)


def default_geometry(page: Page, forms: Forms, form: int = 1) -> Geometry:
    """The block where the form puts it: in the bottom right corner of the frame."""
    template, margin, s = forms.title_block, forms.sheet.frame_margin, page.mm
    x0 = page.width - (margin + template.width) * s
    y0 = page.height - (margin + template.forms[form].height) * s
    return _placed(template, form, x0, y0, s, anchored=False)


@dataclass
class LaterSheet:
    """Form 2a of a later sheet: where it sits, the designation of the document and the number of the sheet."""

    placement: Placement
    designation: Extracted | None
    sheet: Extracted | None

    def holds(self, line: Line, forms: Forms) -> bool:
        """Whether ``line`` lies in the block."""
        x0, y0, x1, y1 = self.placement.rect((0, 0, forms.title_block.width, forms.title_block.continuation.height))
        edge = forms.title_block.edge_tolerance * self.placement.s
        return x0 - edge <= line.cx <= x1 and y0 - edge <= line.cy <= y1


def later_sheet(doc: LoadedDocument, page: Page, forms: Forms, eskd: Designations) -> LaterSheet | None:
    """Form 2a on ``page``: on a page image by its ruled lines, on a page with a text layer by the label «Лист» over
    its sheet cell and a designation in its designation cell; None without either."""
    template = forms.title_block
    shape, row, pad = template.continuation, template.line_row_height, template.cell_padding
    ruled = page.regions.block if page.regions is not None else None
    if ruled is not None and ruled.form is not None:
        return None
    if ruled is not None and page.regions is not None:
        placement = ruled.placement
        got = page.regions.cells
    else:
        margin, s = forms.sheet.frame_margin, page.mm
        x0, y0 = page.width - (margin + template.width) * s, page.height - (margin + shape.height) * s
        placement = Placement(x0, y0, s, 0.0)

        def rect(cell: BBox) -> BBox:
            u0, v0, u1, v1 = cell
            return placement.rect((u0 - pad, v0 - pad, u1 + pad, v1 + pad))

        sx0, sy0, sx1, _ = shape.cells.sheet
        label = lines_in(page, rect((sx0, 0, sx1, sy0)), row)
        if not any(_key(w.text) == shape.sheet_label for ln in label for w in ln.words):
            return None
        got = {name: lines_in(page, rect(cell), row) for name, cell in shape.cells.model_dump().items()}
    candidates = [(ln, d) for ln in got.get("designation", []) for d, _, _ in eskd.find_designations(ln.text)]
    designation = None
    if candidates:
        ln, d = max(candidates, key=lambda c: c[0].size)
        designation = _extracted(doc, page, [ln], d)
    if ruled is None and designation is None:
        return None
    sheet_lines = got.get("sheet", [])
    sheet = _extracted(doc, page, sheet_lines, cell_value("sheet", _cell_text(sheet_lines, {shape.sheet_label}), eskd))
    return LaterSheet(placement, designation, sheet)


def lines_in(page: Page, rect: BBox, row_height: float, *, vertical: bool = False) -> list[Line]:
    """Lines centred in ``rect``, in reading order by rows ``row_height`` page units high."""
    x0, y0, x1, y1 = rect
    picked = [ln for ln in page.lines if ln.vertical == vertical and x0 <= ln.cx <= x1 and y0 <= ln.cy <= y1]
    return sorted(picked, key=lambda ln: (round(ln.cy / row_height), ln.bbox[0]))


def by_columns(lines: list[Line], row_height: float) -> list[Line]:
    """``lines`` in the reading order of a cell that may hold a fraction: the lines that overlap in width by more than
    half the narrower of the two make a column, read from the top; columns are read from the left. GOST 2.104 writes
    rolled stock in the material cell as the word of the sortament, then the profile over the grade, the word level
    with the bar between them; on a page image the box of the word may reach a little into that of a storey."""
    columns: list[list[Line]] = []
    for ln in sorted(lines, key=lambda ln: ln.bbox[0]):
        if columns:
            left, right = min(o.bbox[0] for o in columns[-1]), max(o.bbox[2] for o in columns[-1])
            if right - ln.bbox[0] > min(ln.bbox[2] - ln.bbox[0], right - left) / 2:
                columns[-1].append(ln)
                continue
        columns.append([ln])
    return [ln for column in columns for ln in sorted(column, key=lambda ln: (round(ln.cy / row_height), ln.bbox[0]))]


def _union(lines: list[Line]) -> BBox:
    return (
        min(ln.bbox[0] for ln in lines),
        min(ln.bbox[1] for ln in lines),
        max(ln.bbox[2] for ln in lines),
        max(ln.bbox[3] for ln in lines),
    )


def _extracted(
    doc: LoadedDocument, page: Page, lines: list[Line], value: str | int | None, confidence: float | None = None
) -> Extracted | None:
    if not lines or value in (None, ""):
        return None
    raw = " ".join(ln.text for ln in lines)
    confidence = confidence if confidence is not None else lines_confidence(lines)
    source = doc.source(page, _union(lines), raw, confidence, lines[0].engine)
    return Extracted(value=value, raw=raw, confidence=confidence, source=source)


def _bare(text: str, eskd: Designations) -> str:
    """The letters and digits of ``text``, Latin lookalikes made Cyrillic: a designation without its dots."""
    cyrillic: dict[str, str | int | None] = {**eskd.words.latin_lookalikes}
    return re.sub(r"[^0-9А-ЯЁ]", "", text.translate(str.maketrans(cyrillic)).upper())


def _cell_text(lines: list[Line], labels: Collection[str]) -> str:
    words = [w.text for ln in lines for w in ln.words if _key(w.text) not in labels]
    return " ".join(words).strip()


def cell_value(field: str, text: str, eskd: Designations, labels: Collection[str] = ()) -> str | int | None:
    """The value of the title block cell ``field`` in ``text``, without the column labels; None if there is none. The
    name and the material keep every word: no label stands in their cells, and «Лист» begins the name of a sheet part
    and the sortament of rolled stock."""
    words = text.split()
    if field == "name":  # a speck left of the name read as a letter or a quote, a line of the cell of its own
        return re.sub(eskd.words.name_mark, "", " ".join(words).strip(_EDGE_NOISE), count=1) or None
    if field == "material":
        return " ".join(words).strip(_EDGE_NOISE) or None
    text = " ".join(w for w in words if _key(w) not in labels)
    if field == "designation":
        found = eskd.find_designations(text)
        return found[0][0] if found else None
    if field == "mass":
        if re.search(eskd.words.see_table.pattern, text, re.IGNORECASE):
            return eskd.words.see_table.name
        m = re.search(r"\d+(?:[.,]\d+)?", text)
        return m.group(0) if m else None
    if field == "scale":
        m = re.search(r"\d+(?:[.,]\d+)?\s?:\s?\d+(?:[.,]\d+)?", text)
        if m:
            return m.group(0).replace(" ", "")
        digits = re.sub(r"[^\d,]", "", text.replace(".", ","))
        spelled = [scale for scale in eskd.words.scales if scale.replace(":", "") == digits]
        return spelled[0] if len(spelled) == 1 else None
    if field == "litera":
        m = re.search(r"[ПЭТОИАБ0OAБ]\s?\d?", text.upper())
        return eskd.normalize_litera(m.group(0)) if m else None
    if field in ("sheet", "sheets"):
        m = re.search(r"\d+", text)
        return int(m.group(0)) if m else None
    raise ValueError(f"unknown title block field {field}")


def parse(doc: LoadedDocument, page: Page, geom: Geometry, forms: Forms, eskd: Designations) -> TitleBlock:
    template = forms.title_block
    row, labels = template.line_row_height, template.label_words
    cells = template.forms[geom.form].cells.model_dump(exclude_none=True)
    tb = TitleBlock()
    got: dict[str, list[Line]] = {name: lines_in(page, geom.rect(cell), row) for name, cell in cells.items()}
    if page.regions is not None:  # the cells of a page image read one by one
        got |= page.regions.cells

    # Designation: the largest line with an ESKD designation in column 2
    des_lines = got["designation"]
    candidates = [(ln, d) for ln in des_lines for d, _, _ in eskd.find_designations(ln.text)]
    if not candidates:  # the designation sometimes sticks out of its cell
        wide = lines_in(page, geom.rect(template.designation_overflow), row)
        candidates = [(ln, d) for ln in wide for d, _, _ in eskd.find_designations(ln.text)]
    if candidates:
        ln, d = max(candidates, key=lambda c: c[0].size)
        tb.designation = _extracted(doc, page, [ln], d)
    elif (named := eskd.normalize_designation(Path(doc.info.file_name).stem, file_name=True)) is not None:
        # OCR loses the small dots between the groups of a designation, «АБВГ02131», and no grammar takes it: the
        # designation of the file name with the same characters is the one read
        forms_of = {_bare(d, eskd): d for d in (named.split()[0], named)}  # with its code «СБ» and without
        same = [(ln, forms_of[_bare(ln.text, eskd)]) for ln in des_lines if _bare(ln.text, eskd) in forms_of]
        if same:
            tb.designation = _extracted(doc, page, [same[0][0]], same[0][1])
            doc.info.notes.append("Точки обозначения в основной надписи потеряны при чтении и взяты из имени файла")

    name_lines = [ln for ln in got["name"] if not eskd.find_designations(ln.text)]
    tb.name = _extracted(doc, page, name_lines, cell_value("name", _cell_text(name_lines, ()), eskd))
    if "material" in got:
        got["material"] = by_columns(got["material"], row)
        tb.material = _extracted(
            doc, page, got["material"], cell_value("material", _cell_text(got["material"], ()), eskd)
        )
    for key in ("mass", "scale", "litera", "sheet", "sheets"):
        if key in got:
            value = cell_value(key, _cell_text(got[key], labels), eskd)
            setattr(tb, key, _extracted(doc, page, got[key], value))

    tb.revision = _revision(doc, page, geom, template.changes, row)
    margin = template.margin
    read = page.regions.cells if page.regions is not None else {}
    for key, label in (("archive_number", margin.archive_label), ("first_use", margin.first_use_label)):
        if lines := read.get(key):
            text = " ".join(ln.text for ln in lines)
            found = eskd.find_designations(text)
            setattr(tb, key, _extracted(doc, page, lines, found[0][0] if found else text.strip()))
        else:
            setattr(tb, key, _margin_value(doc, page, label, margin, eskd))
    return tb


def _revision(doc: LoadedDocument, page: Page, geom: Geometry, changes: ChangesTable, row: float) -> Extracted | None:
    """Last change number: the largest number in the «Изм.» column above the header row."""
    s = geom.s
    header_y = geom.placement.point(0, changes.header_y)[1]
    col = (geom.placement.point(changes.column[0], 0)[0], geom.placement.point(changes.column[1], 0)[0])
    for ln in lines_in(page, geom.rect(changes.label_area), row):
        for w in ln.words:
            if _key(w.text) == changes.label:
                header_y = w.cy
                col = (w.bbox[0] + changes.label_column[0] * s, w.bbox[0] + changes.label_column[1] * s)
                break
    best: tuple[int, Line] | None = None
    read = page.regions.cells.get("changes") if page.regions is not None else None  # the column of a page image
    for ln in page.lines if read is None else read:
        if ln.vertical or not (geom.y0 - changes.top_tolerance * s <= ln.cy < header_y - changes.header_gap * s):
            continue
        for w in ln.words:
            if col[0] <= w.cx <= col[1] and re.fullmatch(r"\d{1,3}", w.text):
                num = int(w.text)
                if best is None or num > best[0]:
                    best = (num, ln)
    if best is None:
        return None
    num, ln = best
    entry = [
        x
        for x in page.lines
        if not x.vertical
        and abs(x.cy - ln.cy) < changes.row_tolerance * s
        and x.bbox[0] < geom.x0 + changes.row_right * s
    ]
    if ln not in entry:  # read from the column on its own
        entry.append(ln)
    raw = " ".join(x.text for x in sorted(entry, key=lambda x: x.bbox[0]))
    return Extracted(
        value=num, raw=raw, source=doc.source(page, _union(entry), raw, lines_confidence(entry), ln.engine)
    )


def _margin_value(
    doc: LoadedDocument, page: Page, label_key: str, margin: MarginColumns, eskd: Designations
) -> Extracted | None:
    """Value of a vertical column in the left margin (archive number, first use)."""
    labels = [ln for ln in page.lines if ln.vertical and label_key in ln.text.lower()]
    for label in labels:
        lx0, ly0, lx1, ly1 = label.bbox
        best = None
        for ln in page.lines:
            if not ln.vertical or ln is label:
                continue
            if not (lx1 - margin.label_slack <= ln.bbox[0] <= lx1 + margin.value_reach * page.mm):
                continue
            overlap = min(ly1, ln.bbox[3]) - max(ly0, ln.bbox[1])
            if overlap > margin.min_overlap * min(ly1 - ly0, ln.bbox[3] - ln.bbox[1]):
                best = ln
                break
        if best is not None:
            value = eskd.find_designations(best.text)
            text = value[0][0] if value else best.text.strip()
            return Extracted(value=text, raw=best.text, source=doc.source(page, best.bbox, best.text, best.confidence))
    return None
