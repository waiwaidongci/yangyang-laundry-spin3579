"""Score unlabeled cycles and explain the largest robustly scaled excursion."""
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

from src.domain.numeric import matrix, number


FIELDS = ["rms_mm_s", "amps", "spin_up_s", "load_kg"]


def evaluate(rows, params):
    data = matrix(rows, FIELDS)
    if len(np.unique(data, axis=0)) < 5:
        raise ValueError("The spin baseline needs five distinct cycles.")
    scaled = RobustScaler().fit_transform(data)
    model = IsolationForest(n_estimators=96, contamination=params.contamination, random_state=12, n_jobs=1)
    model.fit(scaled)
    scores = -model.score_samples(scaled)
    flags = model.predict(scaled) < 0
    order = np.argsort(-scores, kind="stable")
    count = max(1, int(np.ceil(len(rows) * params.contamination)))
    separation = np.median(scores[order[:count]]) - np.median(scores)
    return {
        "metrics": {"score_separation": number(separation), "candidate_count": int(flags.sum())},
        "diagnostics": {"review_score_cutoff": number(-model.offset_), "scaling": "median and interquartile range"},
        "records": [
            {"id": rows[idx]["id"], "isolation_score": number(scores[idx]), "priority": rank,
             "largest_excursion": FIELDS[np.argmax(np.abs(scaled[idx]))], "review": bool(flags[idx])}
            for rank, idx in enumerate(order, 1)
        ],
    }
