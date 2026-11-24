"""Check the files of the model build pinned in configs/models.yaml, ``vlm.weights``, against their SHA-256.

    uv run python scripts/check_model_weights.py [FOLDER]

FOLDER is the folder of the model files, by default the one LM Studio keeps: ~/.lmstudio/models/<repository>. Exits
with 1 and names each file that is missing or differs: the numbers of the evaluation hold for the pinned build only.
``--print`` gives the hashes of the files in FOLDER as the settings write them, to pin another build.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from kdcheck.config import load_settings

CHUNK = 1 << 24


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--print", action="store_true", help="напечатать хэши файлов папки для configs/models.yaml")
    args = parser.parse_args(argv)
    weights = load_settings().models.vlm.weights
    if weights is None:
        print("В configs/models.yaml нет vlm.weights: сборка модели не закреплена")
        return 1
    folder = args.folder or Path.home() / ".lmstudio" / "models" / weights.repository
    if args.print:
        for path in sorted(p for p in folder.iterdir() if p.is_file()):
            print(f"      {path.name}: {sha256(path)}")
        return 0
    wrong = []
    for name, want in sorted(weights.sha256.items()):
        path = folder / name
        got = sha256(path) if path.is_file() else None
        print(f"{name}: {'верно' if got == want else 'нет файла' if got is None else 'другой файл'}")
        if got != want:
            wrong.append(name)
    print(f"{weights.version}: {'совпадает' if not wrong else f'не совпадает, файлов {len(wrong)}'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
