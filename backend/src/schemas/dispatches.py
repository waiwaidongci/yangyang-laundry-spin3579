from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from src.enums import Shift


class DispatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    shift: Shift


class DispatchItem(BaseModel):
    id: UUID
    run_id: UUID
    dataset_id: UUID
    dataset_sha256: str
    period: str
    shift: Shift
    epsilon_cost: float
    machine_count: int
    created_at: datetime


class DispatchEntry(BaseModel):
    rank: int
    machine_no: str
    first_signal: str


class DispatchDetail(DispatchItem):
    document: list[DispatchEntry]
    mechanism: dict[str, Any]


class BudgetSummary(BaseModel):
    period: str
    total_epsilon: float
    spent_epsilon: float
    remaining_epsilon: float
