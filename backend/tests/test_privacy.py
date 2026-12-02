"""Property tests for the pure-DP outsourcing mechanism (no database needed)."""
import math

import numpy as np

from src.domain import privacy
from src.domain.fixture import sample_rows


def _records(rows, score_by_id, excursion_by_id=None):
    excursion_by_id = excursion_by_id or {}
    return [
        {
            "id": row["id"],
            "isolation_score": score_by_id[row["id"]],
            "largest_excursion": excursion_by_id.get(row["id"], "amps"),
            "priority": 0,
            "review": False,
        }
        for row in rows
    ]


def _rows(machines, per_machine=3):
    rows = []
    counter = 0
    for machine in machines:
        for _ in range(per_machine):
            rows.append({"id": f"obs-{counter:03d}", "machine_no": machine})
            counter += 1
    return rows


def _smoothed_probability(hits, trials, smoothing=1.0):
    return (hits + smoothing) / (trials + 2 * smoothing)


def test_dispatch_is_deterministic_under_a_fixed_seed():
    rows = _rows(["M01", "M02", "M03"])
    scores = {row["id"]: 0.1 + (len(row["id"]) % 5) * 0.15 for row in rows}
    records = _records(rows, scores)
    first, mechanism_first = privacy.build_dispatch(rows, records, seed=20261201)
    second, mechanism_second = privacy.build_dispatch(rows, records, seed=20261201)
    assert first == second
    assert mechanism_first == mechanism_second
    assert mechanism_first["seed"] == 20261201


def test_document_exposes_only_machine_order_and_first_signal():
    rows = _rows(["M01", "M02"])
    scores = {row["id"]: 0.7 for row in rows}
    document, mechanism = privacy.build_dispatch(rows, _records(rows, scores), seed=7)
    allowed = {"rank", "machine_no", "first_signal"}
    assert all(set(entry) == allowed for entry in document)
    assert {entry["first_signal"] for entry in document} <= {"out_of_bound", "in_band"}
    # Pure differential privacy: no delta budget is ever consumed.
    assert mechanism["delta"] == 0.0
    assert mechanism["definition"] == "pure_epsilon_differential_privacy"


def test_permutation_covers_every_machine_once():
    machines = [f"M{i:02d}" for i in range(1, 9)]
    rows = _rows(machines)
    scores = {row["id"]: 0.5 for row in rows}
    document, _ = privacy.build_dispatch(rows, _records(rows, scores), seed=11)
    assert [entry["rank"] for entry in document] == list(range(1, len(machines) + 1))
    assert sorted(entry["machine_no"] for entry in document) == sorted(machines)


def test_exponential_mechanism_prefers_higher_utility():
    rng = np.random.default_rng(np.random.PCG64(3))
    utilities = [("M01", 0.05), ("M99", 0.95)]
    trials = 6000
    high_first = sum(
        privacy.private_order(utilities, privacy.RANKING_EPSILON, rng)[0][0] == "M99"
        for _ in range(trials)
    )
    observed = high_first / trials
    analytic = math.exp(privacy.RANKING_EPSILON * 0.95 / 2) / (
        math.exp(privacy.RANKING_EPSILON * 0.95 / 2)
        + math.exp(privacy.RANKING_EPSILON * 0.05 / 2)
    )
    assert observed > 0.5  # the more anomalous machine is favoured
    assert abs(observed - analytic) < 0.03  # and the bias matches the exponential law


def test_exponential_order_respects_epsilon_dp_across_machine_group_change():
    # Adjacent inputs differ by one machine's whole group, moving its clipped
    # utility by the maximum of 1.0; the other machine is fixed.
    rng = np.random.default_rng(np.random.PCG64(101))
    present = [("MA", 0.9), ("MB", 0.5)]
    removed = [("MA", 0.0), ("MB", 0.5)]
    trials = 12000
    hits_present = sum(
        privacy.private_order(present, privacy.RANKING_EPSILON, rng)[0][0] == "MA"
        for _ in range(trials)
    )
    hits_removed = sum(
        privacy.private_order(removed, privacy.RANKING_EPSILON, rng)[0][0] == "MA"
        for _ in range(trials)
    )
    p_present = _smoothed_probability(hits_present, trials)
    p_removed = _smoothed_probability(hits_removed, trials)
    # Both directions of every event must satisfy the epsilon bound.
    assert math.log(p_present / p_removed) <= privacy.RANKING_EPSILON + 0.1
    assert math.log((1 - p_removed) / (1 - p_present)) <= privacy.RANKING_EPSILON + 0.1


def test_laplace_first_signal_respects_epsilon_dp():
    epsilon = privacy.SIGNAL_EPSILON
    trials = 20000
    rng = np.random.default_rng(np.random.PCG64(202))

    def signal_rate(oob):
        rows = _rows(["M01"])
        excursion = {row["id"]: ("amps" if oob else "load_kg") for row in rows}
        true_hits = 0
        for _ in range(trials):
            result = privacy.private_first_signal(["M01"], rows, excursion, epsilon, rng)
            true_hits += int(result["M01"])
        return _smoothed_probability(true_hits, trials)

    p_one = signal_rate(True)   # adjacent dataset: machine group present, indicator 1
    p_zero = signal_rate(False)  # removed, indicator 0
    assert math.log(p_one / p_zero) <= epsilon + 0.05
    assert math.log((1 - p_zero) / (1 - p_one)) <= epsilon + 0.05
    # Sanity against the closed-form Laplace tail (scale = 1/epsilon = 2.5).
    assert abs(p_one - (1 - 0.5 * math.exp(-0.5 / (1 / epsilon)))) < 0.02


def test_adding_a_machine_group_leaves_other_utilities_unchanged():
    base = _rows(["M01", "M02"])
    extended = base + _rows(["M03"])
    scores = {row["id"]: 0.4 for row in base}
    scores.update({row["id"]: 0.9 for row in extended if row["machine_no"] == "M03"})
    before = dict(privacy.machine_utilities(["M01", "M02"], scores, base))
    after = dict(privacy.machine_utilities(["M01", "M02", "M03"], scores, extended))
    assert after["M01"] == before["M01"]
    assert after["M02"] == before["M02"]
    assert "M03" in after  # parallel composition: only the new machine is affected


def test_clipping_bounds_utility_sensitivity_to_one():
    rows = _rows(["M01"])
    assert privacy.clip_score(7.5) == privacy.SCORE_CEIL
    assert privacy.clip_score(-3.0) == privacy.SCORE_FLOOR
    utilities = privacy.machine_utilities(
        ["M01"], {row["id"]: 5.0 for row in rows}, rows
    )
    assert utilities == [("M01", 1.0)]


def test_monthly_budget_admits_exactly_four_dispatches():
    assert privacy.DISPATCH_EPSILON == privacy.RANKING_EPSILON + privacy.SIGNAL_EPSILON
    assert privacy.MONTHLY_EPSILON_BUDGET / privacy.DISPATCH_EPSILON == 4.0


def test_end_to_end_dispatch_over_demo_fleet():
    rows = sample_rows()
    machines = sorted({row["machine_no"] for row in rows})
    scores = {row["id"]: (0.2 if int(row["id"].split("-")[1]) % 19 else 0.9) for row in rows}
    excursions = {
        row["id"]: ("amps" if int(row["id"].split("-")[1]) % 19 else "load_kg")
        for row in rows
    }
    document, mechanism = privacy.build_dispatch(rows, _records(rows, scores, excursions), seed=99)
    assert len(document) == len(machines)
    assert [entry["rank"] for entry in document] == list(range(1, len(machines) + 1))
    assert mechanism["epsilon_cost"] == privacy.DISPATCH_EPSILON
