"""지표별 분석과 analytics_json 조립.

Task 3 범위: 상태 판정, current, change_12w, slope_per_week, projection_4w, VDOT 추정 기록.
수치는 반올림하지 않습니다(AC2가 1e-6 이내 일치를 요구). 화면 표시 반올림은 Task 8에서 정합니다.
Garmin 레이스 예측 비교값(garmin_race_predictions_reference)은 캐시에 저장된 최신 1건을
그대로 시간 문자열로 바꿔 넣습니다(Task 5). 비교용이며 VDOT 추정과 섞지 않습니다.
"""

from datetime import date

from garmin_fitness.analytics import regression, vdot, weekly

RUNNING_METRICS = frozenset({"vo2max"})
METRICS = ("vo2max", "hrv", "sleep", "resting_hr", "body_battery")

STATUS_OK = "ok"
STATUS_INSUFFICIENT = "데이터 부족"
STATUS_UNSUPPORTED = "지원 안 됨"
MIN_WEEKS = 4
VDOT_LABEL = "추정"


def current(obs: list[tuple[date, float]], snapshot: date) -> float | None:
    """snapshot_date 당일 또는 그 이전의 가장 최근 관측값. 없으면 None."""
    past = [(d, v) for d, v in obs if d <= snapshot]
    return max(past)[1] if past else None


def change_12w(blocks: dict[int, float | None]) -> float:
    """11주 평균 − 0주 평균. 빈 주는 0주에서 앞으로, 11주에서 뒤로 찾습니다."""
    filled = [k for k in sorted(blocks) if blocks[k] is not None]
    if not filled:
        raise ValueError("데이터가 있는 주가 없습니다")
    return blocks[filled[-1]] - blocks[filled[0]]


def status(blocks: dict[int, float | None]) -> str:
    """관측 0건 → 지원 안 됨. 1건 이상이고 데이터 있는 주 < 4 → 데이터 부족. 그 외 ok."""
    filled = sum(1 for v in blocks.values() if v is not None)
    if filled == 0:
        return STATUS_UNSUPPORTED
    if filled < MIN_WEEKS:
        return STATUS_INSUFFICIENT
    return STATUS_OK


def analyze_metric(metric: str, obs: list[tuple[date, float]], snapshot: date) -> dict:
    """한 지표의 analytics_json 항목 (DESIGN 6장 "상태별 출력" 표)."""
    b = weekly.blocks(obs, snapshot)
    st = status(b)
    out: dict = {"status": st}
    if st == STATUS_UNSUPPORTED:
        return out
    running = metric in RUNNING_METRICS
    cur = current(obs, snapshot)
    out["current"] = cur
    if st == STATUS_INSUFFICIENT:
        if running:
            out["vdot_estimates"] = {"label": VDOT_LABEL, "current": vdot.estimates(cur)}
        return out
    line = regression.fit(b)
    out["change_12w"] = change_12w(b)
    out["slope_per_week"] = line[0]
    if running:
        proj = regression.project(line)
        out["projection_4w"] = proj
        out["vdot_estimates"] = {
            "label": VDOT_LABEL,
            "current": vdot.estimates(cur),
            "projected": vdot.estimates(proj),
        }
    return out


def race_reference(race_prediction: tuple[date, dict]) -> dict:
    """캐시의 레이스 예측(초)을 VDOT 추정과 같은 시간 문자열로 바꿉니다. 값이 없으면 None."""
    captured, payload = race_prediction
    out: dict = {"captured_date": captured.isoformat()}
    for key in vdot.DISTANCES:
        sec = payload.get(key)
        out[key] = None if sec is None else vdot.format_time(sec)
    return out


def build_analytics(
    obs_by_metric: dict[str, list[tuple[date, float]]],
    snapshot: date,
    race_prediction: tuple[date, dict] | None = None,
) -> dict:
    """analytics_json. obs_by_metric에 없는 지표는 관측 0건으로 봅니다.

    race_prediction은 cache.get_latest_race_prediction()의 결과입니다. None이면 키를 넣지 않습니다.
    """
    out = {
        "snapshot_date": snapshot.isoformat(),
        "metrics": {
            m: analyze_metric(m, obs_by_metric.get(m, []), snapshot) for m in METRICS
        },
    }
    if race_prediction is not None:
        out["garmin_race_predictions_reference"] = race_reference(race_prediction)
    return out
