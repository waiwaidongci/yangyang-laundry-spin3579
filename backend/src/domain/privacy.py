"""Pure differential privacy for the outsourcing view.

Threat model and guarantee
--------------------------
The internal team keeps the raw Isolation Forest scores.  The outsourcing team
only ever sees a *sanitized* view: a fixed machine number, a dewatering repair
order, and the first signal to inspect.  No scores or measurements leave the
service.

The machine numbers form a **fixed, public fleet** (the building's installed
machines).  That fleet is the output universe and is not itself private data;
only the monthly observations are.  This keeps the exponential mechanism's
candidate set constant across neighbouring datasets, which its standard
epsilon-DP proof requires.

The adjacency relation is machine-level: two monthly datasets are neighbours
when one can be obtained from the other by adding or removing the *entire*
group of observations of a single machine.  The mechanisms below are
pure (epsilon, delta=0)-differentially private under that relation:

* the repair order is sampled with the exponential mechanism over the fixed
  fleet, whose utility is the per-machine maximum clipped anomaly score
  (sensitivity 1 after clipping to [0, 1]).  Sampling the full ranking without
  replacement keeps the same epsilon and preserves every machine's relative
  placement;
* each first-check signal is released with the Laplace mechanism on a
  clipped, machine-local indicator (sensitivity 1).  Per machine the signals
  draw on disjoint observations, so parallel composition means the whole
  vector still costs one ``signal_epsilon``.

Both are pure mechanisms (no Gaussian noise, no delta).  Sequential
composition gives a fixed cost per dispatch of
``ranking_epsilon + signal_epsilon``, which the caller charges against the
shared monthly budget.
"""
import math
import secrets

import numpy as np


# Anomaly scores are clipped before they touch a private mechanism so the
# global sensitivity is a documented constant rather than data dependent.
SCORE_FLOOR = 0.0
SCORE_CEIL = 1.0
RANKING_EPSILON = 0.6
SIGNAL_EPSILON = 0.4
# A single dispatch therefore always costs exactly one epsilon.
DISPATCH_EPSILON = RANKING_EPSILON + SIGNAL_EPSILON
MONTHLY_EPSILON_BUDGET = 4.0
RNG_NAME = "numpy.random.PCG64"


def _rng(seed: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(seed))


def new_seed() -> int:
    """Fresh, unsigned 64-bit seed for one dispatch."""
    return secrets.randbits(64)


def clip_score(value: float) -> float:
    return float(min(SCORE_CEIL, max(SCORE_FLOOR, value)))


def machine_utilities(machine_nos, score_by_id, rows):
    """Highest clipped anomaly score observed on each machine.

    Returned as a list of ``(machine_no, utility)`` pairs following the order
    in which machines first appear in the batch.  Clipping makes the utility
    1-sensitive to the addition or removal of one machine's whole group.
    """
    scores = {}
    for row in rows:
        machine = row["machine_no"]
        clipped = clip_score(score_by_id[row["id"]])
        scores[machine] = clipped if machine not in scores else max(scores[machine], clipped)
    ordered = []
    seen = set()
    for machine in machine_nos:
        if machine not in seen:
            seen.add(machine)
            ordered.append((machine, scores[machine]))
    return ordered


def private_order(utilities, epsilon, rng):
    """Exponential mechanism over machines, score-maximization utility.

    Higher utility (more anomalous) makes an earlier rank exponentially more
    likely.  Sampling without replacement preserves the exponential-mechanism
    guarantee for the whole permutation and keeps ties honest.
    """
    remaining = list(utilities)
    ordered = []
    while remaining:
        weights = np.array(
            [math.exp(epsilon * utility / 2.0) for _, utility in remaining], dtype=float,
        )
        probabilities = weights / weights.sum()
        chosen = int(rng.choice(len(remaining), p=probabilities))
        ordered.append(remaining.pop(chosen))
    return ordered


def private_first_signal(machine_nos, rows, excursion_by_id, epsilon, rng):
    """Laplace-mechanism threshold for each machine's first-check signal.

    For every machine we OR the binary "out of bound" excursion indicator over
    all of its cycles (a non-``load_kg`` dominant excursion counts as 1), so
    the machine-level statistic stays in [0, 1].  We then add
    Laplace(1/epsilon) noise and release the boolean threshold.  Adjacent
    datasets differ in the statistic of at most one machine, hence the vector
    is epsilon-DP by parallel composition.
    """
    dominant = {}
    for row in rows:
        machine = row["machine_no"]
        indicator = 1.0 if excursion_by_id[row["id"]] != "load_kg" else 0.0
        dominant[machine] = indicator if machine not in dominant else max(dominant[machine], indicator)
    scale = 1.0 / epsilon
    result = {}
    for machine in machine_nos:
        noisy = dominant.get(machine, 0.0) + rng.laplace(0.0, scale)
        result[machine] = bool(noisy >= 0.5)
    return result


def build_dispatch(rows, records, seed=None):
    """Assemble the full outsourcing document from a succeeded run.

    ``records`` are the run artifact records (raw isolation scores and the
    dominant excursion); ``rows`` are the approved observation batch carrying
    the fixed machine numbers.  Only machine number, repair order and first
    signal are present in the returned document.
    """
    seed = new_seed() if seed is None else int(seed)
    rng = _rng(seed)
    score_by_id = {record["id"]: record["isolation_score"] for record in records}
    excursion_by_id = {record["id"]: record["largest_excursion"] for record in records}

    machine_nos = []
    seen = set()
    for row in rows:
        if row["machine_no"] not in seen:
            seen.add(row["machine_no"])
            machine_nos.append(row["machine_no"])

    utilities = machine_utilities(machine_nos, score_by_id, rows)
    ranked = private_order(utilities, RANKING_EPSILON, rng)
    signals = private_first_signal(machine_nos, rows, excursion_by_id, SIGNAL_EPSILON, rng)

    items = [
        {
            "rank": rank,
            "machine_no": machine,
            "first_signal": "out_of_bound" if signals[machine] else "in_band",
        }
        for rank, (machine, _utility) in enumerate(ranked, 1)
    ]
    mechanism = {
        "definition": "pure_epsilon_differential_privacy",
        "delta": 0.0,
        "adjacency": "add_or_remove_all_observations_of_one_machine",
        "output_universe": "fixed_public_machine_fleet",
        "machine_fleet": machine_nos,
        "rng": RNG_NAME,
        "seed": seed,
        "score_clip": [SCORE_FLOOR, SCORE_CEIL],
        "ranking_mechanism": "exponential",
        "ranking_epsilon": RANKING_EPSILON,
        "signal_mechanism": "laplace",
        "signal_epsilon": SIGNAL_EPSILON,
        "composition": "sequential",
        "epsilon_cost": DISPATCH_EPSILON,
    }
    return items, mechanism
