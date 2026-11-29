"""Documents of one file by the title blocks of its pages (ADR-0035), on pages of the committed demo kit."""

import shutil
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from kdcheck.extract.file_split import documents_in_file
from kdcheck.ingest.document import load_document
from kdcheck.pipeline import BaselinePipeline

KIT = Path(__file__).resolve().parents[3] / "samples" / "demo_kit"
DRAWING = "Чертежи/АРМ.303411.000 СБ.pdf"
SPEC = "Спецификации/АРМ.303411.000 Редуктор колёсный.pdf"  # two sheets: form 2 and form 2a
PART = "Чертежи/АРМ.303411.001 Шестерня солнечная.pdf"


def _joined(out: Path, *parts: str) -> Path:
    joined = pdfium.PdfDocument.new()
    for rel in parts:
        source = pdfium.PdfDocument(KIT / rel)
        joined.import_pages(source)
    out.parent.mkdir(parents=True, exist_ok=True)
    joined.save(out)
    return out


@pytest.fixture
def joined_kit(tmp_path: Path) -> Path:
    """The demo kit with the assembly drawing of the product and its specification in one PDF, as arm-3 keeps them."""
    kit = tmp_path / "kit"
    shutil.copytree(KIT, kit)
    _joined(kit / "Чертежи" / "АРМ.303411.000 СБ Редуктор колёсный.pdf", DRAWING, SPEC)
    (kit / DRAWING).unlink()
    (kit / SPEC).unlink()
    return kit


def test_a_drawing_and_the_specification_after_it_are_two_documents(joined_kit, settings, eskd):
    path = joined_kit / "Чертежи" / "АРМ.303411.000 СБ Редуктор колёсный.pdf"
    drawing, spec = documents_in_file(load_document(path, joined_kit, settings), settings.forms, eskd)
    assert [p.number for p in drawing.pages] == [1] and [p.number for p in spec.pages] == [2, 3]
    assert drawing.info.first_page is None and spec.info.first_page == 2
    assert spec.info.path == drawing.info.path and spec.id != drawing.id
    assert [p.number for p in spec.info.pages] == [2, 3]


@pytest.mark.parametrize("parts", [(SPEC,), (PART, PART)])
def test_later_sheets_stay_with_their_document(tmp_path, settings, eskd, parts):
    """Form 2a of a later sheet, and a later sheet drawn on form 1 under the same designation, go on the document."""
    path = _joined(tmp_path / "one.pdf", *parts)
    [doc] = documents_in_file(load_document(path, tmp_path, settings), settings.forms, eskd)
    assert len(doc.pages) == len(parts) * (2 if parts == (SPEC,) else 1)


def test_the_kit_reads_both_documents_of_the_file(joined_kit, settings):
    report = BaselinePipeline(settings).run(joined_kit, kit_id="demo", kit_name="demo")
    in_file = [d for d in report.documents if d.file_name == "АРМ.303411.000 СБ Редуктор колёсный.pdf"]
    assert [(d.kind, d.designation, d.first_page) for d in in_file] == [
        ("assembly_drawing", "АРМ.303411.000 СБ", None),
        ("specification", "АРМ.303411.000", 2),
    ]
    [spec] = [s for s in report.specifications if s.document_id == in_file[1].id]
    rows = [r for r in spec.rows if r.designation is not None and r.designation.source is not None]
    assert rows and all(r.designation.source.document_id == in_file[1].id for r in rows)
    assert {r.designation.source.page for r in rows} <= {2, 3}
    assert report.kit.root_designation == "АРМ.303411.000"
    apart = BaselinePipeline(settings).run(KIT, kit_id="demo", kit_name="demo")
    assert {(d.rule_id, d.designation) for d in report.discrepancies} == {
        (d.rule_id, d.designation) for d in apart.discrepancies
    }
