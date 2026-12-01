"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    slip = i % 19 == 0
    load = rng.uniform(1.4, 10)
    return {"rms_mm_s": rng.normal(3.8 + slip * 11 + load * 0.18, 0.33),
            "amps": rng.normal(12 - slip * 4 + load * 0.6, 0.9),
            "spin_up_s": rng.normal(42 + slip * 55 + load * 3.7, 2.3), "load_kg": load}


def sample_rows():
    rng = np.random.default_rng(569)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"laundry-{i + 1:03d}", **values})
    return rows
