"""대시보드 표시 형식 (Task 8, 사용자 확정 2026-12-10).

- analytics_json은 반올림하지 않습니다. 화면에 보일 때만 여기서 반올림합니다.
- 자릿수: 현재값·12주 변화·4주 예측은 소수 1자리, 주당 기울기는 소수 2자리.
- 변화와 기울기는 부호를 붙입니다(+1.5, -0.12).
- AC3는 화면 값과 "analytics_json 값을 이 자릿수로 반올림한 값"을 비교합니다.
- VDOT 기록은 analytics_json에 이미 문자열로 있어 그대로 쓰고, 기록마다 '(추정)'을 붙입니다.
"""

from garmin_fitness.analytics import analyze

VALUE_DIGITS = 1
SLOPE_DIGITS = 2
MISSING = "—"

METRIC_LABELS = {
    "vo2max": "VO2max",
    "hrv": "HRV (ms)",
    "sleep": "수면 점수",
    "resting_hr": "안정시 심박 (bpm)",
    "body_battery": "Body Battery",
}

RACE_LABELS = {"5k": "5K", "10k": "10K", "half": "하프", "full": "풀"}

STATUS_NOTES = {
    analyze.STATUS_INSUFFICIENT: "데이터 부족: 데이터가 있는 주가 4주 미만이라 현재값만 보여 줍니다.",
    analyze.STATUS_UNSUPPORTED: "지원 안 됨: 12주 동안 관측값이 없습니다.",
}


def value(v: float | None) -> str:
    return MISSING if v is None else f"{v:.{VALUE_DIGITS}f}"


def delta(v: float | None) -> str:
    return MISSING if v is None else f"{v:+.{VALUE_DIGITS}f}"


def slope(v: float | None) -> str:
    return MISSING if v is None else f"{v:+.{SLOPE_DIGITS}f}/주"


def estimate(record: str | None) -> str:
    """VDOT 기록 하나. 값이 있으면 항상 '(추정)'을 붙입니다."""
    return MISSING if record is None else f"{record} (추정)"


def status_text(status: str) -> str:
    return "정상" if status == analyze.STATUS_OK else status
