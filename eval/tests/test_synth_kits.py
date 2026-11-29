"""Findings of the core against the truth of a synthetic kit."""

import synth_kits
from kdcheck.schemas import Discrepancy, KitInfo, Report
from synth.truth import ExpectedDiscrepancy, KitTruth


def _report(*found: tuple[str, str, str]) -> Report:
    return Report(
        kit=KitInfo(id="k", name="k"),
        discrepancies=[
            Discrepancy(id=f"x{i}", rule_id=rule, type=kind, designation=des, title="—", message="—")
            for i, (rule, kind, des) in enumerate(found)
        ],
    )


def test_a_truth_without_a_rule_is_found_by_a_finding_of_its_type():
    """The corpus was frozen before the rule: its truth names the type."""
    truth = KitTruth(root="", documents={})
    truth.discrepancies = [ExpectedDiscrepancy(type="position_anomaly", designation="АБВГ.100000.100")]
    found = synth_kits.compare(_report(("B1.POS.004", "position_anomaly", "АБВГ.100000.100")), truth)
    assert (sum(found["found"].values()), sum(found["extra"].values())) == (1, 0)
    other = synth_kits.compare(_report(("B1.POS.004", "position_anomaly", "АБВГ.100000.200")), truth)
    assert (sum(other["found"].values()), sum(other["extra"].values())) == (0, 1)
