"""분석 테스트 (AC2). Task 3에서는 VDOT 50 검산만 둡니다. 나머지는 Task 6."""

import pytest

from garmin_fitness.analytics import vdot

# SERVICE.md 4장 검산 기준 (±0.5초)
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
