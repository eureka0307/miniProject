"""도구별 응답 스키마 검사와 하루 값 추출 (DESIGN.md 5장, SERVICE.md 4장).

- 검사는 동기화가 읽는 필드만 봅니다. 다른 필드는 무시합니다(vendor 응답이 커도 됨).
- "기록이 없는 날"과 "모양이 틀린 응답"을 구분합니다.
  - 기록 없음: 담는 객체가 없거나 null, 값이 null, 빈 목록 → 그날은 값 없음(None).
  - 모양 틀림: 응답이 객체가 아님, 숫자 자리에 문자열·불리언, 날짜 형식이 아님 등
    → SchemaError. 이때 그 지표는 캐시에 아무것도 쓰지 않습니다.
- 응답의 calendarDate가 요청 날짜와 다르면 그날 값으로 인정하지 않고 건너뜁니다.
- SchemaError 메시지에는 필드 경로와 오류 종류만 넣고, 응답 값은 넣지 않습니다.
"""

from datetime import date
from typing import Annotated, Any, Callable

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, ValidationError

Num = StrictInt | StrictFloat  # bool과 문자열은 거부
DateStr = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class SchemaError(ValueError):
    """응답 모양이 스키마와 다를 때 냅니다. 메시지에 응답 값은 들어가지 않습니다."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---- get_vo2max_and_fitness ----
class _Vo2Generic(_Model):
    calendarDate: DateStr | None = None
    vo2MaxPreciseValue: Num | None = None
    vo2MaxValue: Num | None = None


class _Vo2Metric(_Model):
    generic: _Vo2Generic | None = None


class Vo2maxResponse(_Model):
    max_metrics: list[_Vo2Metric] | None = None


# ---- get_hrv_data ----
class _HrvSummary(_Model):
    calendarDate: DateStr | None = None
    lastNightAvg: Num | None = None


class HrvResponse(_Model):
    hrvSummary: _HrvSummary | None = None


# ---- get_sleep_data ----
class _SleepOverall(_Model):
    value: Num | None = None


class _SleepScores(_Model):
    overall: _SleepOverall | None = None


class _SleepDTO(_Model):
    calendarDate: DateStr | None = None
    sleepScores: _SleepScores | None = None


class SleepResponse(_Model):
    dailySleepDTO: _SleepDTO | None = None


# ---- get_heart_rate_data ----
class _HeartRates(_Model):
    calendarDate: DateStr | None = None
    restingHeartRate: Num | None = None


class HeartRateResponse(_Model):
    heart_rates: _HeartRates | None = None


# ---- get_daily_wellness ----
BODY_BATTERY_LEVEL_KEY = "bodyBatteryLevel"
BODY_BATTERY_LEVEL_INDEX = 2  # 설명자 목록이 없을 때의 기본 위치 (SERVICE.md 4장)


class _BBDescriptor(_Model):
    bodyBatteryValueDescriptorIndex: StrictInt
    bodyBatteryValueDescriptorKey: str


class _Stress(_Model):
    calendarDate: DateStr | None = None
    bodyBatteryValuesArray: list[list[Num | str | None]] | None = None
    bodyBatteryValueDescriptorsDTOList: list[_BBDescriptor] | None = None


class WellnessResponse(_Model):
    stress: _Stress | None = None


# ---- get_race_predictions (비교용) ----
class RacePredictionResponse(_Model):
    calendarDate: DateStr | None = None
    time5K: Num | None = None
    time10K: Num | None = None
    timeHalfMarathon: Num | None = None
    timeMarathon: Num | None = None


def validate(model: type[_Model], data: Any) -> _Model:
    """응답을 검사합니다. 실패하면 값 없이 경로·종류만 담은 SchemaError를 냅니다."""
    if not isinstance(data, dict):
        raise SchemaError(f"응답이 객체가 아님({type(data).__name__})")
    try:
        return model.model_validate(data)
    except ValidationError as e:
        parts = [
            f"{'.'.join(str(p) for p in err['loc']) or '$'}: {err['type']}"
            for err in e.errors(include_input=False, include_url=False)
        ]
        raise SchemaError("; ".join(parts[:3]) + (f" 외 {len(parts) - 3}건" if len(parts) > 3 else "")) from None


def _same_day(cal: str | None, day: date) -> bool:
    return cal == day.isoformat()


def extract_vo2max(data: Any, day: date) -> float | None:
    """max_metrics[0].generic.vo2MaxPreciseValue (없으면 vo2MaxValue)."""
    r = validate(Vo2maxResponse, data)
    if not r.max_metrics or r.max_metrics[0].generic is None:
        return None
    g = r.max_metrics[0].generic
    if not _same_day(g.calendarDate, day):
        return None
    v = g.vo2MaxPreciseValue if g.vo2MaxPreciseValue is not None else g.vo2MaxValue
    return None if v is None else float(v)


def extract_hrv(data: Any, day: date) -> float | None:
    """hrvSummary.lastNightAvg."""
    s = validate(HrvResponse, data).hrvSummary
    if s is None or not _same_day(s.calendarDate, day) or s.lastNightAvg is None:
        return None
    return float(s.lastNightAvg)


def extract_sleep(data: Any, day: date) -> float | None:
    """dailySleepDTO.sleepScores.overall.value."""
    d = validate(SleepResponse, data).dailySleepDTO
    if d is None or not _same_day(d.calendarDate, day):
        return None
    if d.sleepScores is None or d.sleepScores.overall is None or d.sleepScores.overall.value is None:
        return None
    return float(d.sleepScores.overall.value)


def extract_resting_hr(data: Any, day: date) -> float | None:
    """heart_rates.restingHeartRate."""
    h = validate(HeartRateResponse, data).heart_rates
    if h is None or not _same_day(h.calendarDate, day) or h.restingHeartRate is None:
        return None
    return float(h.restingHeartRate)


def extract_body_battery(data: Any, day: date) -> float | None:
    """stress.bodyBatteryValuesArray[*][bodyBatteryLevel 위치]의 최댓값."""
    s = validate(WellnessResponse, data).stress
    if s is None or not _same_day(s.calendarDate, day) or not s.bodyBatteryValuesArray:
        return None
    idx = BODY_BATTERY_LEVEL_INDEX
    if s.bodyBatteryValueDescriptorsDTOList:
        found = [
            d.bodyBatteryValueDescriptorIndex
            for d in s.bodyBatteryValueDescriptorsDTOList
            if d.bodyBatteryValueDescriptorKey == BODY_BATTERY_LEVEL_KEY
        ]
        if not found:
            raise SchemaError(f"stress.bodyBatteryValueDescriptorsDTOList: {BODY_BATTERY_LEVEL_KEY} 없음")
        idx = found[0]
    levels = []
    for i, row in enumerate(s.bodyBatteryValuesArray):
        v = row[idx] if idx < len(row) else None
        if v is None:
            continue
        if isinstance(v, str):
            raise SchemaError(f"stress.bodyBatteryValuesArray.{i}.{idx}: 숫자가 아님")
        levels.append(float(v))
    return max(levels) if levels else None


# 지표 → 하루 값 추출 함수
EXTRACTORS: dict[str, Callable[[Any, date], float | None]] = {
    "vo2max": extract_vo2max,
    "hrv": extract_hrv,
    "sleep": extract_sleep,
    "resting_hr": extract_resting_hr,
    "body_battery": extract_body_battery,
}

RACE_FIELDS = {"5k": "time5K", "10k": "time10K", "half": "timeHalfMarathon", "full": "timeMarathon"}


def parse_race_predictions(data: Any) -> dict:
    """레이스 예측을 {"calendarDate", "5k", "10k", "half", "full"(초)}로 바꿉니다."""
    r = validate(RacePredictionResponse, data)
    out: dict = {"calendarDate": r.calendarDate}
    for key, field in RACE_FIELDS.items():
        v = getattr(r, field)
        out[key] = None if v is None else float(v)
    return out
