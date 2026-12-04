"""The held-out corpora: synthetic kits for one measurement after the rules freeze, never for tuning (ADR-0013).

The kits of ``eval/synth_kits.py`` with seed 1 tune the rules, so their numbers are numbers of tuning. A held-out
corpus is built the same way, by :func:`synth.kits.corpus` with the same shares of scans, rasters and kits kept one
sheet per file, but from a seed of its own and with as many kits as it takes for each mandatory type of discrepancy of
the case to be planted at least ``min_planted`` times. It is built once, from a generator committed to git, and frozen
by its manifest: the sha256 of every file, the parameters, the commit and the sha256 of the generator, the versions the
files depend on, and what was planted. The manifest goes into git, the files stay in ``data/``.

Version 1 of 25.11 holds the kits of the freeze and was measured once on its tag. Version 2 adds the structures of
documents of the review of test (``synth.kits.TEST_REVIEW``) and the mutations that break them, each standing and
planted at least ``min_structures`` times; its manifest is frozen before the core fixed by that review runs on it
(the plan, item 2 of 26.11). Version 3 adds the structures of the real kits of 02.12 (``synth.kits.REAL_REVIEW``):
flat parts named «Лист …», variants of other lengths in a table «№ | Обозначение | L, мм» and the mutation that drops
a row of it, rolled stock with a Roman numeral or «h11», items of «Прочие изделия» under the code of their maker,
platings «Ц6.хр», inventory numbers with the code of the organization and names one pair of confused letters turns into
another word; «IT14/2» in two storeys is drawn as the sheets of ARM draw it. Each version keeps the files it was built
with: the generator they came from is the one of the commit in its manifest.

    uv run python -m synth.heldout build data/synth/heldout-v3 --version v3
    uv run python -m synth.heldout verify data/synth/heldout-v3 --version v3
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.metadata
import json
import platform
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from synth import kits, mutations
from synth.stress import SOURCE, digests, source_digest

MANIFEST = Path("eval") / "heldout_corpus.json"  # from the root of the repository, where the commands run
MANIFEST_V2 = Path("eval") / "heldout_v2_corpus.json"
MANIFEST_V3 = Path("eval") / "heldout_v3_corpus.json"
MANDATORY = ("missing_drawing", "orphan_drawing", "name_mismatch", "duplicate_designation", "revision_mismatch")
LIBRARIES = ("pillow", "numpy", "pypdfium2", "reportlab", "pydantic")  # what the files of the kits depend on
# the structures each kit counts (KitTruth.structures) that a corpus of version 2 must hold; «model» counts kits
STRUCTURES = (
    "model",
    "letters",
    "combined",
    "field",
    "pages",
    "mirror_note",
    "mirror_table",
    "shortened",
    "apart",
    "stacked",
    "sortament",
    "sheet_names",
    "lengths",
    "calibrated",
    "coded",
    "plating6",
    "archive_letters",
    "terms",
)
# the share of synth.kits.Structures that draws a structure or a mutation named otherwise; a corpus whose share of it
# is 0 does not hold it
SHARE_OF = {"mirror_note": "mirrored", "mirror_table": "mirrored", "drop_mirror_note": "mirrored"}
SHARE_OF |= {"drop_length_row": "lengths"}


class Parameters(BaseModel):
    """What :func:`synth.kits.corpus` builds the kits with: the shares of ``eval/synth_kits.py``, another seed; for
    version 2 the shares of the structures as well."""

    model_config = ConfigDict(extra="forbid")

    kits: int = 120  # with 100, name_mismatch, the rarest mandatory type, would get only 31
    seed: int = 11
    clean_every: int = 5
    scan_share: float = 0.1
    raster_share: float = 0.05
    sheet_files: float = 0.5
    min_planted: int = 30  # of each mandatory type
    structures: dict[str, float] = {}  # the fields of synth.kits.Structures; none in version 1
    min_structures: int = 0  # times each structure stands and each mutation of mutations.STRUCTURES is planted


VERSIONS = {
    "v1": (Parameters(), MANIFEST),
    # with 120 kits drop_combined_part, the rarest mutation of a structure, would be planted 29 times
    "v2": (
        Parameters(kits=150, seed=26, structures=dataclasses.asdict(kits.TEST_REVIEW), min_structures=30),
        MANIFEST_V2,
    ),
    # with 150 kits the codes of makers lengthen the specifications, fewer fit A4 with their drawing, and
    # drop_combined_part would be planted 22 times
    "v3": (
        Parameters(kits=210, seed=41, structures=dataclasses.asdict(kits.REAL_REVIEW), min_structures=30),
        MANIFEST_V3,
    ),
}


class Manifest(BaseModel):
    """What a held-out corpus is, how it was built and what each of its files hashes to."""

    model_config = ConfigDict(extra="forbid")

    generator: str = "synth.heldout"
    built: str  # the date of the build, UTC
    parameters: Parameters
    commit: str  # of the repository, whose generator is unchanged in the working tree
    environment: dict[str, str]
    versions: dict[str, str]
    source: str  # sha256 of the generator, by source_digest
    planted: dict[str, int]  # discrepancies by type
    rules: dict[str, int]  # discrepancies by the rule of the core that finds them, «—» for none
    problem_files: dict[str, int]  # by the status to expect
    structures: dict[str, int] = {}  # times each structure stands, version 2
    mutations: dict[str, int] = {}  # kits each mutation of mutations.STRUCTURES is planted in, version 2
    files: dict[str, str]  # path in the corpus → sha256

    def write(self, path: Path) -> None:
        path.write_text(json.dumps(self.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def read(cls, path: Path) -> Manifest:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))


def commit_of_generator() -> str:
    """The commit of the repository, refused when the generator differs from it in the working tree: the corpus is
    built by a generator that git can give back."""
    root = SOURCE.parents[2]
    changed = subprocess.run(
        ["git", "status", "--porcelain", "--", str(SOURCE)], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    if changed.strip():
        raise SystemExit(f"Генератор изменён и не закоммичен:\n{changed}Корпус собирается из закоммиченного генератора")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def build(out: Path, parameters: Parameters) -> Manifest:
    """The corpus built into the empty folder ``out``, and its manifest; refused when a mandatory type has fewer than
    ``min_planted`` discrepancies, or a structure or its mutation stands fewer than ``min_structures`` times, so the
    parameters take more kits."""
    commit = commit_of_generator()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"Папка {out} не пуста: корпус собирается в пустую папку")
    out.mkdir(parents=True, exist_ok=True)
    truths = kits.corpus(
        out,
        parameters.kits,
        parameters.seed,
        clean_every=parameters.clean_every,
        scan_share=parameters.scan_share,
        raster_share=parameters.raster_share,
        sheet_files_share=parameters.sheet_files,
        structures=kits.Structures(**parameters.structures),
    )
    planted = Counter(d.type for t in truths for d in t.discrepancies)
    short = {kind: planted[kind] for kind in MANDATORY if planted[kind] < parameters.min_planted}
    structures: Counter[str] = Counter()
    for truth in truths:
        structures.update(truth.structures)
    planted_by = Counter(m for t in truths for m in t.mutations if m in mutations.STRUCTURES)
    if parameters.min_structures:
        drawn = {name for name in (*STRUCTURES, *mutations.STRUCTURES) if _drawn(name, parameters.structures)}
        short |= {n: structures[n] for n in STRUCTURES if n in drawn and structures[n] < parameters.min_structures}
        short |= {
            m: planted_by[m] for m in mutations.STRUCTURES if m in drawn and planted_by[m] < parameters.min_structures
        }
    if short:
        raise SystemExit(f"Заложено меньше нужного {short}: нужно больше комплектов")
    return Manifest(
        built=datetime.now(UTC).date().isoformat(),
        parameters=parameters,
        commit=commit,
        environment={"python": platform.python_version(), "platform": platform.platform()},
        versions={name: importlib.metadata.version(name) for name in LIBRARIES},
        source=source_digest(),
        planted=dict(sorted(planted.items())),
        rules=dict(sorted(Counter(d.rule_id or "—" for t in truths for d in t.discrepancies).items())),
        problem_files=dict(sorted(Counter(s for t in truths for s in t.problem_files.values()).items())),
        structures=dict(sorted(structures.items())),
        mutations=dict(sorted(planted_by.items())),
        files=digests(out),
    )


def _drawn(name: str, shares: dict[str, float]) -> bool:
    """Whether a corpus of ``shares`` draws the structure or the mutation ``name``; one with no share of its own is."""
    share = SHARE_OF.get(name, name)
    return share not in shares or shares[share] > 0


def verify(out: Path, manifest: Manifest) -> list[str]:
    """What in ``out`` does not match ``manifest``: files missing, other bytes, files it does not list; none if all
    match."""
    found = digests(out) if out.is_dir() else {}
    problems = [f"нет файла: {path}" for path in manifest.files if path not in found]
    problems += [f"другой sha256: {path}" for path, d in manifest.files.items() if path in found and found[path] != d]
    problems += [f"файла нет в манифесте: {path}" for path in found if path not in manifest.files]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("build", "собрать корпус в пустую папку"), ("verify", "сверить файлы с манифестом")):
        command = sub.add_parser(name, help=text)
        command.add_argument("out", type=Path)
        command.add_argument("--version", choices=sorted(VERSIONS), default="v1", help="версия, по умолчанию v1")
        command.add_argument("--manifest", type=Path, help="манифест, по умолчанию тот, что у версии")
    args = parser.parse_args(argv)
    parameters, default = VERSIONS[args.version]
    path = args.manifest or default
    if args.command == "build":
        manifest = build(args.out, parameters)
        manifest.write(path)
        planted = ", ".join(f"{kind} {n}" for kind, n in manifest.planted.items())
        print(f"Корпус: {len(manifest.files)} файлов, {manifest.parameters.kits} комплектов; заложено: {planted}")
        if manifest.structures:
            print("Структуры: " + ", ".join(f"{name} {n}" for name, n in manifest.structures.items()))
            print("Их мутации: " + ", ".join(f"{name} {n}" for name, n in manifest.mutations.items()))
        print(f"Манифест: {path}")
        return 0
    problems = verify(args.out, Manifest.read(path))
    for problem in problems:
        print(problem)
    print("Файлы совпадают с манифестом" if not problems else f"Расхождений с манифестом: {len(problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
