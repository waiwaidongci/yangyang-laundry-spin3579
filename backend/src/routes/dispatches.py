from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse, Response

from src.enums import Role
from src.principal import current_user, require
from src.schemas.dispatches import (
    BudgetSummary,
    DispatchDetail,
    DispatchInput,
    DispatchItem,
)
from src.services import dispatches


router = APIRouter(prefix="/dispatches", tags=["Outsourcing dispatches"])


@router.post(
    "",
    response_model=DispatchItem,
    status_code=201,
    responses={
        200: {"model": DispatchItem, "description": "Idempotent replay: the original dispatch is returned without re-charging."},
        409: {"description": "Run not approved/complete, already dispatched, or the monthly budget is exhausted."},
        400: {"description": "An Idempotency-Key header is required."},
    },
)
def issue(
    data: DispatchInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=96)],
    user=Depends(require(Role.REVIEWER)),
):
    item, created = dispatches.issue(data, user["id"], key)
    payload = DispatchItem.model_validate(item).model_dump(mode="json")
    # A replayed key returns the original order with 200 rather than a new 201.
    return JSONResponse(payload, status_code=201 if created else 200)


@router.get("/budget", response_model=BudgetSummary)
def read_budget(
    period: Annotated[str | None, Query(pattern=r"^[0-9]{4}-[0-9]{2}$")] = None,
    _user=Depends(current_user),
):
    return dispatches.budget(period)


@router.get("", response_model=list[DispatchItem])
def list_dispatches(
    period: Annotated[str | None, Query(pattern=r"^[0-9]{4}-[0-9]{2}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return dispatches.list_dispatches(period, limit, offset)


@router.get("/{dispatch_id}", response_model=DispatchDetail)
def read_dispatch(dispatch_id: UUID, _user=Depends(current_user)):
    return dispatches.detail(dispatch_id)


@router.get("/run/{run_id}/document")
def run_document(run_id: UUID, _user=Depends(current_user)):
    row = dispatches.document_for_run(run_id)
    return {
        "dispatch_id": row["id"],
        "run_id": row["run_id"],
        "dataset_sha256": row["dataset_sha256"],
        "period": row["period"],
        "document": row["document"],
    }


@router.get("/run/{run_id}/document.csv", response_class=Response)
def run_document_csv(run_id: UUID, _user=Depends(current_user)):
    row = dispatches.document_for_run(run_id)
    return Response(
        dispatches.render_csv(row), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="dispatch-{run_id}.csv"'},
    )
