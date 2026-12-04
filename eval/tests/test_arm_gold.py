"""A customer's kit against its gold: rows pair without boxes, Block 1 counts by type and designation."""

import json
from types import SimpleNamespace

import arm_gold
from kdcheck.schemas import Discrepancy, DocumentInfo, Extracted, KitInfo, Report, SourceRef, SpecRow
from PIL import Image, ImageDraw
from synth.truth import ExpectedDiscrepancy, KitTruth, RowTruth


def row(i: int, designation: str | None, name: str) -> SpecRow:
    return SpecRow(
        id=f"r{i}",
        designation=Extracted(value=designation) if designation else None,
        name=Extracted(value=name),
    )


def test_rows_pair_by_designation_then_by_name_and_a_variant_by_the_designation_as_written():
    want = [
        RowTruth(section="Детали", designation="АБВГ.02.131-10", written="-10", name="Переходник длинный"),
        RowTruth(section="Стандартные изделия", name="Болт М12-6gx40 ГОСТ 7798-70"),
        RowTruth(section="Детали", designation="АБВГ.02.132", name="Гайка"),
        RowTruth(section="Детали", designation="АБВГ.02.133", name="Шайба"),
    ]
    got = [row(1, None, "Болт М12-6gx40 ГОСТ 7798-70"), row(2, "АБВГ.02.132", "Гайко"), row(3, "-10", "Переходник")]
    assert [r.id if r else None for r in arm_gold.pair_rows(want, got)] == ["r3", "r1", "r2", None]


def test_a_row_read_with_a_wrong_letter_pairs_with_the_row_most_like_it_and_an_unread_one_stays_unpaired():
    want = [
        RowTruth(section="Стандартные изделия", name="Шайба 8 65Г ГОСТ 6402-70"),
        RowTruth(section="Стандартные изделия", name="Шайба 12 65Г ГОСТ 6402-70"),
        RowTruth(section="Стандартные изделия", name="Втулка распорная"),
        RowTruth(section="Прочие изделия", designation="HLX 06/12 (24В)", name="Реле поворотов"),
    ]
    got = [
        row(1, None, "Шайба 8 65Г FОСТ 6402-70"),
        row(2, None, "Шайба 12 65Г FОСТ 6402-70"),
        row(3, None, "Втулка"),
        row(4, "НLХ 0612 24В", "Реле поборотов"),
    ]
    assert [r.id if r else None for r in arm_gold.pair_rows(want, got)] == ["r1", "r2", None, "r4"]


def test_block1_counts_found_missed_and_extra_by_type_and_a_second_finding_of_one_designation_is_extra():
    truth = KitTruth(
        root="",
        documents={},
        discrepancies=[
            ExpectedDiscrepancy(type="name_mismatch", designation="АБВГ.02.120"),
            ExpectedDiscrepancy(type="missing_drawing", designation="АБВГ.02.140"),
        ],
    )

    def finding(kind: str, designation: str, rule: str) -> SimpleNamespace:
        return SimpleNamespace(type=kind, designation=designation, rule_id=rule, preliminary=False, message="")

    report = SimpleNamespace(
        discrepancies=[
            finding("name_mismatch", "АБВГ.02.120", "B1.NAME.001"),
            finding("name_mismatch", "АБВГ.02.120", "B1.NAME.002"),
            finding("missing_drawing", "АБВГ.02.150-10", "B1.MISSING.001"),
        ]
    )
    eskd = SimpleNamespace(normalize_designation=lambda text: text.strip() if text else None)
    result, lines = arm_gold.block1(report, truth, eskd)
    assert result["by_type"] == {
        "missing_drawing": {"expected": 1, "extra": 1},
        "name_mismatch": {"expected": 1, "found": 1, "extra": 1},
    }
    assert [line.split(" | ")[0] for line in lines] == ["| лишнее", "| верно", "| лишнее", "| пропущено"]


def test_a_finding_on_a_region_the_mask_hides_is_neither_right_nor_extra(tmp_path, monkeypatch):
    kit = tmp_path / "raw" / "arm-9"
    masked = tmp_path / "masked" / "arm-9"
    kit.mkdir(parents=True)
    masked.mkdir(parents=True)
    original = Image.new("L", (400, 300), 255)
    ImageDraw.Draw(original).rectangle((40, 40, 80, 60), fill=0)  # a value under the mask
    ImageDraw.Draw(original).rectangle((240, 40, 280, 60), fill=0)  # a value left as it is
    original.save(kit / "АБВГ.02.110 СП Рама.png")
    copy = original.copy()
    ImageDraw.Draw(copy).rectangle((30, 30, 90, 70), fill=255)
    copy.save(masked / "sheet.png")
    (tmp_path / "kits.json").write_text(json.dumps({"arm-9": {"path": "raw/arm-9"}}), encoding="utf-8")
    sheets = [{"file": "АБВГ.02.110 СП Рама.png", "page": 1, "written": "sheet.png"}]
    (masked / "manifest.json").write_text(json.dumps({"sheets": sheets}), encoding="utf-8")
    monkeypatch.setattr(arm_gold, "ARM", tmp_path)

    def finding(designation: str, bbox: tuple[float, float, float, float]) -> Discrepancy:
        src = SourceRef(document_id="d1", page=1, bbox=bbox)
        return Discrepancy(
            id=designation, type="format_mismatch", designation=designation, title="", message="", sources=[src]
        )

    under, beside = finding("АБВГ.02.111", (0.1, 0.13, 0.2, 0.2)), finding("АБВГ.02.112", (0.6, 0.13, 0.7, 0.2))
    doc = DocumentInfo(id="d1", file_name="АБВГ.02.110 СП Рама.png", path="АБВГ.02.110 СП Рама.png")
    report = Report(kit=KitInfo(id="arm-9", name=""), documents=[doc], discrepancies=[under, beside])
    truth = KitTruth(root="", documents={}, discrepancies=[ExpectedDiscrepancy(type="name_mismatch", designation="X")])
    eskd = SimpleNamespace(normalize_designation=lambda text: text)
    result, lines = arm_gold.block1(report, truth, eskd, arm_gold.masked_away(report, "arm-9"))
    assert result["by_type"]["format_mismatch"] == {"extra": 1, "hidden": 1}
    assert [line.split(" | ")[0] for line in lines[:2]] == ["| не проверяемо", "| лишнее"]
