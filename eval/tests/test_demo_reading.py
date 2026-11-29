"""The demo kit read from its text layer, against its truth by the rule of ``scoring``."""

from pathlib import Path

import reading_errors
from kdcheck.pipeline import BaselinePipeline
from kdcheck.run import load_settings
from synth.truth import KitTruth

ROOT = Path(__file__).resolve().parents[2]


def test_every_value_of_the_vector_documents_of_the_demo_kit_is_read_right():
    """Title blocks, items of technical requirements and rows of specifications; scans need OCR, not run here."""
    report = BaselinePipeline(load_settings(use_ocr=False)).run(ROOT / "samples" / "demo_kit", kit_id="d", kit_name="d")
    truth = KitTruth.read(ROOT / "samples" / "demo_kit_truth.json")
    vector = {path for path, doc in truth.documents.items() if doc.origin == "vector"}
    records = [r for r in reading_errors.score("demo", "demo", report, truth) if r.document in vector]
    assert len(records) > 100
    assert [(r.document, r.field, r.truth, r.read) for r in records if not r.right] == []
