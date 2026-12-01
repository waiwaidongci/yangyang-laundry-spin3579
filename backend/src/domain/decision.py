"""Handoff criterion for 共享洗衣房脱水空转巡检."""


RULE = {"metric": 'score_separation', "operator": '>=', "threshold": 0.04,
        "success_action": 'book_spin_inspections', "fallback_action": 'collect_spin_baseline'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
