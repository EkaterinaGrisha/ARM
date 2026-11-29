"""The sample of a test kit is drawn by kind from the file names, the same for the same seed."""

import gold_sample

NAMES = [
    *(f"АБВГ.02.{100 + i} СБ Узел.jpg" for i in range(5)),
    *(f"АБВГ.02.{100 + i} СП Узел.jpg" for i in range(4)),
    *(f"АБВГ.02.{200 + i} Деталь.jpg" for i in range(20)),
]


def test_a_draw_by_kind_takes_each_count_and_repeats_with_the_seed():
    kinds = {"assembly_drawing": 2, "specification": 3, "part_drawing": 4}
    drawn = gold_sample.draw(NAMES, 7, kinds, None)
    assert drawn == gold_sample.draw(NAMES, 7, kinds, None) != gold_sample.draw(NAMES, 8, kinds, None)
    assert [sum(" СБ " in d for d in drawn), sum(" СП " in d for d in drawn), sum("Деталь" in d for d in drawn)] == [
        2,
        3,
        4,
    ]


def test_a_draw_without_kinds_takes_documents_at_random():
    drawn = gold_sample.draw(NAMES, 7, {}, 12)
    assert len(drawn) == len(set(drawn)) == 12 and drawn == gold_sample.draw(NAMES, 7, {}, 12)


def test_a_second_draw_leaves_out_the_documents_of_the_first():
    first = gold_sample.draw(NAMES, 7, {}, 12)
    second = gold_sample.draw(NAMES, 8, {}, 12, first)
    assert len(second) == 12 and not set(first) & set(second)
