"""One rule for a correct extraction (eval/gold/README.md, «Что считается верным извлечением»)."""

import scoring
from kdcheck.schemas import Parameter
from synth.truth import ParameterTruth


def test_norm_ignores_what_looks_the_same_on_the_sheet():
    # Latin «A», «C», «E», an en dash, «ё», a decimal point, a line break, quotes and the diameter sign
    typed = "AБВГ.301411.001 — Сталь 45 «ГОСТ»\nКольцо Ø40 4.2 ёмкость"
    read = 'АБВГ.301411.001 - сталь 45 "ГОСТ" Кольцо 40 4,2 емкость'
    assert scoring.norm(typed) == scoring.norm(read)
    assert scoring.norm(None) == scoring.norm("") == ""


def test_norm_keeps_a_wrong_letter_or_digit():
    assert scoring.norm("Кожух") != scoring.norm("Кажух")
    assert scoring.norm("АБВГ.301411.001") != scoring.norm("АБВГ.301411.007")


def _found(**fields) -> Parameter:
    return Parameter(id="p", **{"category": "roughness", "name": "Ra", "text": "Ra 1,6 мкм", **fields})


def test_parameters_match_one_to_one_by_category_and_name():
    want = [ParameterTruth(category="roughness", name="Ra 1,6"), ParameterTruth(category="roughness", name="Ra 1,6")]
    got = [_found(), _found(category="coating", text="Ra 1,6")]
    assert scoring.match_parameters(want, got) == [0, None]


def test_a_value_is_right_only_with_the_numbers_and_unit_of_the_truth():
    want = ParameterTruth(category="roughness", name="Ra 1,6", value=1.6, unit="мкм")
    assert scoring.value_right(want, _found(value=1.6, unit="мкм"))
    assert not scoring.value_right(want, _found(value=3.2, unit="мкм"))
    assert not scoring.value_right(want, _found(value=1.6, unit="мм"))
    assert not scoring.value_right(want, _found())
    plain = ParameterTruth(category="coating", name="Хим. Окс. прм")
    assert not scoring.has_value(plain) and scoring.value_right(plain, _found(category="coating"))


def test_the_it_grade_of_the_truth_is_part_of_the_value():
    want = ParameterTruth(category="dimension_tolerance", name="Ø39+0,025", value=39, value_max=39.025, it_grade=7)
    size = {"category": "dimension_tolerance", "name": "Ø39+0,025", "value": 39, "value_max": 39.025}
    assert scoring.has_value(ParameterTruth(category="general_tolerance", name="IT14", it_grade=14))
    assert scoring.value_right(want, _found(**size, it_grade=7))
    assert not scoring.value_right(want, _found(**size))
    assert scoring.value_right(want.model_copy(update={"it_grade": None}), _found(**size))


CELL = (1, (0.70, 0.90, 0.80, 0.92))
NEXT = (1, (0.70, 0.93, 0.80, 0.95))


def test_a_region_is_right_when_it_points_to_the_value_and_to_no_other():
    assert scoring.region_right(CELL, (1, (0.69, 0.895, 0.82, 0.925)), [CELL, NEXT])
    assert scoring.region_problem(CELL, None, [CELL, NEXT]) == "нет области"
    assert scoring.region_problem(CELL, (2, CELL[1]), [CELL, NEXT]) == "другая страница"
    assert scoring.region_problem(CELL, NEXT, [CELL, NEXT]) == "не там, где значение"
    whole_block = (1, (0.6, 0.85, 0.99, 0.99))
    assert scoring.region_problem(CELL, whole_block, [CELL, NEXT]) == "захватывает другое значение"


def test_the_interval_resamples_units_and_holds_the_share():
    low, high = scoring.interval([(9, 10), (1, 10), (5, 10), (8, 10), (2, 10)])
    assert low < 0.5 < high
    assert scoring.interval([(3, 3), (2, 2)]) == [1.0, 1.0]
    assert scoring.interval([(0, 0)]) is None


def test_the_tree_is_scored_by_edges_under_the_labelled_specifications():
    from types import SimpleNamespace as N

    def row(section, designation, qty):
        return N(section=section, designation=designation, qty=qty)

    spec = N(
        designation="АБВГ.02.100 СП",
        rows=[
            row("Документация", "АБВГ.02.100 СБ", ""),
            row("Сборочные единицы", "АБВГ.02.110", "1"),
            row("Детали", "АБВГ.02.101", "2"),
            row("Детали", "АБВГ.02.102", "4"),
            row("Стандартные изделия", "", "6"),
        ],
    )
    part = lambda d, q: N(designation=d, kind="part", quantity=q, children=[])  # noqa: E731
    other = N(designation="АБВГ.02.900", kind="assembly", quantity=1.0, children=[part("АБВГ.02.901", 1.0)])
    root = N(
        designation="АБВГ.02.100",
        kind="assembly",
        quantity=None,
        children=[
            N(designation="АБВГ.02.100 СБ", kind="document", quantity=None, children=[]),
            N(designation="АБВГ.02.110", kind="assembly", quantity=1.0, children=[]),
            part("АБВГ.02.101", 3.0),
            part("АБВГ.02.103", 1.0),
            other,
        ],
    )
    t = scoring.tree([root], [spec], lambda s: s.split(" ")[0])
    assert (t["edges"], t["report_edges"], t["found"]) == (3, 4, 2)  # under the unlabelled АБВГ.02.900 nothing counts
    assert (t["quantity_checked"], t["quantity_right"]) == (2, 1)
    assert t["by_parent"] == {"АБВГ.02.100": [2, 3, 4]}
