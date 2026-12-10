"""7일 블록 12개의 주 평균."""

from datetime import date, timedelta

from garmin_fitness.config import WINDOW_WEEKS


def block_range(k: int, snapshot: date) -> tuple[date, date]:
    """블록 k(0~11)의 첫날과 마지막 날(둘 다 포함).

    블록 k = [snapshot − 7·(11−k) − 6, snapshot − 7·(11−k)]. 블록 11은 snapshot으로 끝납니다.
    """
    end = snapshot - timedelta(days=7 * (WINDOW_WEEKS - 1 - k))
    return end - timedelta(days=6), end


def _block_of(d: date, snapshot: date) -> int | None:
    """날짜 d가 속한 블록 번호. 창(snapshot−83일 ~ snapshot) 밖이면 None."""
    first, _ = block_range(0, snapshot)
    if first <= d <= snapshot:
        return (d - first).days // 7
    return None


def blocks(obs: list[tuple[date, float]], snapshot: date) -> dict[int, float | None]:
    """블록 번호 0~11 → 그 주 관측값의 평균. 관측이 없는 주는 None입니다.

    창 밖의 관측은 무시합니다.
    """
    sums = {k: [0.0, 0] for k in range(WINDOW_WEEKS)}
    for d, v in obs:
        k = _block_of(d, snapshot)
        if k is not None:
            sums[k][0] += v
            sums[k][1] += 1
    return {k: (s / n if n else None) for k, (s, n) in sums.items()}


def counts(obs: list[tuple[date, float]], snapshot: date) -> dict[int, int]:
    """블록별 관측 수 (확인용)."""
    out = {k: 0 for k in range(WINDOW_WEEKS)}
    for d, _v in obs:
        k = _block_of(d, snapshot)
        if k is not None:
            out[k] += 1
    return out
