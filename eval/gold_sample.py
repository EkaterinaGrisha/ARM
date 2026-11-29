"""The documents of a customer's test kit to label, drawn before the core runs on the kit (plan, step 7).

The documents come from the file names as the labelling page sees them (:func:`gold_label.template`). With counts by
kind the draw goes by kind in the order assembly drawing, specification, part drawing, as the sample of arm-1 did; with
a size alone it takes documents of the kit at random. Each draw is ``random.Random(seed).sample`` over the sorted names.
The sample goes to data/arm/samples.json, outside git: it names the customer's files; only counts are printed.
``--second`` draws a second sample of the kit, with a new seed, from the documents the first left out, and keeps it
under ``second/<kit>``, with the reason given.

    uv run python eval/gold_sample.py arm-2 --seed 20261124 --kinds assembly_drawing=3 specification=3 part_drawing=6
    uv run python eval/gold_sample.py arm-3 --seed 20261124 --size 12
    uv run python eval/gold_sample.py arm-3 --seed 20261129 --size 12 --second "почему"
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Collection

import gold
import gold_label
from kdcheck.config import load_settings
from kdcheck.ingest.document import kit_files

ORDER = ("assembly_drawing", "specification", "part_drawing")


def draw(
    names: list[str], seed: int, kinds: dict[str, int], size: int | None, without: Collection[str] = ()
) -> list[str]:
    documents = {n: doc for n, doc in gold_label.template(names).documents.items() if n not in without}
    rng = random.Random(seed)
    if size is not None:
        return rng.sample(sorted(documents), min(size, len(documents)))
    drawn: list[str] = []
    for kind in ORDER:
        of_kind = sorted(name for name, doc in documents.items() if doc.kind == kind)
        drawn += rng.sample(of_kind, min(kinds.get(kind, 0), len(of_kind)))
    return drawn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("kit", help="комплект АРМ, например arm-2")
    parser.add_argument("--seed", type=int, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--kinds", nargs="+", metavar="ВИД=ЧИСЛО", help=f"по видам: {', '.join(ORDER)}")
    group.add_argument("--size", type=int, help="документов случайно, без видов")
    parser.add_argument("--second", metavar="ПОЧЕМУ", help="вторая выборка без документов первой и причина её")
    args = parser.parse_args(argv)
    kinds = {k: int(n) for k, _, n in (item.partition("=") for item in args.kinds or [])}
    if unknown := set(kinds) - set(ORDER):
        parser.error(f"нет такого вида: {', '.join(sorted(unknown))}")
    path = gold.ARM / gold.SAMPLES
    samples = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    key = f"{gold.SECOND}/{args.kit}" if args.second else args.kit
    if key in samples:
        print(f"Выборка {key} уже вытянута: {path}. Новая выборка — только с новым сидом и записью почему")
        return 1
    first = samples.get(args.kit, {}) if args.second else {}
    if args.second and first.get("seed", args.seed) == args.seed:
        print(f"Вторая выборка — после первой и с другим сидом; первая: {first.get('seed', 'нет')}")
        return 1
    folder = gold.ARM / json.loads((gold.ARM / "kits.json").read_text(encoding="utf-8"))[args.kit]["path"]
    files, _ = kit_files(folder, load_settings().ingest.file_names)
    drawn = draw([str(p.relative_to(folder)) for p in files], args.seed, kinds, args.size, first.get("drawn", []))
    how = (
        f"по видам документов, случайно: random.Random({args.seed}).sample по видам в порядке {', '.join(ORDER)}; "
        + ", ".join(f"{kinds.get(k, 0)}" for k in ORDER)
        + " документов"
        if kinds
        else f"случайно, без видов: random.Random({args.seed}).sample, {args.size} документов"
    )
    samples[key] = {"how": how, "seed": args.seed, "documents": drawn, "drawn": drawn}
    if args.second:
        samples[key] |= {"how": f"{how}, без {len(first['drawn'])} документов первой выборки", "why": args.second}
    path.write_text(json.dumps(samples, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{key}: {len(drawn)} документов — {samples[key]['how']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
