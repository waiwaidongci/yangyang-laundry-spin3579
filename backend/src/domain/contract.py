"""Input contract for 共享洗衣房脱水空转巡检."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-laundry-spin'
TITLE = '共享洗衣房脱水空转巡检'
METHOD = '隔离森林异常检测'
TEAM = '桥厂公寓设备服务班'
WORKFLOW = '结合带载抖动、电流和升速时延学习无标签脱水工况，将有限巡检名额排到疑似空转。'
DOWNSTREAM = '给维修调度交接异常批次、越界主信号和相对得分。'
OUTSOURCING = ('外包仅看固定机号的脱水排修顺序与首查信号；班组仍保留隔离森林原始得分。'
               '外发视图对任一机器整组观测的增删满足纯差分隐私，月度预算由两班共享。')
RESOURCE = 'spin-cycles'
SAMPLE_FILE = 'laundry-bldg7-cycle.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    machine_no: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    rms_mm_s: float = Field(ge=0, le=40)
    amps: float = Field(ge=0, le=60)
    spin_up_s: float = Field(ge=0, le=240)
    load_kg: float = Field(ge=0, le=25)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    contamination: float = Field(0.08, ge=0.02, le=0.25)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
