"""File mutations of a customer's test kit (plan, item 4.8): recall of Block 1 by type where the kit has no full gold.

A copy of the kit gets mutations whose answer is known without labelling the whole kit:

- a part drawing removed, of a part a specification of the gold lists: the report must say its drawing is missing;
- the file of sheet 2 of a document kept one sheet per file removed: the report must say a sheet is missing;
- a foreign document put in, a patent of data/patents as a PDF and as a page image: its status must be foreign;
- a byte copy of a drawing put beside it: its status must be a duplicate file.

The drawings come from the rows of the gold, not from the report, so the draw does not lean on what the core reads.
A mutation counts as found when the copy's report gives it and the report of the kit itself, the one of the single
test run kept in data/arm/eval, does not. Findings of the copy that neither report explains are side effects.
Copies are hard links in data/arm/mutated/<kit>, outside git; the core reads them with OCR, without the model and the
cache. Numbers go to eval/results/arm-mutations-<kit>.json and .md, designations to data/arm/eval.

    uv run python eval/arm_mutations.py arm-2 [--seed 20261125] [--copies 4]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import scoring
from kdcheck.ingest.document import kit_files
from kdcheck.normalize.designations import Designations, base_designation
from kdcheck.pipeline import BaselinePipeline
from kdcheck.run import load_settings
from kdcheck.schemas import Report
from synth.truth import KitTruth, SpecTruth

ROOT = Path(__file__).resolve().parents[1]
ARM = ROOT / "data" / "arm"
PATENTS = ROOT / "data" / "patents" / "Датасет" / "Оригинальный датасет pdf"
OUT = Path(__file__).resolve().parent / "results"
SHEET = re.compile(r"\((\d+)\)$")
COUNTS = {"drop_drawing": 20, "drop_sheet": 10, "foreign_pdf": 3, "foreign_image": 3, "byte_copy": 10}
TITLES = {
    "drop_drawing": "Удалён чертёж детали из спецификации",
    "drop_sheet": "Удалён файл листа 2",
    "foreign_pdf": "Подложен посторонний PDF",
    "foreign_image": "Подложена страница постороннего документа картинкой",
    "byte_copy": "Положена побайтовая копия чертежа",
}

N = unicodedata.normalize


def _key(finding: Any, eskd: Designations) -> tuple[str, str]:
    return finding.type, eskd.normalize_designation(finding.designation) or finding.designation or ""


def candidates(files: list[str], truth: KitTruth, eskd: Designations, base: Report) -> dict[str, list[dict[str, str]]]:
    """What each mutation can take, without what the report of the kit already says of it."""
    said = {_key(d, eskd) for d in base.discrepancies}
    stems = {f: N("NFC", Path(f).stem) for f in files}
    single = [f for f in files if not SHEET.search(stems[f]) and not re.search(r" С[БП]\b", stems[f])]
    by_designation: dict[str, list[str]] = {}
    for f in single:
        if des := eskd.normalize_designation(stems[f], file_name=True):
            by_designation.setdefault(des, []).append(f)
    drop_drawing = []
    for spec in (d for d in truth.documents.values() if isinstance(d, SpecTruth)):
        for row in spec.rows:
            des = eskd.normalize_designation(row.designation) if row.section == "Детали" else None
            if des and len(by_designation.get(des, [])) == 1 and ("missing_drawing", des) not in said:
                drop_drawing.append({"file": by_designation[des][0], "designation": des})
    groups: dict[str, dict[int, str]] = {}
    for f in files:
        if m := SHEET.search(stems[f]):
            groups.setdefault(str(Path(f).with_name(SHEET.sub("", stems[f]).strip())), {})[int(m[1])] = f
    plain = {str(Path(f).with_suffix("")) for f in files}
    drop_sheet = []
    for stem, sheets in groups.items():
        if {1, 2} <= set(sheets) and stem not in plain:
            des = eskd.normalize_designation(Path(stem).name, file_name=True)
            des = base_designation(des) if des and des.endswith(" СП") else des
            if des and ("sheets_missing", des) not in said:
                drop_sheet.append({"file": sheets[2], "designation": des, "files": str(len(sheets))})
    unique = list({d["file"]: d for d in drop_drawing}.values())
    return {
        "drop_drawing": unique,
        "drop_sheet": drop_sheet,
        "byte_copy": [{"file": f} for f in single],
        "foreign_pdf": [{"source": p.name} for p in sorted(PATENTS.glob("*.pdf"))],
    }


def draw(found: dict[str, list[dict[str, str]]], seed: int) -> list[dict[str, str]]:
    """The mutations, each on a file of its own."""
    rng = random.Random(seed)
    used: set[str] = set()
    out = []
    for kind in ("drop_drawing", "drop_sheet", "byte_copy"):
        pool = [c for c in found.get(kind, []) if c["file"] not in used]
        for c in rng.sample(pool, min(COUNTS[kind], len(pool))):
            used.add(c["file"])
            out.append({"kind": kind, **c})
    patents = rng.sample(found["foreign_pdf"], COUNTS["foreign_pdf"] + COUNTS["foreign_image"])
    out += [{"kind": "foreign_pdf", **p} for p in patents[: COUNTS["foreign_pdf"]]]
    out += [{"kind": "foreign_image", **p} for p in patents[COUNTS["foreign_pdf"] :]]
    return out


def build(folder: Path, files: list[str], mutations: list[dict[str, str]], copy: Path) -> None:
    """The copy of the kit with ``mutations``: hard links to the files it keeps."""
    shutil.rmtree(copy, ignore_errors=True)
    dropped = {m["file"] for m in mutations if m["kind"] in ("drop_drawing", "drop_sheet")}
    for f in files:
        if f not in dropped:
            (copy / f).parent.mkdir(parents=True, exist_ok=True)
            os.link(folder / f, copy / f)
    for i, m in enumerate(mutations):
        if m["kind"] == "byte_copy":
            path = Path(m["file"])
            m["path"] = str(path.with_name(f"{path.stem}_копия{path.suffix}"))
            shutil.copyfile(folder / m["file"], copy / m["path"])
        elif m["kind"] == "foreign_pdf":
            m["path"] = f"Документ {i:02d}.pdf"
            shutil.copyfile(PATENTS / m["source"], copy / m["path"])
        elif m["kind"] == "foreign_image":
            m["path"] = f"Документ {i:02d}.jpg"
            pdf = pdfium.PdfDocument(PATENTS / m["source"])
            try:
                pdf[0].render(scale=200 / 72).to_pil().convert("L").save(copy / m["path"], quality=90)
            finally:
                pdf.close()


def score(report: Report, base: Report, mutations: list[dict[str, str]], eskd: Designations) -> list[str]:
    """Each mutation marked found or not; the findings of the copy that neither the kit nor a mutation explains."""
    got = {_key(d, eskd) for d in report.discrepancies}
    said = {_key(d, eskd) for d in base.discrepancies}
    statuses = {N("NFC", d.path): d.status for d in report.documents}
    expected = set()
    for m in mutations:
        if m["kind"] in ("drop_drawing", "drop_sheet"):
            key = ("missing_drawing" if m["kind"] == "drop_drawing" else "sheets_missing", m["designation"])
            expected.add(key)
            m["found"] = key in got and key not in said
        else:
            want = "duplicate_file" if m["kind"] == "byte_copy" else "foreign"
            m["status"] = statuses.get(N("NFC", m["path"])) or "нет в отчёте"
            m["found"] = m["status"] == want
    return sorted(f"{t}: {d}" for t, d in got - said - expected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("kit", help="test-комплект АРМ с замороженной разметкой, например arm-2")
    parser.add_argument("--seed", type=int, default=20261125)
    parser.add_argument("--copies", type=int, default=4, help="на сколько копий комплекта разложить мутации")
    args = parser.parse_args(argv)
    folder = ARM / json.loads((ARM / "kits.json").read_text(encoding="utf-8"))[args.kit]["path"]
    settings = load_settings(use_ocr=True)
    pipeline = BaselinePipeline(settings)
    paths, _ = kit_files(folder, settings.ingest.file_names)
    files = [str(p.relative_to(folder)) for p in paths]
    eskd = pipeline.designations.for_kit([p.stem for p in paths])
    base = Report.model_validate_json((ARM / "eval" / f"{args.kit}.report.json").read_text(encoding="utf-8"))
    truth = KitTruth.read(ARM / "gold" / f"{args.kit}.json")
    found = candidates(files, truth, eskd, base)
    mutations = draw(found, args.seed)
    side: list[str] = []
    started = datetime.now(UTC)
    for c in range(args.copies):
        mine = mutations[c :: args.copies]
        copy = ARM / "mutated" / args.kit / f"{c + 1}"
        build(folder, files, mine, copy)
        report = pipeline.run(copy, kit_id=f"{args.kit}-m{c + 1}", kit_name=args.kit)
        side += [f"копия {c + 1}: {s}" for s in score(report, base, mine, eskd)]
        print(f"копия {c + 1}: мутаций {len(mine)}, найдено {sum(m['found'] for m in mine)}", flush=True)
    by_kind: dict[str, list[tuple[int, int]]] = {}
    for m in mutations:
        by_kind.setdefault(m["kind"], []).append((int(m["found"]), 1))
    result = {
        "kit": args.kit,
        "date": started.date().isoformat(),
        "seconds": round((datetime.now(UTC) - started).total_seconds(), 1),
        "seed": args.seed,
        "copies": args.copies,
        "config_sha256": report.kit.config_sha256,
        "candidates": {k: len(v) for k, v in found.items()},
        "by_kind": {
            k: {"found": sum(h for h, _ in v), "planted": len(v), "interval": scoring.interval(v)}
            for k, v in by_kind.items()
        },
        "side_effects": len(side),
        "sheets_by_files": {
            n: {"found": sum(m["found"] for m in ms), "planted": len(ms)}
            for n in sorted({m["files"] for m in mutations if m["kind"] == "drop_sheet"}, key=int)
            for ms in [[m for m in mutations if m["kind"] == "drop_sheet" and m["files"] == n]]
        },
        "statuses": dict(Counter(m.get("status", "") for m in mutations if "status" in m)),
    }
    name = f"arm-mutations-{args.kit}"
    OUT.mkdir(exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT / f"{name}.md").write_text(markdown(result) + "\n", encoding="utf-8")
    private = ["# " + name, "", *(json.dumps(m, ensure_ascii=False) for m in mutations), "", "Побочные находки:", *side]
    (ARM / "eval" / f"{name}.md").write_text("\n".join(private) + "\n", encoding="utf-8")
    print(markdown(result))
    return 0


def markdown(result: dict[str, Any]) -> str:
    def share(found: int, planted: int, bounds: list[float] | None) -> str:
        ci = f" ({bounds[0]:.2f}–{bounds[1]:.2f})".replace(".", ",") if bounds else ""
        return f"{found} из {planted}{ci}"

    lines = [
        f"# {result['kit']}: файловые мутации",
        "",
        f"Получено `uv run python eval/arm_mutations.py {result['kit']} --seed {result['seed']} --copies "
        f"{result['copies']}` {result['date']}, {result['seconds']:g} с; чтение OCR, без модели и кэша; хэш настроек "
        f"`{result['config_sha256'][:12]}`. Мутации разложены по {result['copies']} копиям комплекта; найдено — то, "
        "что дал отчёт копии и не дал отчёт самого комплекта из единственного прогона test. Интервал — 95 %, бутстреп "
        "по мутациям. Обозначения и файлы — в `data/arm/eval`, вне git.",
        "",
        "| Мутация | Найдено из заложенного | Кандидатов |",
        "| --- | ---: | ---: |",
    ]
    candidates = result["candidates"] | {"foreign_image": result["candidates"].get("foreign_pdf", 0)}
    for kind, c in result["by_kind"].items():
        lines.append(
            f"| {TITLES[kind]} | {share(c['found'], c['planted'], c['interval'])} | {candidates.get(kind, 0)} |"
        )
    if sheets := result.get("sheets_by_files"):
        lines += [
            "",
            "Удалённый лист 2 по числу файлов документа: "
            + ", ".join(f"{n} файла — найдено {c['found']} из {c['planted']}" for n, c in sorted(sheets.items()))
            + ". Число листов на растре ядро не берёт из основной надписи (OCR путает 1 и 7) и видит только пропуск "
            "в нумерации, поэтому у документа из двух листов удалённый второй лист на растре не найти.",
        ]
    statuses = ", ".join(f"{k or '—'}: {v}" for k, v in sorted(result["statuses"].items()))
    lines += [
        "",
        f"Статусы подложенных файлов: {statuses}. Находок копий, которых нет ни в отчёте комплекта, ни среди "
        f"заложенных: {result['side_effects']}.",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
