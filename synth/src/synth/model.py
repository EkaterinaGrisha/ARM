"""Documents of a synthetic kit as data: what the renderer draws and the ground truth describes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from synth.vocab import Param

Kind = Literal["vector", "raster", "scan"]
Container = Literal["pdf", "jpg", "png", "tiff"]
Quality = Literal["", "good", "fair", "poor", "unreadable"]
FontType = Literal["A", "B"]  # the drafting lettering of GOST 2.304: type A or type B
Group = Literal["", "A", "B"]  # a group specification of GOST 2.113 by variant A or B; empty for a single one
# How the specification of an assembly is drawn with its assembly drawing: combined with it on A4 under the designation
# of the specification (GOST 2.106, 1.4), as a table on its field above the title block, or on the pages after it in
# one PDF; empty for a specification on sheets of its own
Packing = Literal["", "combined", "field", "pages"]


SEE_TABLE = "См. табл."  # what a group drawing writes for a mass that changes from variant to variant, GOST 2.113


@dataclass
class Change:
    number: int
    notice: str
    date: str


@dataclass
class Output:
    """How a document goes into the kit: a vector PDF, or pixels rasterized from the file or scanned from paper.

    ``quality`` is the class of :mod:`synth.degrade` the pixels come from; empty for the light scans of the demo kit.
    ``sheet_files`` keeps the pixels one sheet per file, «(N)» at the end of the name, as the kits of ARM keep rasters.
    """

    kind: Kind = "vector"
    container: Container = "pdf"
    quality: Quality = ""
    sheet_files: bool = False


@dataclass
class Variant:
    """A row of the table of variants of a group drawing (GOST 2.113, 4.1): the designation of the variant, as the
    row writes it, and its variable data by the column of the table."""

    designation: str  # in full: «АБВГ.715211.003-01»
    written: str  # «-01» after the first row of the base designation, 4.1.12
    mass: str
    data: dict[str, str] = field(default_factory=dict)  # variable dimensions: {"L": "340"}


@dataclass
class Drawing:
    file: str
    designation: str
    name: str
    fmt: str = "A3"
    material: str = ""
    mass: str = ""
    scale: str = "1:1"
    litera: str = "О1"
    changes: list[Change] = field(default_factory=list)
    archive: str = ""
    first_use: str = ""
    requirements: list[str] = field(default_factory=list)  # a long item takes several lines, split by line breaks
    annotations: list[str] = field(default_factory=list)
    vertical: list[int] = field(default_factory=list)  # annotations written up the page, along a vertical line
    general_roughness: str = ""
    sketch: str = "disc"
    output: Output = field(default_factory=Output)
    assembly: bool = False
    # expected parameters for the quality metrics
    expected_params: list[Param] = field(default_factory=list)
    # where each expected parameter is drawn, as the renderer keys it: «requirement:0», «annotation:2»,
    # «sheet2:annotation:0», «general_roughness»; none for parameters written by hand
    param_keys: list[str] = field(default_factory=list)
    more_sheets: list[list[str]] = field(default_factory=list)  # annotations of the sheets after the first
    missing_sheets: int = 0  # last sheets left out of the file, though the title block counts them
    dropped_sheet: int = 0  # a sheet whose file is left out of the kit, for a document kept one sheet per file
    font_type: FontType = "A"
    variants: list[Variant] = field(default_factory=list)  # the table of variants of a group drawing
    numbered: bool = False  # the table is «№ | Обозначение | L, мм», «-10» in the middle of its column
    title: str = ""  # the designation the title block writes when it is not ``designation``: «X» of a combined one
    spec: Spec | None = None  # the specification drawn with this assembly drawing, as ``packing`` says
    packing: Packing = ""
    note: list[str] = field(default_factory=list)  # lines at the top of the field: «X-10 зеркальное изображение.»
    tt_apart: bool = False  # the number of each item of the requirements in a column of its own, left of the text
    stacked: bool = False  # «±IT14/2» of the requirements written with the fraction in two storeys

    @property
    def sheets(self) -> int:
        """Sheets of the document, as its title block says."""
        return 1 + len(self.more_sheets)


@dataclass
class Row:
    section: str
    fmt: str = ""
    pos: str = ""
    designation: str = ""
    name: str = ""
    qty: str = ""
    note: str = ""
    variant: str = ""  # variant A: the variant whose variable data hold the row; empty for the constant data
    quantities: dict[str, str] = field(default_factory=dict)  # variant B: by variant, «×» for a document
    written: str = ""  # the designation as the row writes it when GOST 2.113, 5.3 shortens it: «-01»


@dataclass
class Spec:
    file: str
    designation: str
    name: str
    litera: str = "О1"
    changes: list[Change] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    archive: str = ""  # the columns of the left margin
    first_use: str = ""
    output: Output = field(default_factory=Output)
    font_type: FontType = "A"
    group: Group = ""
    variants: list[str] = field(default_factory=list)  # a group specification: its variants, the base one first
    text: list[str] = field(default_factory=list)  # a text document on form 2, «… ПЗ»: its lines, and no rows
    code: str = ""  # what a maker writes after the designation in the title block, with its space: «СП», « СП»

    @property
    def title(self) -> str:
        """The designation as the title block writes it."""
        return f"{self.designation}{self.code}"
