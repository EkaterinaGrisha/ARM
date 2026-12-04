"""Synthetic kits: a random product tree drawn as consistent specifications and drawings, with planted errors.

A kit comes from its seed (ADR-0013). A random tree of assemblies (:mod:`synth.product`) gives the documents: a
specification and an assembly drawing for each assembly, a drawing for each part made with one. Items in variants get
group documents of GOST 2.113: one drawing with a table of variants for all the variants of a part, and for a group
assembly a group specification by variant A or B and a group assembly drawing. Technical requirements come from
templates (:mod:`synth.requirements`). A share of the kits is drawn in the lettering of type B, the rest in type A.
Mutations (:mod:`synth.mutations`) then change the documents or their files, and each writes into the truth the
discrepancies and problem files it plants; they leave group documents alone. The files are drawn by
:mod:`synth.render`; a share of the documents come out as rasters or scans of one of three classes of quality
(:mod:`synth.degrade`), each with a seed of its own in the truth. With ``--sheet-files`` a share of the kits keeps its
rasters and scans of several sheets one sheet per file, «(N)» at the end of the name, as the kits of ARM do; the truth
knows such a document by the file of its first sheet and lists the file of each sheet (ADR-0017). The stress corpus
scans the same kits through Augraphy instead (:mod:`synth.stress`).

    uv run python -m synth.kits data/synth/kits --kits 20 --seed 1

writes ``kit_001/`` … with ``kit_001_truth.json`` … next to them, and ``corpus.json`` with what each kit holds.
"""

from __future__ import annotations

import argparse
import dataclasses
import itertools
import json
import random
import re
import sys
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from synth import degrade, mutations, requirements, vocab
from synth.model import (
    SEE_TABLE,
    Change,
    Container,
    Drawing,
    FontType,
    Group,
    Kind,
    Output,
    Packing,
    Quality,
    Row,
    Spec,
    Variant,
)
from synth.product import Numbering, Part, Shape, Unit, grow
from synth.render import (
    APART,
    GROUP_NAME_WIDTH,
    NAME_WIDTH,
    STACKED,
    Box,
    draw_drawing,
    draw_spec,
    draw_text_document,
    spec_lines,
    text_width,
    wrap,
)
from synth.truth import (
    CaptureRecord,
    DrawingTruth,
    ExpectedDiscrepancy,
    KitTruth,
    OtherTruth,
    SpecTruth,
    last_change,
    page_key,
)
from synth.vocab import Param


@dataclass(frozen=True)
class Structures:
    """Shares of the structures of documents that the test kits of ARM showed and the core of the freeze missed (the
    plan, 26.11). Each is drawn from a stream of the kit of its own, so a kit without them is drawn as before they
    came; all zero, none is drawn. ``mutations`` is the chance of each mutation of ``mutations.STRUCTURES`` in a kit
    with mutations, drawn apart from the rest as well."""

    model: float = 0.0  # kits designated by model, «К4Т12-5010101», with «СП» after that of a specification
    letters: float = 0.0  # assemblies of such a kit with a pair of parts told apart by a letter, «-А» and «-Б»
    # assemblies combined with their specification on A4 under its designation, of those whose table fits A4; the
    # rest of them, and the larger ones, by the shares that follow
    combined: float = 0.0
    field: float = 0.0  # assemblies whose specification is a table on the field of the assembly drawing
    pages: float = 0.0  # assemblies whose specification follows the assembly drawing in its PDF
    mirrored: float = 0.0  # parts with a mirror variant «-10» shown on the drawing of the base part
    shortened: float = 0.0  # of the rows of such variants, those that write «-10» below the base row
    apart: float = 0.0  # kits that write the number of each item of the requirements apart from its text
    stacked: float = 0.0  # kits that write «IT14/2» in two storeys
    sortament: float = 0.0  # drawings of steel parts whose material is rolled stock, written as a fraction
    sheet_names: float = 0.0  # flat parts named from the word «Лист», «Лист опорный»
    lengths: float = 0.0  # single parts whose variants «-10», «-20» of other lengths their drawing shows in a table
    calibrated: float = 0.0  # rolled stock written with a Roman numeral or «h11»
    coded: float = 0.0  # assemblies whose «Прочие изделия» write the code of the maker as the designation
    plating6: float = 0.0  # platings of zinc 6 µm thick, «Ц6.хр», where OCR takes the 6 for «б»
    archive_letters: float = 0.0  # kits whose inventory numbers start with the code of the organization
    terms: float = 0.0  # parts named by a word one pair of confused letters turns into another word
    mutations: float = 0.0


NONE = Structures()
# the structures of the review of test, as often as the kits of ARM show them or so that a corpus of 150 kits plants
# each at least 30 times
TEST_REVIEW = Structures(
    model=0.5,
    letters=0.5,
    combined=0.7,
    field=0.25,
    pages=0.2,
    mirrored=0.12,
    shortened=0.4,
    apart=0.3,
    stacked=0.4,
    sortament=0.4,
    mutations=0.8,
)
# with the structures of the real kits of 02.12 (the plan) as well, so that a corpus of 150 kits holds each of them and
# the mutation of the tables at least 30 times
REAL_REVIEW = dataclasses.replace(
    TEST_REVIEW,
    sheet_names=0.3,
    lengths=0.06,
    calibrated=0.15,
    coded=0.3,
    plating6=0.5,
    archive_letters=0.3,
    terms=0.15,
)
MAX_TABLE = {"A4": 12, "A3": 20}  # lines of a specification that a table on the field of such a sheet holds
KIT_LITERAS = ("О", "О1", "А")  # each has a stage below it, for the mutations that lower a litera
LAYOUTS = ("split", "flat", "tree")  # folders: specifications apart from drawings, none, one per assembly
NAMINGS = ("designation name", "designation", "designation_name")  # how file names are made
QUALITIES: tuple[Quality, ...] = ("good", "fair", "poor")  # classes of a raster or a scan, equally often
TYPE_B_SHARE = 0.5  # of the kits drawn in the lettering of type B
# what a scanner writes, and what CAD exports to pixels; a picture holds one page
SCAN_CONTAINERS: tuple[Container, ...] = ("pdf", "pdf", "pdf", "jpg", "tiff")
RASTER_CONTAINERS: tuple[Container, ...] = ("pdf", "pdf", "png", "tiff", "jpg")
SUFFIXES = {"pdf": ".pdf", "jpg": ".jpg", "png": ".png", "tiff": ".tif"}


@dataclass
class Kit:
    """The documents of a kit before they become files, the files after, and the truth about both."""

    name: str
    seed: int
    rng: random.Random
    org: str
    litera: str
    numbering: Numbering
    root: Unit
    layout: str
    naming: str
    scan_share: float
    raster_share: float
    specs: dict[str, Spec] = field(default_factory=dict)  # by the designation of the assembly
    more_specs: list[Spec] = field(default_factory=list)  # another specification under a designation already used
    texts: list[Spec] = field(default_factory=list)  # text documents on form 2, as an explanatory note «… ПЗ»
    drawings: list[Drawing] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)  # by the path in the kit, once drawn
    expected: list[ExpectedDiscrepancy] = field(default_factory=list)
    problem_files: dict[str, str] = field(default_factory=dict)
    unread: set[str] = field(default_factory=set)  # paths of documents the check cannot read, so no fields to find
    drawn: dict[str, dict[str, Box]] = field(default_factory=dict)  # where the values of each file are drawn
    captures: dict[str, CaptureRecord] = field(default_factory=dict)  # how the rasters and scans were made, by path
    mutations: list[str] = field(default_factory=list)
    touched: set[str] = field(default_factory=set)  # designations a mutation has used: one mutation each
    scan_rng: random.Random = field(default_factory=random.Random)  # the seed of each raster and scan
    capture: degrade.Capturer = degrade.capture  # what makes the rasters and scans
    font_type: FontType = "A"  # the lettering of GOST 2.304 all documents of the kit are drawn in
    sheet_files: bool = False  # rasters and scans of several sheets kept one sheet per file, as ARM keeps them
    capture_sheets: degrade.SheetCapturer = degrade.capture_sheets  # what makes them
    # the files of each document kept one sheet per file, by the path of the document: file → its sheet
    sheet_paths: dict[str, dict[str, int]] = field(default_factory=dict)
    structures: Structures = field(default_factory=Structures)
    shapes: random.Random = field(default_factory=random.Random)  # the stream the structures are drawn from
    tt_apart: bool = False
    stacked: bool = False
    archive_letters: bool = False
    spec_code: str = ""  # what the title block of each specification writes after its designation
    packed: dict[str, Packing] = field(default_factory=dict)  # assemblies whose specification goes with their drawing

    def expect(self, kind: str, designation: str, rule_id: str | None, mutation: str) -> None:
        self.expected.append(
            ExpectedDiscrepancy(type=kind, designation=designation, rule_id=rule_id, mutation=mutation)
        )

    def units(self) -> list[Unit]:
        """Assemblies whose specification is in the kit."""
        return [u for u in self.root.walk() if u.designation in self.specs]

    def drawing(self, designation: str) -> Drawing | None:
        return next((d for d in self.drawings if d.designation == designation), None)

    def free_units(self) -> list[Unit]:
        """Assemblies whose specification is in the kit, single ones that no mutation has used; not those whose
        specification goes with their drawing, which the mutations of ``mutations.STRUCTURES`` take."""
        return [
            u
            for u in self.units()
            if u.designation not in self.touched and not u.variants and u.designation not in self.packed
        ]

    def free_parts(self, *, vector: bool = False, sheet_files: bool = False) -> list[tuple[Unit, Part, Drawing]]:
        """Parts with a drawing of their own that no mutation has used, in assemblies whose specification is in the
        kit: a group drawing covers several designations, and the mutations plant errors in one, as the drawing of a
        part that shows a variant of it does. A drawing kept one sheet per file is left to the mutations that ask for
        it with ``sheet_files``, and passes ``vector`` then."""
        found = []
        for unit in self.units():
            for part in unit.parts:
                drawing = self.drawing(part.designation)
                if drawing is None or part.group or part.shown or part.designation in self.touched:
                    continue
                if drawing.output.sheet_files and not sheet_files:
                    continue
                if vector and drawing.output.kind != "vector" and not drawing.output.sheet_files:
                    continue
                found.append((unit, part, drawing))
        return found

    def path(self, unit: Unit, designation: str, name: str, suffix: str, *, specification: bool = False) -> str:
        """Where a document of ``unit`` lies in the kit, by the layout and the naming of the kit."""
        stem = {
            "designation name": f"{designation} {name}",
            "designation": designation,
            "designation_name": f"{designation}_{name.replace(' ', '_')}",
            "model": f"{designation.replace(' ', '')} - {name}",  # «К4Т12-5010100СБ - Рама»
        }[self.naming]
        if self.layout == "flat":
            folder = PurePosixPath()
        elif self.layout == "split":
            folder = PurePosixPath("Спецификации" if specification else "Чертежи")
        else:
            chain = []
            node: Unit | None = unit
            while node is not None:
                chain.append(f"{node.designation} {node.name}")
                node = node.parent
            folder = PurePosixPath(*reversed(chain))
        return (folder / f"{stem}{suffix}").as_posix()

    def shape(self) -> None:
        """The structures of the tree, before its documents: flat parts named from «Лист», pairs of parts told apart by
        a letter in a kit designated by model, then mirror variants «-10» of single parts and variants of other
        lengths, which their base drawing shows."""
        s, shapes = self.structures, self.shapes
        # the structures of 02.12 by streams of their own: a kit without them is drawn as before they came
        names, lengths = random.Random(f"sheet_names {self.seed}"), random.Random(f"lengths {self.seed}")
        terms, coded = random.Random(f"terms {self.seed}"), random.Random(f"coded {self.seed}")
        self.archive_letters = random.Random(f"archive_letters {self.seed}").random() < s.archive_letters
        self.tt_apart = shapes.random() < s.apart
        self.stacked = shapes.random() < s.stacked
        if self.numbering.scheme == "model":
            self.spec_code = shapes.choice(("СП", " СП"))
        for unit in self.root.walk():
            if unit.variants:
                continue
            for part in unit.parts:
                if part.kind.sketch == "bracket" and not part.group and names.random() < s.sheet_names:
                    part.name = names.choice(vocab.SHEET_NAMES)
                elif part.kind.sketch in vocab.TERM_NAMES and not part.group and terms.random() < s.terms:
                    part.name = terms.choice(vocab.TERM_NAMES[part.kind.sketch])
            if coded.random() < s.coded:
                items = coded.sample(vocab.CODED_ITEMS, coded.randint(1, 3))
                unit.coded = [(code, name, coded.randint(1, 4)) for code, name in items]
            single = [p for p in unit.parts if not p.no_drawing and not p.group]
            if self.numbering.scheme == "model" and single and shapes.random() < s.letters:
                part = shapes.choice(single)
                pair = Part(f"{part.designation}-Б", vocab.sided(part.name, front=True), part.kind, part.qty)
                part.designation, part.name = f"{part.designation}-А", vocab.sided(part.name, front=False)
                unit.parts.insert(unit.parts.index(part) + 1, pair)
            for part in [p for p in unit.parts if not p.no_drawing and not p.group and not p.designation[-1].isalpha()]:
                if shapes.random() >= s.mirrored:
                    continue
                name = part.name if shapes.random() < 0.5 else f"{part.name} (зеркально)"
                numbers = (10,) if shapes.random() < 0.8 else (10, 20)
                part.shown = [
                    Part(f"{part.designation}-{n}", name, part.kind, part.qty, group=part.designation) for n in numbers
                ]
                for variant in part.shown:
                    variant.shown_on = part.designation
                at = unit.parts.index(part) + 1
                unit.parts[at:at] = part.shown
            plain = [p for p in unit.parts if not p.no_drawing and not p.group and not p.shown]
            for part in [p for p in plain if not p.designation[-1].isalpha()]:
                if lengths.random() >= s.lengths:
                    continue
                part.lengths = True
                part.shown = [
                    Part(f"{part.designation}-{n}", part.name, part.kind, part.qty, group=part.designation)
                    for n in range(10, 10 * (1 + lengths.randint(1, 4)), 10)
                ]
                for variant in part.shown:
                    variant.shown_on = part.designation
                at = unit.parts.index(part) + 1
                unit.parts[at:at] = part.shown

    def make_documents(self) -> None:
        for unit in self.root.walk():
            # a group document and a drawing with a table of lengths take A3 for the table
            sb_format = "A4" if len(unit.parts) + len(unit.units) <= 3 and not unit.variants else "A3"
            formats = {
                p.designation: "A3" if p.group or p.lengths else self.rng.choice(p.kind.formats)
                for p in unit.parts
                if not p.no_drawing
            }
            spec = self._spec(unit, sb_format, formats)
            self.specs[unit.designation] = spec
            self.drawings.append(self._assembly_drawing(unit, sb_format, spec))
            groups: dict[str, list[Part]] = {}
            for part in unit.parts:
                if part.shown_on:  # on the drawing of its base part
                    continue
                if part.group:
                    groups.setdefault(part.group, []).extend([part, *part.alternatives])
                elif not part.no_drawing:
                    drawing = self.part_drawing(unit, part, formats[part.designation])
                    if part.shown:
                        self._show(drawing, part)
                    self.drawings.append(drawing)
            for members in groups.values():
                self.drawings.append(self.part_drawing(unit, members[0], "A3", variants=members))

    def _show(self, drawing: Drawing, part: Part) -> None:
        """The mirror variants of ``part`` on its drawing: an inscription at the top of the field, «X – изображено;
        X-10 зеркальное изображение.», or a table of variants with the same mass, which stays in the title block.
        Variants of other lengths go in a table «№ | Обозначение | L, мм», the mass of the base part in the title block.
        """
        if part.lengths:
            letter, low, high = part.kind.variable
            values = sorted(
                random.Random(f"lengths {self.seed} {part.designation}").sample(
                    range(low, high + 1, 5), 1 + len(part.shown)
                )
            )
            drawing.variants = [
                Variant(v.designation, _suffix(v.designation, part.designation), drawing.mass, {letter: str(value)})
                for v, value in zip([part, *part.shown], values, strict=True)
            ]
            drawing.numbered = True
            return
        if self.shapes.random() < 0.7:
            drawing.note = [
                f"{part.designation} – изображено;",
                *(f"{v.designation} зеркальное изображение." for v in part.shown),
            ]
        else:
            drawing.variants = [
                Variant(part.designation, "", drawing.mass),
                *(Variant(v.designation, _suffix(v.designation, part.designation), drawing.mass) for v in part.shown),
            ]

    def pack(self) -> None:
        """Specifications that go with the assembly drawing, once the documents are made: combined with it on A4,
        as a table on its field, or on the pages after it in its PDF. Such a specification lists no assembly drawing
        in «Документация», as the kits of ARM do, and its table fits the sheet; one on the pages after the drawing
        needs a file of several pages. A table on the field makes the drawing the document of the specification, so
        the row of the assembly above it writes the format of the drawing (GOST 2.106, 3.6)."""
        s = self.structures
        listed = [r for spec in self.specs.values() for r in spec.rows if r.section == "Сборочные единицы"]
        for unit in self.root.walk():
            sb = self.drawing(f"{unit.designation} СБ")
            if unit.variants or sb is None:
                continue
            spec = self.specs[unit.designation]
            combined, roll = self.shapes.random(), self.shapes.random()
            rows = [r for r in spec.rows if r.designation != sb.designation]
            lines = spec_lines(dataclasses.replace(spec, rows=rows))
            paged = sb.output.kind == "vector" or sb.output.container in ("pdf", "tiff")
            if combined < s.combined and lines <= MAX_TABLE["A4"]:
                sb.packing, sb.fmt, sb.title = "combined", "A4", unit.designation
            elif roll < s.field and lines <= MAX_TABLE[sb.fmt]:
                sb.packing = "field"
            elif roll < s.field + s.pages and paged:
                sb.packing = "pages"
            else:
                continue
            spec.rows[:] = rows
            spec.output = sb.output
            sb.spec = spec
            self.packed[unit.designation] = sb.packing
            if sb.packing == "field":
                for row in (r for r in listed if r.designation == unit.designation):
                    row.fmt = vocab.FORMAT_NAMES[sb.fmt]

    def weigh(self) -> None:
        """Each assembly drawing gets the mass of what its specification lists (GOST 2.104, column 5): its parts and
        assemblies, each mass times its quantity, and a twentieth of the mass it was drawn with for its standard and
        purchased items. A group drawing keeps «См. табл.»; a row without a drawing or a mass adds nothing. Runs
        after the mutations of the documents, so a row they add or drop is weighed too."""
        shown = {v.designation: p.designation for u in self.root.walk() for p in u.parts for v in p.shown}
        for unit in reversed(list(self.root.walk())):
            spec, sb = self.specs.get(unit.designation), self.drawing(f"{unit.designation} СБ")
            if spec is None or sb is None or unit.variants or sb.mass == SEE_TABLE:
                continue
            total = _kg(sb.mass) / 20
            for row in spec.rows:
                if row.section not in ("Детали", "Сборочные единицы") or not row.designation or not row.qty.isdigit():
                    continue
                designation = shown.get(row.designation, row.designation)  # a mirror variant weighs as its base
                drawn = self.drawing(f"{designation} СБ") or self.drawing(designation)
                if drawn is not None and drawn.mass and drawn.mass != SEE_TABLE:
                    total += int(row.qty) * _kg(drawn.mass)
            sb.mass = f"{total:.2f}".replace(".", ",")

    def _spec(self, unit: Unit, sb_format: str, formats: dict[str, str]) -> Spec:
        """The specification of ``unit``; of a group assembly, a group one by variant A or B of GOST 2.113."""
        group: Group = ("A" if self.rng.random() < 0.5 else "B") if unit.variants else ""
        width = GROUP_NAME_WIDTH if group == "B" else NAME_WIDTH

        def named(item: str) -> str:  # long names take several lines, as a CAD system wraps them
            return wrap(item, width, font=self.font_type)

        positions = (str(n) for n in itertools.count(1))
        rows = [Row("Документация", vocab.FORMAT_NAMES[sb_format], "", f"{unit.designation} СБ", "Сборочный чертёж")]
        for sub in unit.units:
            rows += [Row("Сборочные единицы", "А4", next(positions), d, sub.name, str(sub.qty)) for d in sub.held]
        variable = []  # variant A: the parts that the variants hold in variants of their own
        for part in unit.parts:
            if part.alternatives and group == "A":
                variable.append(part)
                continue
            rows.append(self._part_row(part, formats, next(positions), named))
            # variant B: the variants of a part share its position, each in its column of quantities
            rows += [self._part_row(p, formats, "", named) for p in part.alternatives]
        standard = [(item, [qty]) for item, qty in unit.standard]
        if group == "B":
            standard = sorted(standard + unit.varied)
        for item, quantities in standard:
            rows.append(Row("Стандартные изделия", "", next(positions), "", named(item), str(quantities[0])))
        for item, qty in unit.other:
            rows.append(Row("Прочие изделия", "", next(positions), "", named(item), str(qty)))
        for code, item, qty in unit.coded:
            rows.append(Row("Прочие изделия", "", next(positions), code, named(item), str(qty)))
        for item, amount, measure in unit.materials:
            rows.append(Row("Материалы", "", next(positions), "", named(item), amount, measure))
        if group == "A":
            rows += self._variable_data(unit, variable, formats, positions, named)
        elif group == "B":
            _by_variant(rows, unit)
        if group:
            _shorten(rows)
        shown = {v.designation: p.designation for p in unit.parts for v in p.shown}
        for previous, row in itertools.pairwise(rows):  # «-10» below its base row, or below another variant of it
            base = shown.get(row.designation)
            if base and previous.designation.startswith(base) and self.shapes.random() < self.structures.shortened:
                row.written = _suffix(row.designation, base)
        output = self._output(pages=None)
        return Spec(
            self.path(
                unit, f"{unit.designation}{self.spec_code}", unit.name, SUFFIXES[output.container], specification=True
            ),
            unit.designation,
            unit.name,
            litera=self.litera,
            changes=self._changes(),
            rows=rows,
            archive=self._archive(unit.designation),
            first_use=unit.parent.designation if unit.parent else "",
            output=output,
            font_type=self.font_type,
            group=group,
            variants=list(unit.variants),
            code=self.spec_code,
        )

    def _part_row(
        self, part: Part, formats: dict[str, str], pos: str, named: Callable[[str], str], variant: str = ""
    ) -> Row:
        if part.no_drawing:  # GOST 2.106 writes «БЧ» in the format column; some write it in the note as well
            fmt, note = "БЧ", "БЧ" if self.rng.random() < 0.5 else ""
        else:  # the variants of a part are on its group drawing
            fmt, note = vocab.FORMAT_NAMES[formats[part.group or part.designation]], ""
        return Row("Детали", fmt, pos, part.designation, named(part.name), str(part.qty), note, variant=variant)

    def _variable_data(
        self,
        unit: Unit,
        parts: list[Part],
        formats: dict[str, str],
        positions: Iterator[str],
        named: Callable[[str], str],
    ) -> list[Row]:
        """Variant A, GOST 2.113, 5.5.1: after the constant data, what each variant holds, under its designation.
        The items of the base variant go on with the positions, and the other variants hold theirs in the same ones."""
        numbers = [next(positions) for _ in parts]
        standard = [(item, quantities, next(positions)) for item, quantities in unit.varied]
        rows = []
        for k, variant in enumerate(unit.variants):
            for part, pos in zip(parts, numbers, strict=True):
                rows.append(self._part_row(part.alternatives[k - 1] if k else part, formats, pos, named, variant))
            for item, quantities, pos in standard:
                rows.append(Row("Стандартные изделия", "", pos, "", named(item), str(quantities[k]), variant=variant))
        return rows

    def _assembly_drawing(self, unit: Unit, fmt: str, spec: Spec) -> Drawing:
        rng = self.rng
        designation = f"{unit.designation} СБ"

        def position(word: str) -> str | None:  # of the first purchased item or material whose name starts so
            return next((r.pos for r in spec.rows if r.pos and not r.designation and r.name.startswith(word)), None)

        bearings = any(r.name.startswith("Подшипник") for r in spec.rows)
        items = requirements.assembly(rng, position("Болт"), bearings, position("Масло"))
        positions = [str(i) for i in range(1, min(5, len(unit.units) + len(unit.parts)) + 1)]
        output = self._output(pages=1)
        mass = _mass(rng, 2, 60)
        variants = []
        if unit.variants:  # a group assembly drawing: the mass of each variant in its table
            masses = [mass, *(_mass(rng, 2, 60) for _ in unit.variants[1:])]
            variants = [Variant(v, _suffix(v, unit.designation), m) for v, m in zip(unit.variants, masses, strict=True)]
            mass = SEE_TABLE
        return Drawing(
            self.path(unit, designation, unit.name, SUFFIXES[output.container]),
            designation,
            unit.name,
            fmt=fmt,
            mass=mass,
            scale=rng.choice(("1:1", "1:2", "1:4")),
            litera=self.litera,
            changes=self._changes(),
            archive=self._archive(unit.designation),
            first_use=unit.parent.designation if unit.parent else "",
            requirements=self._wrapped(items),
            annotations=[f"Ø{rng.randrange(80, 320, 5)}", *positions],
            sketch="assembly",
            output=output,
            assembly=True,
            font_type=self.font_type,
            variants=variants,
            tt_apart=self.tt_apart,
            stacked=self.stacked,
        )

    def _wrapped(self, items: list[requirements.Requirement]) -> list[str]:
        """The texts of ``items`` with line breaks, each line within the 185 mm of the column after its number."""
        width = 185 - (APART if self.tt_apart else text_width(f"{len(items)}. ", font=self.font_type))
        return [wrap(item.text, width, font=self.font_type) for item in items]

    def part_drawing(self, unit: Unit, part: Part, fmt: str, variants: list[Part] | None = None) -> Drawing:
        """The drawing of ``part`` of ``unit``: its title block, technical requirements and field, and their truth.

        With ``variants``, a group drawing of all of them: the field gives the letter of the dimension that changes,
        the table of variants its value and the mass of each variant, and the title block «См. табл.» for the mass.
        """
        rng, kind = self.rng, part.kind
        material = rng.choice(kind.materials)
        items = requirements.part(rng, kind, material)
        own = random.Random(f"plating6 {self.seed} {part.designation}")
        if own.random() < self.structures.plating6:
            thin = own.choice(("Ц6.хр", "Ц6хр"))
            items = [_thinner(r, thin) for r in items]
        annotations = rng.sample(kind.annotations, min(len(kind.annotations), rng.randint(3, 5)))
        roughness = rng.choice(kind.general_roughness)
        keyed = [(p, f"requirement:{i}") for i, r in enumerate(items) for p in r.params]
        keyed += [(p, f"annotation:{j}") for j, a in enumerate(annotations) for p in a.params]
        keyed.append((Param("roughness", roughness), "general_roughness"))
        more_sheets: list[list[str]] = []
        if rng.random() < 0.15:
            for number in range(2, 2 + (1 if rng.random() < 0.7 else 2)):
                notes = rng.sample(kind.annotations, min(len(kind.annotations), rng.randint(2, 3)))
                keyed += [(p, f"sheet{number}:annotation:{j}") for j, a in enumerate(notes) for p in a.params]
                more_sheets.append([a.text for a in notes])
        output = self._output(pages=1 + len(more_sheets))
        mass = _mass(rng, 0.05, 25)
        texts, table = [a.text for a in annotations], []
        if variants:
            letter, low, high = kind.variable
            values = sorted(rng.sample(range(low, high + 1, 5), len(variants)))
            base = float(mass.replace(",", "."))
            for member, value in zip(variants, values, strict=True):
                weight = f"{base * value / values[0]:.2f}".replace(".", ",")
                table.append(
                    Variant(
                        member.designation, _suffix(member.designation, part.designation), weight, {letter: str(value)}
                    )
                )
            texts.append(letter)
            mass = SEE_TABLE
        written = material.text
        if self.shapes.random() < self.structures.sortament:
            written = vocab.sortament(kind.sketch, material, self.shapes) or written
        own = random.Random(f"calibrated {self.seed} {part.designation}")
        if own.random() < self.structures.calibrated:
            written = vocab.calibrated(kind.sketch, material, own) or written
        return Drawing(
            self.path(unit, part.designation, part.name, SUFFIXES[output.container]),
            part.designation,
            part.name,
            fmt=fmt,
            material=written,
            mass=mass,
            scale=rng.choice(("1:1", "1:2", "2:1")),
            litera=self.litera,
            changes=self._changes(),
            archive=self._archive(part.designation),
            first_use=unit.designation,
            requirements=self._wrapped(items),
            annotations=texts,
            # a third of the drawings by designation, not by ``rng``: the rest of the kit stays as it was drawn
            vertical=[1] if zlib.crc32(part.designation.encode()) % 3 == 0 else [],
            general_roughness=roughness,
            sketch=kind.sketch,
            output=output,
            expected_params=[p for p, _ in keyed],
            param_keys=[k for _, k in keyed],
            more_sheets=more_sheets,
            font_type=self.font_type,
            variants=table,
            tt_apart=self.tt_apart,
            stacked=self.stacked,
        )

    def _archive(self, designation: str) -> str:
        """The inventory number of a document: digits from its designation, after the code of the organization in a
        kit that writes it so, «АБВГ-5311»."""
        if self.archive_letters:
            return f"{self.org}-{zlib.crc32(designation.encode()) % 9000 + 1000}"
        return _archive(designation)

    def _changes(self) -> list[Change]:
        count = self.rng.choice((0, 0, 1, 2))
        return [
            Change(n, f"{self.org}.И.{self.rng.randint(100, 999):04d}-25", f"{self.rng.randint(1, 12):02d}.25")
            for n in range(count, 0, -1)
        ]

    def _output(self, pages: int | None) -> Output:
        """Vector, or by the shares of the kit a scan or a raster of a class at random; a picture only for one page,
        and ``pages`` is none for a specification, which is paginated as it is drawn."""
        roll = self.rng.random()
        if roll >= self.scan_share + self.raster_share:
            return Output()
        kind: Kind = "scan" if roll < self.scan_share else "raster"
        containers = SCAN_CONTAINERS if kind == "scan" else RASTER_CONTAINERS
        if pages != 1:
            containers = tuple(c for c in containers if c in ("pdf", "tiff"))
        container, quality = self.rng.choice(containers), self.rng.choice(QUALITIES)
        if self.sheet_files and pages != 1:  # the same draws, so the rest of the kit stays as it is
            return Output(kind, "jpg", quality, sheet_files=True)
        return Output(kind, container, quality)

    def draw(self) -> None:
        """Draw every document into ``files``; rasters and scans take their seeds from a stream of their own. A
        specification drawn with its assembly drawing has no file of its own; the boxes of one on the pages after the
        drawing are kept with «spec:» before their keys."""
        for spec in [*self.specs.values(), *self.more_specs]:
            if self.specs.get(spec.designation) is spec and spec.designation in self.packed:
                continue
            boxes = self.drawn.setdefault(spec.file, {})
            self.put(spec.file, draw_spec(spec, boxes=boxes), spec.output, boxes)
        for text in self.texts:
            boxes = self.drawn.setdefault(text.file, {})
            self.put(text.file, draw_text_document(text, boxes=boxes), text.output, boxes)
        for drawing in self.drawings:
            boxes = self.drawn.setdefault(drawing.file, {})
            spec_boxes: dict[str, Box] = {}
            pdf = draw_drawing(drawing, boxes=boxes, spec_boxes=spec_boxes)
            boxes.update({f"spec:{key}": box for key, box in spec_boxes.items()})
            self.put(drawing.file, pdf, drawing.output, boxes, drawing.dropped_sheet)

    def put(self, path: str, pdf: bytes, output: Output, boxes: dict[str, Box], dropped: int = 0) -> None:
        """The file of a document, or with ``output.sheet_files`` a file per sheet: «(N)» after the name, as ARM names
        them, and one sheet keeps the name as it is; the file of sheet ``dropped`` is left out."""
        if not output.sheet_files:
            self.files[path] = self.pixels(path, pdf, output, boxes)
            return
        sheets, self.captures[path] = self.capture_sheets(pdf, output, self.scan_rng.getrandbits(32), boxes)
        if len(sheets) == 1:
            self.files[path] = sheets[0]
            return
        stem = PurePosixPath(path)
        named = {stem.with_name(f"{stem.stem}({n}){stem.suffix}").as_posix(): n for n in range(1, len(sheets) + 1)}
        self.sheet_paths[path] = {name: n for name, n in named.items() if n != dropped}
        for name, n in self.sheet_paths[path].items():
            self.files[name] = sheets[n - 1]

    def pixels(self, path: str, pdf: bytes, output: Output, boxes: dict[str, Box]) -> bytes:
        """``pdf`` as ``output`` asks: as is, or captured by the degrader of the kit, boxes moved with the sheets."""
        if output.kind == "vector":
            return pdf
        data, self.captures[path] = self.capture(pdf, output, self.scan_rng.getrandbits(32), boxes)
        return data

    def truth(self) -> KitTruth:
        documents: dict[str, SpecTruth | DrawingTruth | OtherTruth] = {}
        for text in self.texts:
            revision = last_change(text.changes)
            documents[text.file] = OtherTruth(
                designation=text.designation, name=text.name, litera=text.litera, revision=revision
            )
        docs: list[Spec | Drawing] = [*self.specs.values(), *self.more_specs, *self.drawings]
        for doc in docs:
            if (path := doc.file) in self.unread:
                continue
            if isinstance(doc, Spec) and self.specs.get(doc.designation) is doc and doc.designation in self.packed:
                continue  # with its assembly drawing
            drawn, capture = self.drawn.get(path) or {}, self.captures.get(path)
            if isinstance(doc, Spec):
                made: SpecTruth | DrawingTruth = SpecTruth.of(doc, drawn, capture)
            elif doc.spec is not None and doc.packing == "pages":
                own = {k: v for k, v in drawn.items() if not k.startswith("spec:")}
                rest = {k.removeprefix("spec:"): v for k, v in drawn.items() if k.startswith("spec:")}
                made = DrawingTruth.of(doc, own, capture)
                spec = SpecTruth.of(doc.spec, rest, capture)
                first = min(page for page, _ in rest.values())
                documents[page_key(path, first)] = spec.model_copy(
                    update={"pages": list(range(first, first + spec.sheets))}
                )
                made = made.model_copy(update={"pages": list(range(1, first))})
            else:
                made = DrawingTruth.of(doc, drawn, capture)
            if sheets := self.sheet_paths.get(path):  # a document kept one sheet per file is known by its first
                made = made.model_copy(update={"sheet_files": sheets})
                path = min(sheets, key=sheets.__getitem__)
            documents[path] = made
        return KitTruth(
            root=self.root.designation,
            documents=dict(sorted(documents.items())),
            discrepancies=self.expected,
            problem_files=dict(sorted(self.problem_files.items())),
            seed=self.seed,
            mutations=self.mutations,
            structures=self.structure_counts(),
        )

    def structure_counts(self) -> dict[str, int]:
        """How many times each structure of :class:`Structures` stands in the kit as drawn: the kit designated by
        model, the pairs told apart by a letter, the specifications by how they go with their drawing, the mirror
        variants by inscription and by table and the rows that write them «-10», the variants of other lengths in their
        table, and the drawings whose name, requirements or material take the structures of writing."""
        counts: Counter[str] = Counter()
        counts["model"] = self.numbering.scheme == "model"
        counts.update(self.packed.values())
        designations = {d.designation for d in self.drawings}
        counts["letters"] = sum(d.endswith("-Б") and f"{d[:-1]}А" in designations for d in designations)
        for drawing in self.drawings:
            counts["mirror_note"] += sum(" зеркальное изображение" in line for line in drawing.note)
            if drawing.variants and drawing.mass != SEE_TABLE:  # a group drawing writes «См. табл.»
                counts["lengths" if drawing.numbered else "mirror_table"] += len(drawing.variants) - 1
            counts["sheet_names"] += drawing.name.startswith("Лист")
            counts["terms"] += any(drawing.name in names for names in vocab.TERM_NAMES.values())
            counts["calibrated"] += bool(re.search(r"-(I|II|III|IV)-|h11", drawing.material))
            counts["plating6"] += any("Ц6" in r for r in drawing.requirements)
            counts["archive_letters"] += self.archive_letters
            counts["apart"] += drawing.tt_apart and bool(drawing.requirements)
            counts["stacked"] += drawing.stacked and any(STACKED.search(r) for r in drawing.requirements)
            counts["sortament"] += "\n" in drawing.material
        for spec in self.specs.values():
            counts["coded"] += sum(r.section == "Прочие изделия" and bool(r.designation) for r in spec.rows)
            counts["archive_letters"] += self.archive_letters
        counts["shortened"] = sum(
            bool(r.written) for s in self.specs.values() if not s.group for r in s.rows if r.designation
        )
        return {k: int(v) for k, v in sorted(counts.items()) if v}

    def write(self, out: Path) -> KitTruth:
        """Write the files to ``out/<name>/`` and the truth to ``out/<name>_truth.json``."""
        folder = out / self.name
        for path, data in sorted(self.files.items()):
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        truth = self.truth()
        truth.write(out / f"{self.name}_truth.json")
        return truth


def _suffix(designation: str, base: str) -> str:
    """How a table of variants writes ``designation`` below the base one: «-01»; the base one in full."""
    return designation.removeprefix(base) if designation != base else ""


def _by_variant(rows: list[Row], unit: Unit) -> None:
    """Variant B, GOST 2.113, 5.5.2: the quantity of each row on each variant in a column of its own, «×» for a
    document. A part of one variant stands in its column only; a standard item may stand in each by another number.
    The single column of quantities stays empty."""
    held = {
        p.designation: unit.variants[k]
        for part in unit.parts
        if part.alternatives
        for k, p in enumerate([part, *part.alternatives])
    }
    varied = dict(unit.varied)
    for row in rows:
        if row.section == "Документация":
            row.quantities = dict.fromkeys(unit.variants, "×")
        elif row.designation in held:
            row.quantities = {held[row.designation]: row.qty}
        elif (name := row.name.replace("\n", " ")) in varied and not row.designation:
            row.quantities = dict(zip(unit.variants, map(str, varied[name]), strict=True))
        else:
            row.quantities = dict.fromkeys(unit.variants, row.qty)
        row.qty = ""


def _shorten(rows: list[Row]) -> None:
    """GOST 2.113, 5.3: in a group specification a row right below one of the same base designation, in the same
    section of the same data, writes only the number of its variant, «-01», and leaves the format to the full row."""
    previous = ("", "", "")
    for row in rows:
        base = re.sub(r"-\d{2}$", "", row.designation)
        if row.designation and (base, row.section, row.variant) == previous and row.designation != base:
            row.written, row.fmt = row.designation.removeprefix(base), ""
        elif row.designation:
            previous = (base, row.section, row.variant)


def _thinner(item: requirements.Requirement, thin: str) -> requirements.Requirement:
    """``item`` with its zinc plating of 9 or 15 µm made ``thin``, in its text and in its parameter."""
    for thick in ("Ц9.хр", "Ц15.хр"):
        if thick in item.text:
            params = tuple(p._replace(name=thin) if p.name == thick else p for p in item.params)
            return requirements.Requirement(item.text.replace(thick, thin), params)
    return item


def _archive(designation: str) -> str:
    """An archive number made from the designation, as the demo kit makes them: «5311-001»."""
    return f"{designation[-10:-6]}-{designation[-3:]}"


def _mass(rng: random.Random, low: float, high: float) -> str:
    return f"{rng.uniform(low, high):.2f}".replace(".", ",")


def _kg(mass: str) -> float:
    return float(mass.replace(",", "."))


def build(
    seed: int,
    mutation_ids: list[str],
    *,
    name: str = "kit",
    scan_share: float = 0.1,
    raster_share: float = 0.05,
    capture: degrade.Capturer = degrade.capture,
    type_b_share: float = TYPE_B_SHARE,
    sheet_files_share: float = 0.0,
    structures: Structures = NONE,
) -> Kit:
    """A kit from ``seed`` with the mutations ``mutation_ids`` planted, those that find a target in it.

    ``scan_share`` and ``raster_share`` of the documents come out as scans and as rasters, made by ``capture``; a kit
    is drawn in the lettering of type B with the chance ``type_b_share``, which leaves the rest of the kit as it is.
    With the chance ``sheet_files_share`` the kit keeps its rasters and scans of several sheets one sheet per file, as
    the kits of ARM do; the chance is drawn apart from the kit, so the kit is the same either way but for those files.
    ``structures`` come from a stream of their own as well; a kit designated by model is another kit, though.
    """
    rng = random.Random(seed)
    shapes = random.Random(f"structures {seed}")
    depth = rng.randint(2, 4)
    # The structured scheme numbers two levels of assemblies below the product, so deeper trees use the classifier.
    scheme = "structured" if depth <= 3 and rng.random() < 0.5 else "classifier"
    org = rng.choice(vocab.ORG_CODES)
    if shapes.random() < structures.model:
        scheme, org = "model", shapes.choice(vocab.MODEL_CODES)
    numbering = Numbering(org, scheme, rng)
    root = grow(rng, numbering, Shape(depth))
    litera, layout, naming = rng.choice(KIT_LITERAS), rng.choice(LAYOUTS), rng.choice(NAMINGS)
    if scheme == "model":
        naming = "model"
    font_type: FontType = "B" if rng.random() < type_b_share else "A"
    kit = Kit(
        name,
        seed,
        rng,
        org,
        litera,
        numbering,
        root,
        layout,
        naming,
        scan_share,
        raster_share,
        scan_rng=random.Random(seed + 1),
        capture=capture,
        font_type=font_type,
        sheet_files=random.Random(f"sheet files {seed}").random() < sheet_files_share,
        structures=structures,
        shapes=shapes,
    )
    kit.shape()
    kit.make_documents()
    kit.pack()
    planned = [mutations.CATALOG[m] for m in mutation_ids]
    for mutation in planned:
        if mutation.stage == "documents" and mutation.plant(kit):
            kit.mutations.append(mutation.id)
    kit.weigh()
    for mutation in planned:
        if mutation.stage == "masses" and mutation.plant(kit):
            kit.mutations.append(mutation.id)
    kit.draw()
    for mutation in planned:
        if mutation.stage == "files" and mutation.plant(kit):
            kit.mutations.append(mutation.id)
    return kit


def corpus(
    out: Path,
    kits: int,
    seed: int,
    *,
    per_kit: tuple[int, int] = (2, 6),
    clean_every: int = 5,
    scan_share: float = 0.1,
    raster_share: float = 0.05,
    capture: degrade.Capturer = degrade.capture,
    sheet_files_share: float = 0.0,
    apart_share: float = 0.3,
    structures: Structures = NONE,
) -> list[KitTruth]:
    """``kits`` kits from ``seed``: every ``clean_every``-th one clean, the others with mutations in turn.

    The mutations come from the catalog shuffled and taken in turn, so each one is planted about as often. The
    rasters and scans are made by ``capture``; the kits and the seeds of their documents do not depend on it. A share
    ``sheet_files_share`` of the kits keeps rasters and scans of several sheets one sheet per file (:func:`build`).
    A mutation of ``mutations.APART`` goes into a kit with mutations with the chance ``apart_share``, drawn apart, so
    the others go where they went before it came; with ``structures``, so does each one of ``mutations.STRUCTURES``
    with the chance ``structures.mutations``.
    """
    rng = random.Random(seed)
    queue: list[str] = []
    truths = []
    summary = []
    for index in range(1, kits + 1):
        ids: list[str] = []
        if index % clean_every:
            for _ in range(rng.randint(*per_kit)):
                if not queue:
                    queue = [m for m in mutations.CATALOG if m not in mutations.APART + mutations.STRUCTURES]
                    rng.shuffle(queue)
                if (candidate := queue.pop()) not in ids:
                    ids.append(candidate)
            chance = random.Random(f"apart {seed} {index}")
            ids += [m for m in mutations.APART if chance.random() < apart_share]
            chance = random.Random(f"structures {seed} {index}")
            ids += [m for m in mutations.STRUCTURES if chance.random() < structures.mutations]
        kit = build(
            seed * 1000 + index,
            ids,
            name=f"kit_{index:03d}",
            scan_share=scan_share,
            raster_share=raster_share,
            capture=capture,
            sheet_files_share=sheet_files_share,
            structures=structures,
        )
        truths.append(kit.write(out))
        summary.append(
            {
                "kit": kit.name,
                "seed": kit.seed,
                "mutations": kit.mutations,
                "files": len(kit.files),
                "documents": len(truths[-1].documents),
                "discrepancies": len(kit.expected),
                "problem_files": len(kit.problem_files),
                "sheet_files": sum(len(files) for files in kit.sheet_paths.values()),
                "captures": dict(sorted(Counter(c.group for c in kit.captures.values()).items())),
                **({"structures": truths[-1].structures} if truths[-1].structures else {}),
            }
        )
    manifest = {"generator": "synth.kits", "seed": seed, "kits": summary}
    (out / "corpus.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return truths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synth.kits", description="Синтетические комплекты КД с ошибками")
    parser.add_argument("out", help="папка корпуса, например data/synth/kits")
    parser.add_argument("--kits", type=int, default=20, help="число комплектов")
    parser.add_argument("--seed", type=int, default=1, help="сид корпуса")
    parser.add_argument("--clean-every", type=int, default=5, help="каждый n-й комплект — без ошибок")
    parser.add_argument("--scan-share", type=float, default=0.1, help="доля документов-сканов")
    parser.add_argument("--raster-share", type=float, default=0.05, help="доля растровых документов без сканирования")
    parser.add_argument(
        "--sheet-files", type=float, default=0.0, help="доля комплектов, где растры лежат по листу в файле с «(N)»"
    )
    parser.add_argument(
        "--test-structures",
        action="store_true",
        help="структуры документов из разборов test и реальных комплектов (REAL_REVIEW)",
    )
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    truths = corpus(
        out,
        args.kits,
        args.seed,
        clean_every=args.clean_every,
        scan_share=args.scan_share,
        raster_share=args.raster_share,
        sheet_files_share=args.sheet_files,
        structures=REAL_REVIEW if args.test_structures else NONE,
    )
    planted = sum(len(t.discrepancies) for t in truths)
    print(f"Комплектов: {len(truths)}, заложено расхождений: {planted}. Корпус: {out}", file=sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
