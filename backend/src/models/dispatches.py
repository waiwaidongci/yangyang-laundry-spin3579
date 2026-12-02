"""Persistence for the shared monthly privacy budget and outsourcing dispatches."""
from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from src.domain.privacy import MONTHLY_EPSILON_BUDGET


DISPATCH_SUMMARY = (
    "id, run_id, dataset_id, dataset_sha256, period, shift, epsilon_cost, "
    "machine_count, created_at"
)


def current_period() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def lock_period(conn, period: str):
    """Return the month's budget row, creating it under the same lock."""
    conn.execute(
        """INSERT INTO dp_budget_periods(period, total_epsilon)
        VALUES (%s, %s) ON CONFLICT(period) DO NOTHING""",
        (period, MONTHLY_EPSILON_BUDGET),
    )
    return conn.execute(
        "SELECT * FROM dp_budget_periods WHERE period=%s FOR UPDATE", (period,),
    ).fetchone()


def charge(conn, period: str, cost: float):
    conn.execute(
        "UPDATE dp_budget_periods SET spent_epsilon=spent_epsilon+%s, updated_at=now() WHERE period=%s",
        (cost, period),
    )


def budget_summary(conn, period: str):
    row = conn.execute(
        "SELECT * FROM dp_budget_periods WHERE period=%s", (period,),
    ).fetchone()
    if row is None:
        return {
            "period": period,
            "total_epsilon": MONTHLY_EPSILON_BUDGET,
            "spent_epsilon": 0.0,
            "remaining_epsilon": MONTHLY_EPSILON_BUDGET,
        }
    return {
        "period": row["period"],
        "total_epsilon": float(row["total_epsilon"]),
        "spent_epsilon": float(row["spent_epsilon"]),
        "remaining_epsilon": float(row["total_epsilon"] - row["spent_epsilon"]),
    }


def insert_dispatch(conn, *, run_id, dataset_id, dataset_sha256, period, shift, request_key,
                    epsilon_cost, seed, mechanism, document, actor_id):
    created = conn.execute(
        f"""INSERT INTO dispatches(id,run_id,dataset_id,dataset_sha256,period,shift,request_key,
        epsilon_cost,seed,mechanism,document,machine_count,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(created_by,request_key) DO NOTHING RETURNING {DISPATCH_SUMMARY}""",
        (uuid4(), run_id, dataset_id, dataset_sha256, period, shift, request_key, epsilon_cost,
         seed, Jsonb(mechanism), Jsonb(document), len(document), actor_id),
    ).fetchone()
    if created:
        return created, True
    existing = conn.execute(
        f"SELECT {DISPATCH_SUMMARY} FROM dispatches WHERE created_by=%s AND request_key=%s",
        (actor_id, request_key),
    ).fetchone()
    return existing, False


def by_run(conn, run_id):
    return conn.execute("SELECT * FROM dispatches WHERE run_id=%s", (run_id,)).fetchone()


def retrieve(conn, dispatch_id):
    return conn.execute("SELECT * FROM dispatches WHERE id=%s", (dispatch_id,)).fetchone()


def latest(conn, period, limit, offset):
    if period is None:
        query = f"SELECT {DISPATCH_SUMMARY} FROM dispatches"
        args = ()
    else:
        query = f"SELECT {DISPATCH_SUMMARY} FROM dispatches WHERE period=%s"
        args = (period,)
    return conn.execute(
        query + " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s", (*args, limit, offset),
    ).fetchall()
