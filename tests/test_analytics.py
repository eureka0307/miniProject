"""분석 테스트 (AC2). 네트워크 없이 손으로 만든 관측값과 녹화 응답만 씁니다.

AC2: snapshot_date가 정해진 픽스처에서, 러닝 지표의 현재값·12주 변화·주당 기울기·x=15 예측이
기대값과 1e-6 이내로, VDOT '추정' 기록은 0.1초 이내로 일치한다(VDOT 50 검산 기준 포함).
회복 지표는 현재값·변화·기울기만 있고 예측은 없다. '데이터 부족'(관측 1건 이상, 데이터가 있는 주
4주 미만, 현재값만 표시)과 '지원 안 됨'(관측 0건)은 서로 다른 상태다. 스키마 검사 실패는 어떤
상태도 바꾸지 않는다.

기대값은 분석 코드를 부르지 않고 손으로 계산해 분수로 적었습니다(아래 각 픽스처의 주석).
"""

import math
from datetime import date, timedelta

import pytest

from garmin_fitness import cache, sync
from garmin_fitness.analytics import analyze, vdot

SNAP = date(2026, 12, 9)
TOL = 1e-6
VDOT_TOL_SEC = 0.1


def day_in_week(k: int, offset: int = 0) -> date:
    """블록 k(0~11)의 날짜. 블록 k의 마지막 날 = SNAP − 7·(11−k), offset은 그 날에서 며칠 앞인지(0~6)."""
    assert 0 <= offset <= 6
    return SNAP - timedelta(days=7 * (11 - k) + offset)


# ---- VDOT 50 검산 (SERVICE.md 4장, ±0.5초) ----

VDOT50 = {
    "5k": 19 * 60 + 56.0,
    "10k": 41 * 60 + 19.6,
    "half": 1 * 3600 + 31 * 60 + 31.2,
    "full": 3 * 3600 + 10 * 60 + 39.7,
}


@pytest.mark.parametrize("name", list(VDOT50))
def test_vdot50_race_time(name):
    assert abs(vdot.race_time(50, vdot.DISTANCES[name]) - VDOT50[name]) <= 0.5


def test_vdot50_formatted():
    assert vdot.estimates(50) == {
        "5k": "19:56.0", "10k": "41:19.6", "half": "1:31:31.2", "full": "3:10:39.7",
    }


# ---- 러닝 지표 픽스처 (vo2max): 빈 주 6개, 주당 관측 여러 건, 창 밖 관측 포함 ----
#
# 데이터 있는 주와 주 평균:
#   x=0: 48, 49 → 48.5    x=1: 49 → 49      x=3: 49, 50 → 49.5
#   x=5: 50 → 50          x=8: 50, 51, 52 → 51
#   x=11: 52(SNAP−3), 51(SNAP−1) → 51.5
#   빈 주: 2, 4, 6, 7, 9, 10 (번호를 당기지 않고 회귀에서 뺌)
# 창 밖 관측: SNAP−84일(블록 0 앞날) 30, SNAP+1일 99 → 평균·현재값에 쓰지 않음
#
# 현재값 = SNAP 이전 가장 최근 관측 = 51 (SNAP−1)
# 12주 변화 = 51.5 − 48.5 = 3
# 회귀 (n=6): Σx=28, Σy=299.5, Σx²=220, Σxy=1422
#   Sxx = 220 − 28²/6 = 268/3,  Sxy = 1422 − 28·299.5/6 = 73/3
#   기울기 = 73/268,  절편 = 299.5/6 − (73/268)(28/6) = 13037/268
#   x=15 예측 = 13037/268 + 15·73/268 = 14132/268 = 3533/67

RUNNING_OBS = [
    (day_in_week(0, 6), 48.0), (day_in_week(0, 2), 49.0),
    (day_in_week(1, 3), 49.0),
    (day_in_week(3, 5), 49.0), (day_in_week(3, 0), 50.0),
    (day_in_week(5, 4), 50.0),
    (day_in_week(8, 6), 50.0), (day_in_week(8, 3), 51.0), (day_in_week(8, 0), 52.0),
    (SNAP - timedelta(days=3), 52.0), (SNAP - timedelta(days=1), 51.0),
    (SNAP - timedelta(days=84), 30.0),
    (SNAP + timedelta(days=1), 99.0),
]
RUNNING_EXPECTED = {
    "current": 51.0,
    "change_12w": 3.0,
    "slope_per_week": 73 / 268,
    "projection_4w": 3533 / 67,
}


def test_running_fixture_weeks_are_as_designed():
    """픽스처가 주석의 설계대로 블록에 들어가는지 (기대값 계산의 전제)."""
    from garmin_fitness.analytics import weekly

    b = weekly.blocks(RUNNING_OBS, SNAP)
    assert {k for k, v in b.items() if v is None} == {2, 4, 6, 7, 9, 10}
    assert b[0] == 48.5 and b[8] == 51.0 and b[11] == 51.5


@pytest.mark.parametrize("key", list(RUNNING_EXPECTED))
def test_running_metric_values(key):
    out = analyze.analyze_metric("vo2max", RUNNING_OBS, SNAP)
    assert out["status"] == analyze.STATUS_OK
    assert abs(out[key] - RUNNING_EXPECTED[key]) <= TOL


def test_running_metric_keys():
    out = analyze.analyze_metric("vo2max", RUNNING_OBS, SNAP)
    assert set(out) == {
        "status", "current", "change_12w", "slope_per_week", "projection_4w", "vdot_estimates",
    }
    assert out["vdot_estimates"]["label"] == "추정"
    assert set(out["vdot_estimates"]) == {"label", "current", "projected"}


# ---- VDOT 추정 기록: 분석 코드와 별개로 푼 기록과 0.1초 이내 ----

def _reference_seconds(v: float, meters: float) -> float:
    """VDOT 식 D(d/t)/P(t) = v를 t에 대해 뉴턴법으로 풉니다(반올림 없음). 분석 코드와 독립."""
    def g(t):  # t: 분
        speed = meters / t
        d = -4.60 + 0.182258 * speed + 0.000104 * speed * speed
        p = 0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)
        return d / p - v

    t = meters / 250  # 분속 250 m에서 시작
    for _ in range(100):
        h = 1e-6
        step = g(t) / ((g(t + h) - g(t - h)) / (2 * h))
        t -= step
        if abs(step) < 1e-12:
            break
    return t * 60


def _parse(s: str) -> float:
    """'M:SS.s' 또는 'H:MM:SS.s' → 초."""
    parts = [float(p) for p in s.split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def test_reference_solver_matches_vdot50():
    for name, expected in VDOT50.items():
        assert abs(_reference_seconds(50, vdot.DISTANCES[name]) - expected) <= 0.5


@pytest.mark.parametrize("which,vdot_value", [
    ("current", RUNNING_EXPECTED["current"]),
    ("projected", RUNNING_EXPECTED["projection_4w"]),
])
@pytest.mark.parametrize("name", list(vdot.DISTANCES))
def test_vdot_estimates_within_tenth_second(which, vdot_value, name):
    out = analyze.analyze_metric("vo2max", RUNNING_OBS, SNAP)
    got = _parse(out["vdot_estimates"][which][name])
    ref = _reference_seconds(vdot_value, vdot.DISTANCES[name])
    assert abs(got - ref) <= VDOT_TOL_SEC


# ---- 회복 지표 픽스처 (hrv): 0주·11주가 비어 있음 ----
#
# 데이터 있는 주와 주 평균: x=1: 40, 44 → 42   x=2: 45   x=4: 43   x=10: 50, 52 → 51
# 현재값 = 52 (블록 10의 마지막 날 = SNAP−7)
# 12주 변화: 0주가 비어 1주(42), 11주가 비어 10주(51) → 51 − 42 = 9
# 회귀 (n=4): Σx=17, Σy=181, Σx²=121, Σxy=814
#   Sxx = 121 − 17²/4 = 195/4,  Sxy = 814 − 17·181/4 = 179/4,  기울기 = 179/195

RECOVERY_OBS = [
    (day_in_week(1, 5), 40.0), (day_in_week(1, 1), 44.0),
    (day_in_week(2, 3), 45.0),
    (day_in_week(4, 2), 43.0),
    (day_in_week(10, 4), 50.0), (day_in_week(10, 0), 52.0),
]
RECOVERY_EXPECTED = {"current": 52.0, "change_12w": 9.0, "slope_per_week": 179 / 195}


@pytest.mark.parametrize("metric", ["hrv", "sleep", "resting_hr", "body_battery"])
def test_recovery_metric_has_no_projection(metric):
    out = analyze.analyze_metric(metric, RECOVERY_OBS, SNAP)
    assert out["status"] == analyze.STATUS_OK
    assert set(out) == {"status", "current", "change_12w", "slope_per_week"}
    for key, expected in RECOVERY_EXPECTED.items():
        assert abs(out[key] - expected) <= TOL


# ---- 상태 규칙: ok / 데이터 부족 / 지원 안 됨 ----

def _obs_in_weeks(weeks, per_week=2):
    return [(day_in_week(k, i), 40.0 + k + i) for k in weeks for i in range(per_week)]


@pytest.mark.parametrize("metric", ["vo2max", "hrv"])
def test_three_weeks_is_insufficient_current_only(metric):
    obs = _obs_in_weeks([0, 5, 11])  # 관측 6건, 데이터 있는 주 3개
    out = analyze.analyze_metric(metric, obs, SNAP)
    assert out["status"] == analyze.STATUS_INSUFFICIENT == "데이터 부족"
    assert out["current"] == 51.0  # 블록 11의 마지막 날(SNAP) 값 = 40 + 11 + 0
    if metric == "vo2max":
        assert set(out) == {"status", "current", "vdot_estimates"}
        assert set(out["vdot_estimates"]) == {"label", "current"}
        assert out["vdot_estimates"]["current"] == vdot.estimates(51.0)
    else:
        assert set(out) == {"status", "current"}


def test_single_observation_is_insufficient():
    out = analyze.analyze_metric("hrv", [(day_in_week(6, 3), 47.0)], SNAP)
    assert out == {"status": "데이터 부족", "current": 47.0}


def test_four_weeks_is_ok():
    out = analyze.analyze_metric("hrv", _obs_in_weeks([0, 3, 7, 11], per_week=1), SNAP)
    assert out["status"] == analyze.STATUS_OK


@pytest.mark.parametrize("obs", [
    [],
    [(SNAP - timedelta(days=84), 50.0), (SNAP - timedelta(days=200), 49.0)],  # 창 밖만
    [(SNAP + timedelta(days=1), 50.0)],  # snapshot 이후만
], ids=["none", "only_before_window", "only_after_snapshot"])
@pytest.mark.parametrize("metric", ["vo2max", "hrv"])
def test_zero_observations_is_unsupported(metric, obs):
    out = analyze.analyze_metric(metric, obs, SNAP)
    assert out == {"status": "지원 안 됨"}


def test_insufficient_and_unsupported_are_distinct():
    assert analyze.STATUS_INSUFFICIENT != analyze.STATUS_UNSUPPORTED
    result = analyze.build_analytics(
        {"vo2max": RUNNING_OBS, "hrv": [(day_in_week(11), 45.0)]}, SNAP
    )["metrics"]
    assert result["vo2max"]["status"] == "ok"
    assert result["hrv"]["status"] == "데이터 부족"
    for m in ("sleep", "resting_hr", "body_battery"):  # 입력에 없는 지표 = 관측 0건
        assert result[m] == {"status": "지원 안 됨"}


def test_build_analytics_shape():
    out = analyze.build_analytics({"vo2max": RUNNING_OBS, "hrv": RECOVERY_OBS}, SNAP)
    assert out["snapshot_date"] == "2026-12-09"
    assert list(out["metrics"]) == list(analyze.METRICS)
    assert "garmin_race_predictions_reference" not in out


# ---- 스키마 검사 실패는 어떤 상태도 바꾸지 않는다 (녹화 응답 + 임시 SQLite) ----

def _analytics_from_cache(conn, snapshot):
    obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
    return analyze.build_analytics(obs, snapshot, cache.get_latest_race_prediction(conn))


@pytest.mark.parametrize("case", ["number_as_string", "container_wrong_type", "bad_date_format"])
def test_schema_failure_does_not_change_any_status(tmp_path, case):
    import test_sync as ts  # 녹화 응답 가짜 클라이언트와 잘못된 응답 사례를 재사용

    metric, make = ts.BAD_CASES[case]
    good = cache.connect(tmp_path / "good.sqlite")
    bad = cache.connect(tmp_path / "bad.sqlite")
    try:
        for c in (good, bad):
            ts.run(ts.RecordedClient(), c, ts.PREV_SNAP)
        before = _analytics_from_cache(bad, ts.SNAP)

        result = ts.run(ts.RecordedClient(overrides=make()), bad, ts.SNAP)
        assert [m.metric for m in result.metrics if not m.ok] == [metric]
        after = _analytics_from_cache(bad, ts.SNAP)

        # 실패한 지표의 분석 결과(상태 포함)는 실패한 동기화 전과 똑같다
        assert after["metrics"][metric] == before["metrics"][metric]
        # 실패가 새 상태를 만들지 않는다: 모든 지표 상태가 세 가지 중 하나
        allowed = {analyze.STATUS_OK, analyze.STATUS_INSUFFICIENT, analyze.STATUS_UNSUPPORTED}
        assert {m["status"] for m in after["metrics"].values()} <= allowed

        # 다른 지표는 정상 동기화와 같은 결과
        ts.run(ts.RecordedClient(), good, ts.SNAP)
        expected = _analytics_from_cache(good, ts.SNAP)
        for other in analyze.METRICS:
            if other != metric:
                assert after["metrics"][other] == expected["metrics"][other]
    finally:
        good.close()
        bad.close()


def test_sync_module_metrics_match_analytics():
    """동기화하는 지표 목록과 분석하는 지표 목록이 같다."""
    assert set(sync.METRIC_TOOLS) == set(analyze.METRICS)
