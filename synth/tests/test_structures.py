"""Structures of documents of the review of test and of the real kits: a kit draws them only when asked, its truth
says where they are, and a clean kit with them is as consistent as one without."""

import pypdfium2 as pdfium
import pytest
from synth.kits import Kit
from synth.render import STACKED
from synth.truth import DrawingTruth, SpecTruth, file_of

from synth import kits

SEEDS = range(1, 13)


@pytest.fixture(scope="module")
def built() -> list[Kit]:
    return [
        kits.build(seed, [], name="kit", scan_share=0, raster_share=0, structures=kits.REAL_REVIEW) for seed in SEEDS
    ]


def test_without_structures_a_kit_has_none():
    kit = kits.build(3, [], scan_share=0, raster_share=0)
    assert kit.structure_counts() == {} and not kit.packed and kit.truth().structures == {}
    assert "structures" not in kit.truth().model_dump()


def test_each_structure_stands_in_some_kit(built):
    found = set().union(*(kit.structure_counts() for kit in built))
    assert {"model", "letters", "combined", "field", "pages", "mirror_note", "shortened", "apart", "sortament"} <= found
    assert {"sheet_names", "lengths", "calibrated", "coded", "plating6", "archive_letters", "terms"} <= found
    assert "stacked" in found or any(kit.stacked for kit in built)


def _text(data: bytes, page: int) -> str:
    return pdfium.PdfDocument(data)[page - 1].get_textpage().get_text_range()


def test_a_specification_after_its_drawing_is_known_by_its_page(built):
    seen = 0
    for kit in built:
        truth = kit.truth()
        for key, doc in truth.documents.items():
            path, page = file_of(key)
            if page == 1:
                continue
            seen += 1
            drawing = truth.documents[path]
            assert isinstance(doc, SpecTruth) and isinstance(drawing, DrawingTruth)
            assert drawing.pages == list(range(1, page)) and doc.pages == list(range(page, page + doc.sheets))
            assert {b.page for b in doc.boxes.values()} == {page}  # the title block is on the first sheet only
            assert len(pdfium.PdfDocument(kit.files[path])) == page - 1 + doc.sheets
            assert doc.designation.split()[0].removesuffix("СП") in _text(kit.files[path], page)
    assert seen


def test_a_table_on_the_field_is_the_specification_of_its_drawing(built):
    seen = set()
    for kit in built:
        truth = kit.truth()
        specs = {s.designation: s for s in truth.specifications()}
        for path, doc in truth.documents.items():
            if not isinstance(doc, DrawingTruth) or not doc.rows:
                continue
            combined = not doc.designation.endswith("СБ")
            seen.add(combined)
            designation = doc.designation.removesuffix(" СБ")
            assert specs[designation].rows == doc.rows and kit.packed[designation] == (
                "combined" if combined else "field"
            )
            assert "СБ" in path  # the file is named as the assembly drawing, the title block of a combined one is not
            assert not any(r.designation.endswith(" СБ") for r in doc.rows)  # no assembly drawing in «Документация»
            text = _text(kit.files[path], 1)
            assert all(r.designation[:8] in text for r in doc.rows if r.designation)
            if combined:
                assert kit.drawing(f"{designation} СБ").fmt == "A4"
            assert not any(s.file.startswith(path) for s in kit.specs.values() if s.file in kit.files)
    assert seen == {True, False}


def test_a_mirror_variant_is_shown_on_its_base_drawing(built):
    seen = 0
    for kit in built:
        for unit in kit.root.walk():
            for part in unit.parts:
                if not part.shown:
                    continue
                seen += 1
                drawing = kit.drawing(part.designation)
                shown = {v.designation for v in part.shown}
                assert all(kit.drawing(d) is None for d in shown)
                in_note = {line.split()[0] for line in drawing.note if "зеркальное" in line}
                in_table = {v.designation for v in drawing.variants[1:]}
                assert shown in (in_note, in_table) and drawing.mass != "См. табл."
                rows = {r.designation: r for r in kit.specs[unit.designation].rows}
                assert shown <= set(rows) and all(
                    rows[d].written in ("", d.removeprefix(part.designation)) for d in shown
                )
    assert seen


def test_variants_of_other_lengths_are_a_numbered_table_with_the_suffix_in_the_middle(built):
    seen = 0
    for kit in built:
        for part in (p for unit in kit.root.walk() for p in unit.parts if p.lengths):
            drawing = kit.drawing(part.designation)
            assert drawing.numbered and [v.designation for v in drawing.variants] == [
                part.designation,
                *(v.designation for v in part.shown),
            ]
            values = [int(next(iter(v.data.values()))) for v in drawing.variants]
            assert values == sorted(set(values))
            if drawing.file not in kit.files:
                continue
            assert "мм" in _text(kit.files[drawing.file], 1)
            rows = kit.truth().documents[drawing.file].variants
            full = rows[0].boxes["designation"].bbox
            middles = set()
            for row in rows[1:]:
                x0, _, x1, _ = row.boxes["designation"].bbox
                assert row.written == row.designation.removeprefix(part.designation) and x0 > full[2]
                middles.add(round((x0 + x1) / 2, 2))
            assert len(middles) == 1
            seen += 1
    assert seen


def test_a_flat_part_may_be_named_from_the_word_list(built):
    named = [d for kit in built for d in kit.drawings if d.name.startswith("Лист")]
    assert named and all(d.name in kits.vocab.SHEET_NAMES for d in named)


def test_the_writing_of_the_real_kits_goes_into_the_truth(built):
    """Roman numerals and «h11» of rolled stock, codes of makers, «Ц6.хр», inventory numbers with letters and names
    that a pair of confused letters turns into another word: as drawn, so in the truth."""
    codes = {code for code, _ in kits.vocab.CODED_ITEMS}
    terms = {name for names in kits.vocab.TERM_NAMES.values() for name in names}
    seen = set()
    for kit in built:
        truth = kit.truth()
        for drawing in kit.drawings:
            doc = truth.documents.get(drawing.file)
            if any(f"-{r}-" in drawing.material for r in ("I", "II", "III", "IV")) or "h11" in drawing.material:
                seen.add("calibrated")
                assert drawing.material.count("\n") == 2 and doc.material == drawing.material.replace("\n", " ")
            for text in drawing.requirements:
                if "Ц6" in text:
                    seen.add("plating6")
                    coating = next(p.name for p in drawing.expected_params if p.category == "coating")
                    assert coating in ("Ц6.хр", "Ц6хр") and coating in text
            if drawing.name in terms:
                seen.add("terms")
            if kit.archive_letters:
                seen.add("archive_letters")
                assert drawing.archive.startswith(f"{kit.org}-") and doc.archive_number == drawing.archive
        for spec in kit.specs.values():
            for row in spec.rows:
                if row.section == "Прочие изделия" and row.designation:
                    seen.add("coded")
                    assert row.designation in codes
    assert seen == {"calibrated", "plating6", "terms", "archive_letters", "coded"}


def test_a_pair_told_apart_by_a_letter_is_two_parts(built):
    pairs = 0
    for kit in built:
        designations = {d.designation: d for d in kit.drawings}
        for designation, drawing in designations.items():
            if designation.endswith("-А"):
                other = designations[f"{designation[:-1]}Б"]
                assert kit.numbering.scheme == "model" and drawing.name != other.name
                pairs += 1
    assert pairs


def test_a_kit_designated_by_model_writes_its_code_and_names_its_files(built):
    model = [kit for kit in built if kit.numbering.scheme == "model"]
    assert model
    for kit in model:
        assert kit.spec_code in ("СП", " СП") and kit.naming == "model"
        truth = kit.truth()
        for path, doc in truth.documents.items():
            if isinstance(doc, SpecTruth):
                assert doc.designation.endswith("СП")
            assert " - " in path.rsplit("/", 1)[-1]


def test_requirements_and_materials_are_written_as_the_kits_of_arm_write_them(built):
    for kit in built:
        for drawing in kit.drawings:
            assert drawing.tt_apart == kit.tt_apart and drawing.stacked == kit.stacked
            if "\n" in drawing.material:
                word, profile, grade = drawing.material.split("\n")
                assert word in ("Лист", "Круг", "Труба", "Шестигранник") and "ГОСТ" in profile and "ГОСТ" in grade
                truth = kit.truth().documents[drawing.file]
                assert truth.material == drawing.material.replace("\n", " ")
            stacked = [r for r in drawing.requirements if "IT" in r and "/2" in r]
            if drawing.stacked and stacked and drawing.file in kit.files:
                text = _text(kit.files[drawing.file], 1).replace("\r\n", " ")
                assert "IT" in text and "IT1" in text and not any(f"IT{g}/2" in text for g in range(8, 18))


def test_the_counts_of_the_structures_of_writing_are_those_of_the_drawings(built):
    for kit in built:
        counts = kit.structure_counts()
        drawings = kit.drawings
        assert counts.get("apart", 0) == sum(d.tt_apart and bool(d.requirements) for d in drawings)
        stacked = sum(d.stacked and any(STACKED.search(r) for r in d.requirements) for d in drawings)
        assert counts.get("stacked", 0) == stacked
        assert counts.get("sortament", 0) == sum("\n" in d.material for d in drawings)


def test_a_clean_kit_with_structures_has_a_document_for_every_position(built):
    for kit in built:
        truth = kit.truth()
        assert not truth.discrepancies and truth.structures == kit.structure_counts()
        drawn = {d.designation for d in kit.drawings} | {v.designation for d in kit.drawings for v in d.variants}
        drawn |= {line.split()[0] for d in kit.drawings for line in d.note}
        for spec in truth.specifications():
            for row in spec.rows:
                if row.section == "Детали" and row.designation and "БЧ" not in (row.fmt, row.note):
                    assert row.designation in drawn, (kit.seed, row.designation)


def test_the_row_of_an_assembly_whose_specification_is_on_the_field_writes_the_format_of_the_drawing(built):
    """GOST 2.106, 3.6: the format column names the format of the document; a table on the field makes the drawing
    that document."""
    seen = 0
    for kit in built:
        for unit, packing in kit.packed.items():
            if packing != "field":
                continue
            fmt = kit.drawing(f"{unit} СБ").fmt
            for spec in kit.specs.values():
                for row in spec.rows:
                    if row.section == "Сборочные единицы" and row.designation == unit:
                        assert row.fmt == {"A3": "А3", "A4": "А4"}[fmt]
                        seen += 1
    assert seen
