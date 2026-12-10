"""주 평균에 대한 OLS 선형 회귀."""

from garmin_fitness.config import HORIZON_WEEKS, WINDOW_WEEKS

# 4주 예측 지점: 마지막 주(11) + 4 = 15
PROJECTION_X = WINDOW_WEEKS - 1 + HORIZON_WEEKS


def fit(weekly: dict[int, float | None]) -> tuple[float, float]:
    """(기울기, 절편)을 돌려줍니다.

    x는 실제 주 번호(0~11)이고, 값이 None인 주는 번호를 당기지 않고 건너뜁니다.
    데이터가 있는 주가 2개 미만이면 ValueError입니다.
    """
    pts = [(x, y) for x, y in weekly.items() if y is not None]
    n = len(pts)
    if n < 2:
        raise ValueError("회귀에는 데이터가 있는 주가 2개 이상 필요합니다")
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    sxy = sum((x - mx) * (y - my) for x, y in pts)
    slope = sxy / sxx
    return slope, my - slope * mx


def project(line: tuple[float, float], x: float = PROJECTION_X) -> float:
    """회귀선의 x 값 (기본 x = 15, 4주 뒤)."""
    slope, intercept = line
    return slope * x + intercept
