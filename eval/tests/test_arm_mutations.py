"""File mutations of a test kit: candidates come from the gold and the files, each mutation takes a file of its own."""

from types import SimpleNamespace

import arm_mutations
from kdcheck.pipeline import BaselinePipeline
from kdcheck.run import load_settings
from synth.truth import KitTruth, RowTruth, SpecTruth

FILES = [
    "АБВГ.02.100 СП Узел(1).jpg",
    "АБВГ.02.100 СП Узел(2).jpg",
    "АБВГ.02.101 Планка.jpg",
    "АБВГ.02.102 Ось.jpg",
    "АБВГ.02.103 Втулка(1).jpg",
    "АБВГ.02.103 Втулка(2).jpg",
    "АБВГ.02.103 Втулка.jpg",
]


def _setup():
    eskd = BaselinePipeline(load_settings()).designations.for_kit([f.rsplit(".", 1)[0] for f in FILES])
    rows = [
        RowTruth(section="Детали", designation="АБВГ.02.101", name="Планка", qty="2"),
        RowTruth(section="Детали", designation="АБВГ.02.102", name="Ось", qty="1"),
        RowTruth(section="Стандартные изделия", designation="", name="Гайка М6", qty="4"),
    ]
    spec = SpecTruth(designation="АБВГ.02.100", name="Узел", litera="", revision="", rows=rows, sheets=2)
    truth = KitTruth(root="АБВГ.02.100", documents={FILES[0]: spec})
    said = SimpleNamespace(type="missing_drawing", designation="АБВГ.02.102")
    return eskd, truth, SimpleNamespace(discrepancies=[said])


def test_drawings_come_from_the_gold_and_sheets_from_documents_kept_one_sheet_per_file():
    eskd, truth, base = _setup()
    found = arm_mutations.candidates(FILES, truth, eskd, base)
    # АБВГ.02.102 is already missing in the report of the kit; a document with a file of its own besides (N) is two
    # editions, not one document kept one sheet per file
    assert found["drop_drawing"] == [{"file": "АБВГ.02.101 Планка.jpg", "designation": "АБВГ.02.101"}]
    assert found["drop_sheet"] == [{"file": "АБВГ.02.100 СП Узел(2).jpg", "designation": "АБВГ.02.100", "files": "2"}]


def test_each_mutation_takes_a_file_of_its_own_and_the_draw_repeats_with_the_seed():
    eskd, truth, base = _setup()
    found = arm_mutations.candidates(FILES, truth, eskd, base)
    found["foreign_pdf"] = [{"source": f"P{i}.pdf"} for i in range(10)]
    drawn = arm_mutations.draw(found, 3)
    touched = [m["file"] for m in drawn if "file" in m]
    assert len(touched) == len(set(touched)) and drawn == arm_mutations.draw(found, 3)
    assert {m["kind"] for m in drawn} == {"drop_drawing", "drop_sheet", "byte_copy", "foreign_pdf", "foreign_image"}
