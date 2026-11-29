import pytest
from kdcheck.config import load_settings
from kdcheck.normalize.designations import (
    Designations,
    shortened,
    split_variant,
    variant_designation,
    variant_number,
)

ESKD = Designations(load_settings().dictionaries)
GRAMMARS = ESKD.words.designations


@pytest.mark.parametrize(
    "text, expected",
    [(text, want) for g in GRAMMARS for text, want in g.examples.items()],
    ids=[f"{g.name}: {text}" for g in GRAMMARS for text in g.examples],
)
def test_examples_of_every_grammar(text, expected):
    assert ESKD.normalize_designation(text) == expected


@pytest.mark.parametrize(
    "text",
    [text for g in GRAMMARS for text in g.counterexamples],
    ids=[f"{g.name}: {text}" for g in GRAMMARS for text in g.counterexamples],
)
def test_counterexamples_hold_no_designation(text):
    assert ESKD.find_designations(text) == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Чертёж АРМ.303411.101 Корпус.pdf", "АРМ.303411.101"),  # within a longer text
        ("от 27.05.2010 по АБВГ.02.115", "АБВГ.02.115"),  # a date in lower case is not one
        ("абвг.02.115", None),  # a maker's system is compared as typed: its letters are capitals
        ("", None),
    ],
)
def test_normalize_designation(text, expected):
    assert ESKD.normalize_designation(text) == expected


def test_find_designations_with_assembly_code():
    found = [d for d, _, _ in ESKD.find_designations("АРМ.303411.000 СБ Сборочный чертёж; АРМ.303411.100")]
    assert found == ["АРМ.303411.000 СБ", "АРМ.303411.100"]


def test_designations_of_several_systems_in_one_text():
    found = ESKD.find_designations("АРМ.303411.000 СБ; АБВГ.02.115; А1Б23-1234567 СБ; АБ12.34-56.78.901")
    assert [d for d, _, _ in found] == ["АРМ.303411.000 СБ", "АБВГ.02.115", "А1Б23-1234567 СБ", "АБ12.34-56.78.901"]


def test_a_code_of_the_maker_hints_and_stays_out_of_the_designation():
    stem = "АБВГ.02.115 СП Рама в сборе"
    assert ESKD.normalize_designation(stem, file_name=True) == "АБВГ.02.115"
    (_, _, end), *_ = ESKD.find_designations(stem, file_name=True)
    assert stem[end:] == " Рама в сборе"  # the code is taken up with the designation, so the name follows
    assert ESKD.normalize_designation("А1Б23-1234567СБ - Рама", file_name=True) == "А1Б23-1234567 СБ"
    # the title block of a specification on the sheets of arm-3 writes it too, joined to the number
    assert ESKD.normalize_designation("А1Б23-1234567СП") == "А1Б23-1234567"
    assert ESKD.normalize_designation("А1Б23-1234567 СП") == "А1Б23-1234567"
    assert ESKD.normalize_designation("СП 16.13330.2017") is None  # a code of rules, not of a document


@pytest.mark.parametrize(
    ("cell", "misread", "mark"),
    [
        ("БЧ", False, True),
        ("бч", False, True),
        ("Б4", False, False),
        ("Б4", True, True),
        ("64", True, True),
        ("54", True, True),
        ("А4", True, False),
        ("44", True, False),
        ("Б", True, False),
        ("", True, False),
    ],
)
def test_the_no_drawing_mark_in_the_format_column(cell, misread, mark):
    """«БЧ» of GOST 2.106; on a cell read by OCR its letters may come as digits, while a format starts with «А»."""
    assert ESKD.no_drawing(cell, misread=misread) is mark


def test_a_letter_after_the_number_of_a_model_tells_a_pair_apart():
    """Two parts drawn as a pair, «-А» and «-Б», are two items with two drawings; the name of the file follows the
    letter. The classifier of GOST 2.201 has no such letter."""
    stems = ["А1Б23-1234567-А - Опора задняя", "А1Б23-1234567-Б - Опора передняя"]
    assert [ESKD.normalize_designation(s, file_name=True) for s in stems] == ["А1Б23-1234567-А", "А1Б23-1234567-Б"]
    (_, _, end), *_ = ESKD.find_designations(stems[0], file_name=True)
    assert stems[0][end:] == " - Опора задняя"
    assert split_variant("А1Б23-1234567-Б СБ") == ("А1Б23-1234567-Б", "–")
    assert ESKD.normalize_designation("АБВГ.123456.789-А") == "АБВГ.123456.789"


def test_a_file_name_joined_by_underscores_gives_its_designation():
    """«обозначение_наименование»: in a file name «_» separates as a space does; in a document text it does not."""
    stem = "АБВГ.123456.001_Вал_ведущий"
    assert ESKD.normalize_designation(stem, file_name=True) == "АБВГ.123456.001"
    assert ESKD.normalize_designation("АБВГ.123456.001-01_СБ_Узел", file_name=True) == "АБВГ.123456.001-01 СБ"
    assert ESKD.normalize_designation(stem) is None


def test_the_look_of_unknown_designations_is_named():
    stems = ["ЖЖ-12-345 Рама", "ЖЖ-12-346 Ось", "ЖЖ-12-347 Вал(2)", "АБВГ.02.115 Плита", "IMG_2041"]
    assert ESKD.unknown_shape(stems, 0.5) == ("АА-99-999", 3)
    assert ESKD.unknown_shape(stems, 0.8) is None  # three of five
    assert ESKD.unknown_shape(["АБВГ.02.115 Плита", "АБВГ.02.116 Рама"], 0.5) is None  # every one is known


def test_normalize_name_ignores_case_yo_and_punctuation():
    assert ESKD.normalize_name("Колесо  зубчатое.") == ESKD.normalize_name("колесо зубчатое")
    assert ESKD.normalize_name("Редуктор колёсный") == ESKD.normalize_name("Редуктор колесный")
    assert ESKD.normalize_name("Водило") != ESKD.normalize_name("Водило планетарное")


def test_litera_order():
    assert ESKD.normalize_litera("01") == "О1"
    assert ESKD.litera_rank("О") < ESKD.litera_rank("О1") < ESKD.litera_rank("А")
    assert ESKD.litera_rank("X") is None


def test_document_codes_come_from_the_dictionary():
    words = ESKD.words
    assert ESKD.normalize_designation("АРМ.303411.000 ЖЖ") == "АРМ.303411.000"  # not a code: left out
    eskd = Designations(words.model_copy(update={"document_codes": (*words.document_codes, "ЖЖ")}))
    assert eskd.normalize_designation("АРМ.303411.000 ЖЖ") == "АРМ.303411.000 ЖЖ"


def test_a_kit_reads_designations_by_the_grammars_its_file_names_show():
    cut = "ИМКР.7152.001"  # a classifier designation OCR has cut: it looks like the decimal system
    assert ESKD.find_designations(cut) != []  # every grammar is on outside a kit
    classifier = ESKD.for_kit(["АБВГ.123456.001 Вал", "АБВГ.123456.002 СБ Привод"])
    assert classifier.grammars == ["classifier"] and classifier.find_designations(cut) == []
    maker = ESKD.for_kit(["АБВГ.02.115 Плита", "АБВГ.02.116 СБ Рама"])
    assert maker.grammars == ["classifier", "decimal"]  # the classifier is always on: borrowed documents keep it
    assert [d for d, _, _ in maker.find_designations("АБВГ.02.115; АРМ.303411.000; А1Б23-1234567")] == [
        "АБВГ.02.115",
        "АРМ.303411.000",
    ]
    assert ESKD.for_kit(["Плита", "IMG_2041"]) is ESKD  # no designation in the names: every grammar stays on


@pytest.mark.parametrize(
    ("text", "number"),
    [("–", "–"), ("-", "–"), ("01", "01"), ("1", "01"), ("-03", "03"), ("Кол.", None), ("", None), ("x", None)],
)
def test_the_number_of_a_variant_at_the_top_of_its_column(text, number):
    assert variant_number(text) == number


@pytest.mark.parametrize(
    ("text", "short"),
    [("-03", ("03", None)), ("– 01", ("01", None)), ("-01СБ", ("01", "СБ")), ("-01 СБ", ("01", "СБ")), ("-1", None)],
)
def test_a_shortened_designation_names_a_variant(text, short):
    assert shortened(text) == short


def test_a_variant_splits_into_its_base_and_number():
    assert split_variant("АБВГ.545648.519-02 СБ") == ("АБВГ.545648.519", "02")
    assert split_variant("АБВГ.545648.519") == ("АБВГ.545648.519", "–")
    assert variant_designation("АБВГ.545648.519", "02") == "АБВГ.545648.519-02"
    assert variant_designation("АБВГ.545648.519", "–") == "АБВГ.545648.519"


@pytest.mark.parametrize("read", ["TEXM.304125.001. СБ", "ТЕХМ.304125.001.СБ", "ТЕХМ.304125.001 . СБ"])
def test_a_point_a_reader_puts_before_the_code_keeps_the_code(read):
    """The model read «TEXM.304125.001. СБ» off a scan: without its code the assembly drawing became a part drawing
    under the designation of the specification of its assembly."""
    assert ESKD.normalize_designation(read) == "ТЕХМ.304125.001 СБ"
    assert ESKD.normalize_designation("ТЕХМ.304125.001. Сборочный чертёж") == "ТЕХМ.304125.001"
