"""Issue the sanitized outsourcing view and read back privacy usage."""
import csv
import io

from src.database import pool
from src.domain import privacy
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, datasets, dispatches as dispatch_model, reviews, runs


def issue(data, actor_id, key):
    if key is None:
        raise Problem(400, "idempotency_key_required",
                      "Outsourcing dispatch requires an Idempotency-Key so retries never double-charge.")
    period = dispatch_model.current_period()
    with pool.connection() as conn:
        # Idempotent replay of a lost receipt is resolved before the budget
        # lock so retries never block on, or consume, the monthly allowance.
        replay = conn.execute(
            "SELECT * FROM dispatches WHERE created_by=%s AND request_key=%s", (actor_id, key),
        ).fetchone()
        if replay is not None:
            if replay["run_id"] != data.run_id:
                raise Problem(409, "request_key_conflict",
                              "Use a different Idempotency-Key for this dispatch.")
            return _summary(replay), False

        run = runs.retrieve(conn, data.run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "run_not_complete", "Dispatch requires a successful run.")
        review = reviews.retrieve(conn, data.run_id)
        if review is None or review["verdict"] != Verdict.APPROVE:
            raise Problem(409, "release_not_approved", "Dispatch requires reviewer approval.")
        if dispatch_model.by_run(conn, data.run_id) is not None:
            # New observations carry a new run id; an already-dispatched run
            # cannot be re-signed.
            raise Problem(409, "dispatch_already_issued",
                          "This run was already dispatched. New observations need a newly signed run.")

        dataset = datasets.retrieve(conn, run["dataset_id"])
        # Both shifts serialize on this single monthly row, so the remaining
        # budget cannot be over-committed by concurrent sign-off.
        budget = dispatch_model.lock_period(conn, period)
        remaining = float(budget["total_epsilon"]) - float(budget["spent_epsilon"])
        if remaining < privacy.DISPATCH_EPSILON:
            raise Problem(409, "monthly_budget_exhausted",
                          "Monthly privacy budget is exhausted; new dispatches are suspended until next month.")

        document, mechanism = privacy.build_dispatch(
            dataset["rows"], run["report"]["artifact"]["records"],
        )
        item, created = dispatch_model.insert_dispatch(
            conn, run_id=run["id"], dataset_id=run["dataset_id"],
            dataset_sha256=run["report"]["dataset_sha256"], period=period, shift=data.shift.value,
            request_key=key, epsilon_cost=privacy.DISPATCH_EPSILON, seed=mechanism["seed"],
            mechanism=mechanism, document=document, actor_id=actor_id,
        )
        if not created:
            # Lost a race with a concurrent identical request; return the
            # winner without charging again.
            return item, False
        dispatch_model.charge(conn, period, privacy.DISPATCH_EPSILON)
        audit.record(conn, actor_id, "dispatch.issued", item["id"],
                     {"run_id": str(run["id"]), "period": period, "shift": data.shift.value,
                      "epsilon_cost": privacy.DISPATCH_EPSILON})
        return item, True


def list_dispatches(period, limit, offset):
    with pool.connection() as conn:
        return dispatch_model.latest(conn, period, limit, offset)


def detail(dispatch_id):
    with pool.connection() as conn:
        row = dispatch_model.retrieve(conn, dispatch_id)
    if row is None:
        raise Problem(404, "dispatch_missing", "Dispatch was not found.")
    return {
        **_summary(row),
        "document": row["document"],
        "mechanism": row["mechanism"],
    }


def document_for_run(run_id):
    with pool.connection() as conn:
        row = dispatch_model.by_run(conn, run_id)
    if row is None:
        raise Problem(404, "dispatch_missing", "No dispatch exists for this run.")
    return row


def budget(period):
    target = period or dispatch_model.current_period()
    with pool.connection() as conn:
        return dispatch_model.budget_summary(conn, target)


def render_csv(row):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=["rank", "machine_no", "first_signal"])
    writer.writeheader()
    for entry in row["document"]:
        # Untrusted machine numbers must not become spreadsheet formulas.
        safe = {
            key: ("'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value)
            for key, value in entry.items()
        }
        writer.writerow(safe)
    return buffer.getvalue()


def _summary(row):
    return {key: row[key] for key in dispatch_model.DISPATCH_SUMMARY.split(", ")}
