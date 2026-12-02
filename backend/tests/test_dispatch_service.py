"""Service-level rules for the shared monthly budget, driven by a fake DB.

A tiny in-memory stand-in reproduces the row-locking and update semantics the
real PostgreSQL connection performs, so the budget/idempotency logic can be
tested without a database.
"""
from types import SimpleNamespace

import pytest
from psycopg.types.json import Jsonb

from src.domain import privacy
from src.errors import Problem
from src.models import dispatches as model
from src.services import dispatches as service


def _unwrap(value):
    return value.obj if isinstance(value, Jsonb) else value


class FakeConn:
    def __init__(self, state):
        self.state = state

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        state = self.state
        text = " ".join(sql.split())

        class Result:
            def __init__(self, row=None):
                self._row = row

            def fetchone(self):
                return self._row

        if "INSERT INTO dp_budget_periods" in text:
            state.budget.setdefault(
                args[0], {"period": args[0], "total_epsilon": float(args[1]), "spent_epsilon": 0.0}
            )
            return Result()
        if "FROM dp_budget_periods WHERE period=%s FOR UPDATE" in text:
            return Result(dict(state.budget[args[0]]))
        if "UPDATE dp_budget_periods" in text:
            state.budget[args[1]]["spent_epsilon"] += float(args[0])
            return Result()
        if "FROM dispatches WHERE created_by=%s AND request_key=%s" in text:
            return Result(state.by_key.get((args[0], args[1])))
        if "FROM dispatches WHERE run_id=%s" in text:
            return Result(state.by_run.get(args[0]))
        if "INSERT INTO dispatches" in text:
            dispatch_id, run_id, dataset_id, checksum, period, shift, request_key, cost, seed = args[:9]
            mechanism, document, actor = _unwrap(args[9]), _unwrap(args[10]), args[12]
            key = (actor, request_key)
            if key in state.by_key:
                return Result(None)
            row = {
                "id": dispatch_id, "run_id": run_id, "dataset_id": dataset_id,
                "dataset_sha256": checksum, "period": period, "shift": shift,
                "epsilon_cost": float(cost), "machine_count": len(document),
                "created_at": "now", "request_key": request_key, "document": document,
                "mechanism": mechanism,
            }
            state.by_key[key] = row
            state.by_run[run_id] = row
            return Result({k: row[k] for k in model.DISPATCH_SUMMARY.split(", ")})
        raise AssertionError(f"Unhandled SQL: {text}")


class FakeState:
    def __init__(self):
        self.budget = {}
        self.by_key = {}
        self.by_run = {}


@pytest.fixture
def patched(monkeypatch):
    state = FakeState()

    def fake_pool():
        return FakeConn(state)

    monkeypatch.setattr(service.pool, "connection", fake_pool)
    return state


def _run(run_id):
    return {
        "id": run_id,
        "dataset_id": f"dataset-{run_id}",
        "state": "succeeded",
        "report": {
            "dataset_sha256": "a" * 64,
            "artifact": {"records": [
                {"id": "obs-1", "isolation_score": 0.9, "largest_excursion": "amps"},
            ]},
        },
    }


def _stubs(monkeypatch, run, approved=True, extra_runs=()):
    runs_by_id = {str(item["id"]): item for item in (run, *extra_runs)}
    monkeypatch.setattr(
        service.runs, "retrieve",
        lambda conn, run_id: runs_by_id.get(str(run_id)),
    )
    monkeypatch.setattr(
        service.reviews, "retrieve",
        lambda conn, run_id: {"verdict": "approve"} if approved else None,
    )

    def by_run(conn, run_id):
        return conn.state.by_run.get(run_id)

    monkeypatch.setattr(service.dispatch_model, "by_run", by_run)
    monkeypatch.setattr(
        service.datasets, "retrieve",
        lambda conn, dataset_id: {"rows": [{"id": "obs-1", "machine_no": "M01"}]},
    )
    monkeypatch.setattr(
        service.privacy, "build_dispatch",
        lambda rows, records: (
            [{"rank": 1, "machine_no": "M01", "first_signal": "out_of_bound"}],
            {"seed": 123, "epsilon_cost": privacy.DISPATCH_EPSILON},
        ),
    )
    audit_calls = []
    monkeypatch.setattr(service.audit, "record", lambda *a: audit_calls.append(a))
    return audit_calls


def _input(run_id, shift="day"):
    return SimpleNamespace(run_id=run_id, shift=SimpleNamespace(value=shift))


def test_issue_charges_once_then_replays_original(patched, monkeypatch):
    run = _run("run-1")
    audit_calls = _stubs(monkeypatch, run)
    first, created_first = service.issue(_input("run-1"), "reviewer-1", "key-1")
    second, created_second = service.issue(_input("run-1"), "reviewer-1", "key-1")

    assert created_first is True and created_second is False
    assert first["id"] == second["id"]
    spent = patched.budget[model.current_period()]["spent_epsilon"]
    assert spent == pytest.approx(privacy.DISPATCH_EPSILON)  # not doubled on retry
    assert len(audit_calls) == 1


def test_budget_exhaustion_blocks_new_dispatches(patched, monkeypatch):
    period = model.current_period()
    patched.budget[period] = {
        "period": period,
        "total_epsilon": privacy.MONTHLY_EPSILON_BUDGET,
        "spent_epsilon": privacy.MONTHLY_EPSILON_BUDGET,  # fully spent
    }
    run = _run("run-2")
    _stubs(monkeypatch, run)
    with pytest.raises(Problem) as exc:
        service.issue(_input("run-2"), "reviewer-1", "key-2")
    assert exc.value.code == "monthly_budget_exhausted"
    # No dispatch row was created and the ledger was not modified.
    assert patched.by_run == {}
    assert patched.budget[period]["spent_epsilon"] == privacy.MONTHLY_EPSILON_BUDGET


def test_two_shifts_share_one_monthly_ledger(patched, monkeypatch):
    run_a, run_b = _run("run-3"), _run("run-4")
    _stubs(monkeypatch, run_a, extra_runs=(run_b,))
    service.issue(_input("run-3", "day"), "reviewer-1", "key-day")
    service.issue(_input("run-4", "night"), "reviewer-2", "key-night")
    period = model.current_period()
    assert len(patched.by_run) == 2
    assert patched.budget[period]["spent_epsilon"] == pytest.approx(2 * privacy.DISPATCH_EPSILON)


def test_dispatch_requires_approval(patched, monkeypatch):
    run = _run("run-5")
    _stubs(monkeypatch, run, approved=False)
    with pytest.raises(Problem) as exc:
        service.issue(_input("run-5"), "reviewer-1", "key-5")
    assert exc.value.code == "release_not_approved"


def test_issue_requires_idempotency_key(patched):
    with pytest.raises(Problem) as exc:
        service.issue(_input("run-6"), "reviewer-1", None)
    assert exc.value.code == "idempotency_key_required"


def test_render_csv_guards_formula_injection():
    row = {"document": [
        {"rank": 1, "machine_no": "M03", "first_signal": "out_of_bound"},
        {"rank": 2, "machine_no": "-M04", "first_signal": "in_band"},
    ]}
    output = service.render_csv(row)
    lines = output.strip().splitlines()
    assert lines[0] == "rank,machine_no,first_signal"
    assert lines[1] == "1,M03,out_of_bound"
    assert lines[2].startswith("2,'-M04,")  # leading apostrophe neutralizes the formula
