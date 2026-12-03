"""Make the lexicon of ``ocr.lexicon`` in configs/models.yaml (ADR-0037): the Russian word forms of a Hunspell
dictionary.

The files of the pinned revision are downloaded from GitHub and checked against their SHA-256. Each word of the .dic
file is unfolded by the suffix rules of its flags in the .aff file, the only rules the Russian dictionary has, and the
forms go to an SQLite table: the core looks a word up without holding a million forms in memory. Written to
``models/lexicon`` of the checkout, or to ``$ARM_MODELS_DIR/lexicon``: ``<model>.sqlite``, ``<model>.json`` with the
revision and the SHA-256 of the table, and the licence of the dictionary, whose terms ask a modified version to be
marked: this one holds the unfolded forms, not the files.

    uv run python scripts/fetch_lexicon.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 300  # s, one file


def main() -> int:
    configs = Path(os.environ.get("ARM_CONFIG_DIR") or ROOT / "configs")
    rules = yaml.safe_load((configs / "models.yaml").read_text(encoding="utf-8"))["ocr"]["lexicon"]
    model = rules["model"]
    target = Path(os.environ.get("ARM_MODELS_DIR") or ROOT / "models") / "lexicon"
    target.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, expected in rules["sha256"].items():
        url = f"https://raw.githubusercontent.com/{rules['repository']}/{rules['revision']}/{model}/{name}"
        with urllib.request.urlopen(url, timeout=TIMEOUT) as answer:
            data = answer.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:
            print(f"{name}: SHA-256 {digest}, в models.yaml {expected}", file=sys.stderr)
            return 1
        files[name] = data.decode("utf-8")
    forms = unfold(files[f"{model}.dic"], files[f"{model}.aff"])
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        table = Path(tmp) / f"{model}.sqlite"
        db = sqlite3.connect(table)
        db.execute("CREATE TABLE words (w TEXT PRIMARY KEY) WITHOUT ROWID")
        db.executemany("INSERT INTO words VALUES (?)", ((w,) for w in sorted(forms)))
        db.commit()
        db.execute("VACUUM")
        db.close()
        digest = hashlib.sha256(table.read_bytes()).hexdigest()
        table.replace(target / table.name)
    about = {
        "model": model,
        "repository": rules["repository"],
        "revision": rules["revision"],
        "modified": "word forms unfolded from the .dic file by the suffix rules of the .aff file",
        "forms": len(forms),
        "sqlite_sha256": digest,
    }
    (target / f"{model}.json").write_text(json.dumps(about, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name, text in files.items():
        if not name.endswith((".dic", ".aff")):
            (target / name).write_text(text, encoding="utf-8")
    print(f"{target / f'{model}.sqlite'}: форм {len(forms)}, SHA-256 {digest}")
    return 0


def unfold(dic: str, aff: str) -> set[str]:
    """Every word of ``dic`` and each form its flags make by the suffix rules ``SFX flag strip add condition`` of
    ``aff``: the strip removed from the end of a word that meets the condition, the add appended, «0» for none."""
    rules: dict[str, list[tuple[str, str, re.Pattern[str]]]] = {}
    for line in aff.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == "SFX":
            flag, strip, add, condition = parts[1:5]
            rules.setdefault(flag, []).append(
                ("" if strip == "0" else strip, "" if add == "0" else add, re.compile(f"(?:{condition})$"))
            )
    forms: set[str] = set()
    for line in dic.splitlines()[1:]:  # the first line counts the words
        word, _, rest = line.strip().partition("/")
        if not word:
            continue
        forms.add(word)
        for flag in rest.split()[0] if rest.strip() else "":
            for strip, add, condition in rules.get(flag, ()):
                if word.endswith(strip) and condition.search(word):
                    forms.add(word[: len(word) - len(strip)] + add)
    return forms


if __name__ == "__main__":
    sys.exit(main())
