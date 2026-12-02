"""Input contract tests, including the fixed machine number column."""
import pytest
from pydantic import ValidationError

from src.domain.contract import Observation
from src.errors import Problem
from src.services.csv_ingest import read_upload


VALID = {
    "id": "obs-1",
    "machine_no": "M01",
    "rms_mm_s": 3.5,
    "amps": 12.0,
    "spin_up_s": 40.0,
    "load_kg": 6.0,
}


def test_observation_requires_machine_number():
    payload = {k: v for k, v in VALID.items() if k != "machine_no"}
    with pytest.raises(ValidationError):
        Observation.model_validate(payload)


def test_observation_rejects_extra_field():
    payload = {**VALID, "isolation_score": 0.9}
    with pytest.raises(ValidationError):
        Observation.model_validate(payload)


def test_machine_number_pattern_is_strict():
    with pytest.raises(ValidationError):
        Observation.model_validate({**VALID, "machine_no": "M 01!"})


def test_csv_ingest_accepts_machine_column():
    header = "id,machine_no,rms_mm_s,amps,spin_up_s,load_kg"
    line = "obs-1,M01,3.5,12,40,6"
    batch = read_upload("laundry-fleet.csv", (header + "\n" + line + "\n").encode())
    assert batch.rows[0].machine_no == "M01"


def test_csv_ingest_rejects_missing_machine_column():
    header = "id,rms_mm_s,amps,spin_up_s,load_kg"
    line = "obs-1,3.5,12,40,6"
    with pytest.raises(Problem) as exc:
        read_upload("laundry-fleet.csv", (header + "\n" + line + "\n").encode())
    assert exc.value.code == "invalid_csv"
