"""Daniels-Gilbert VDOT 공식으로 레이스 기록 추정 (VDOT = Garmin VO2 Max 가정)."""

import math

DISTANCES = {"5k": 5000.0, "10k": 10000.0, "half": 21097.5, "full": 42195.0}


def _oxygen_cost(v: float) -> float:
    """D(v): 속도 v(m/분)에서의 산소 소비량."""
    return -4.60 + 0.182258 * v + 0.000104 * v * v


def _fraction(t: float) -> float:
    """P(t): t분 동안 유지할 수 있는 VO2 Max 비율."""
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)


def vdot_for(meters: float, minutes: float) -> float:
    """거리와 기록(분)에 해당하는 VDOT = D(d/t) / P(t)."""
    return _oxygen_cost(meters / minutes) / _fraction(minutes)


def race_time(vdot: float, meters: float) -> float:
    """VDOT로 meters를 달리는 기록(초)을 0.1초 단위로 돌려줍니다.

    vdot_for는 t에 대해 감소하므로 [1분, 1000분]에서 이분법으로 풉니다.
    구간 폭이 0.01초 미만이 될 때까지 좁힌 뒤 0.1초로 반올림합니다.
    """
    lo, hi = 1.0, 1000.0  # 분
    if not (vdot_for(meters, hi) <= vdot <= vdot_for(meters, lo)):
        raise ValueError(f"VDOT {vdot}로는 {meters} m 기록을 구할 수 없습니다")
    while (hi - lo) * 60 >= 0.01:
        mid = (lo + hi) / 2
        if vdot_for(meters, mid) > vdot:
            lo = mid  # 아직 너무 빠름 → 더 오래 걸림
        else:
            hi = mid
    return round((lo + hi) / 2 * 60, 1)


def format_time(seconds: float) -> str:
    """1시간 미만은 M:SS.s, 1시간 이상은 H:MM:SS.s."""
    tenths = round(seconds * 10)
    h, rem = divmod(tenths, 36000)
    m, rem = divmod(rem, 600)
    s, t = divmod(rem, 10)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{t}"
    return f"{m}:{s:02d}.{t}"


def estimates(vdot: float) -> dict[str, str]:
    """5K/10K/하프/풀 추정 기록 문자열."""
    return {name: format_time(race_time(vdot, m)) for name, m in DISTANCES.items()}
