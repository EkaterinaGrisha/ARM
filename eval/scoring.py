"""What counts as a correct extraction (plan item 2.4): one rule for every metric of ``eval/``.

The rule in words is in eval/gold/README.md, «Что считается верным извлечением». Text values are equal when they are
equal after :func:`norm`. A parameter of the truth is found when the core gives a parameter of the same category whose
name, qualifier or source text holds the name of the truth, one found parameter to one of the truth
(:func:`match_parameters`); its value is right when every number, the unit and the IT grade the truth gives are the
same (:func:`value_right`). The region of a value is right when it points to the box of the truth and to no other
(:func:`region_right`).
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Protocol

from kdcheck.config import load_settings
from synth.truth import page_key

# What looks the same on the sheet but differs as typed: Latin letters like Cyrillic ones (configs/dictionaries.yaml),
# dashes, quotes and the sign «×» of a thread pitch, which a labelling types as «x». The diameter sign is left out:
# OCR often drops it, and the size and the field name the dimension.
FOLD = str.maketrans(
    load_settings().dictionaries.latin_lookalikes
    | {"×": "х"}
    | dict.fromkeys("‐‑‒–—−", "-")
    | dict.fromkeys("«»“”„", '"')
    | dict.fromkeys("Øø⌀", "")
)


def norm(value: object) -> str:
    """The value as compared: without case, «ё», decimal comma, spaces, Latin lookalikes, dashes, quotes, «Ø»."""
    if value is None:
        return ""
    text = str(value).translate(FOLD).lower().replace("ё", "е").replace(",", ".")
    return re.sub(r"\s+", "", text)


class Wanted(Protocol):
    """A parameter of the truth: ``synth.truth.ParameterTruth``."""

    category: str
    name: str
    value: float | None
    value_min: float | None
    value_max: float | None
    unit: str | None
    it_grade: int | None


class Found(Wanted, Protocol):
    """A parameter of the report: ``kdcheck.schemas.Parameter``."""

    qualifier: str | None
    text: str


def found(want: Wanted, got: Found) -> bool:
    """Whether ``got`` is the parameter ``want``: the same category, the name of the truth in its name, qualifier or
    source text."""
    return got.category == want.category and norm(want.name) in norm(f"{got.name} {got.qualifier or ''} {got.text}")


def match_parameters(wanted: Sequence[Wanted], got: Sequence[Found]) -> list[int | None]:
    """For each parameter of the truth, the index of the found parameter matched to it, or None: one to one,
    in order."""
    used: set[int] = set()
    matches: list[int | None] = []
    for want in wanted:
        index = next((i for i, g in enumerate(got) if i not in used and found(want, g)), None)
        if index is not None:
            used.add(index)
        matches.append(index)
    return matches


def has_value(want: Wanted) -> bool:
    """Whether the truth gives a number, a unit or an IT grade to check."""
    return any(v is not None for v in (want.value, want.value_min, want.value_max, want.unit, want.it_grade))


def _same(a: float | None, b: float | None) -> bool:
    return a is None if b is None else a is not None and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def value_right(want: Wanted, got: Found) -> bool:
    """Whether the numbers, the unit and the IT grade of ``got`` are those of the truth; those the truth leaves out
    do not count."""
    pairs = [(want.value, got.value), (want.value_min, got.value_min), (want.value_max, got.value_max)]
    numbers = all(_same(g, w) for w, g in pairs if w is not None)
    unit = want.unit is None or norm(want.unit) == norm(got.unit)
    grade = want.it_grade is None or want.it_grade == got.it_grade
    return numbers and unit and grade


Region = tuple[int, tuple[float, float, float, float]]  # the page from 1 and x0, y0, x1, y1 as shares of the page


def _centre(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def _holds(bbox: tuple[float, float, float, float], point: tuple[float, float]) -> bool:
    return bbox[0] <= point[0] <= bbox[2] and bbox[1] <= point[1] <= bbox[3]


def region_problem(want: Region, got: Region | None, others: Sequence[Region]) -> str | None:
    """Why the region ``got`` the report gives for a value is not the box ``want`` of the truth, or None when it is:
    on the same page, it holds the centre of ``want`` and the centre of no other box of the document, ``others``.
    The second condition tells a region of the value from one of the whole title block or of the page."""
    if got is None:
        return "нет области"
    if got[0] != want[0]:
        return "другая страница"
    if not _holds(got[1], _centre(want[1])):
        return "не там, где значение"
    if any(page == got[0] and box != want[1] and _holds(got[1], _centre(box)) for page, box in others):
        return "захватывает другое значение"
    return None


def region_right(want: Region, got: Region | None, others: Sequence[Region]) -> bool:
    """Whether the region ``got`` points to the box ``want`` of the truth and to no other, :func:`region_problem`."""
    return region_problem(want, got, others) is None


def interval(units: Sequence[tuple[int, int]], rounds: int = 2000, seed: int = 20261124) -> list[float] | None:
    """95 % bootstrap interval of the share hits / all, resampling whole units, documents or kits: the values of one
    unit are not independent, one misread line shifts several of them. None when no unit has a value."""
    kept = [u for u in units if u[1]]
    if not kept:
        return None
    rng = random.Random(seed)
    shares = []
    for _ in range(rounds):
        sample = [rng.choice(kept) for _ in kept]
        shares.append(sum(h for h, _ in sample) / sum(n for _, n in sample))
    shares.sort()
    return [shares[int(0.025 * rounds)], shares[int(0.975 * rounds) - 1]]


TREE_SECTIONS = ("Сборочные единицы", "Детали")


def _quantity(text: str) -> float | None:
    try:
        return float(text.replace(",", ".").strip())
    except ValueError:
        return None


def documents_by_key(report: Any, truth: Any = None) -> dict[str, str]:
    """The id of each document of a report by its key in a truth: the path of its file, «path#page=N» for one that
    starts on page N of the file after another document (ADR-0035). A truth that keeps one document a file, as the gold
    of ``arm-3`` keeps the specification after the assembly drawing in its PDF, names by the path the document of the
    kind it labels when the file holds one."""
    found: dict[str, str] = {}
    for d in report.documents:
        found.setdefault(page_key(d.path, d.first_page or 1), d.id)
    if truth is not None:
        kinds = {d.id: d.kind for d in report.documents}
        for key, doc in truth.documents.items():
            if key in found and kinds[found[key]] != doc.kind:
                same = [d.id for d in report.documents if d.path == key and d.kind == doc.kind]
                found[key] = same[0] if same else found[key]
    return found


def tree(nodes: Iterable[Any], specs: Iterable[Any], normalize: Callable[[str], str | None]) -> dict[str, Any]:
    """The edges «assembly → position» of a report tree against the specifications of a truth: the designation of
    the assembly, of the position and its quantity. The truth gives the rows of «Сборочные единицы» and «Детали» that
    have a designation, the report the assembly and part nodes; only the assemblies whose specification the truth
    labels count, so a truth of a sample is measured on the sample. ``normalize`` brings a designation of the truth to
    the form of the report, the assembly without its document code."""
    want: dict[tuple[str, str], float | None] = {}
    for spec in specs:
        parent = normalize(spec.designation)
        for row in spec.rows:
            child = normalize(row.designation) if row.designation and row.section in TREE_SECTIONS else None
            if parent and child:
                want[(parent, child)] = _quantity(row.qty)
    parents = {p for p, _ in want}
    got: dict[tuple[str, str], float | None] = {}

    def walk(children: Iterable[Any], parent: str | None) -> None:
        for node in children:
            if parent in parents and node.designation and node.kind in ("assembly", "part"):
                got[(parent, node.designation)] = node.quantity
            walk(node.children, node.designation if node.kind == "assembly" else None)

    walk(nodes, None)
    found = [k for k in want if k in got]
    checked = [k for k in found if want[k] is not None]
    by_parent = {
        p: [sum(1 for k in found if k[0] == p), sum(1 for k in want if k[0] == p), sum(1 for k in got if k[0] == p)]
        for p in sorted(parents)
    }
    return {
        "edges": len(want),
        "report_edges": len(got),
        "found": len(found),
        "quantity_checked": len(checked),
        "quantity_right": sum(1 for k in checked if got[k] is not None and math.isclose(got[k], want[k])),
        "by_parent": by_parent,
    }
