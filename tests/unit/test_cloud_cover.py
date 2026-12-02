import datetime

import numpy as np
import pytest
from pyobs.utils.exceptions import InvalidArgumentError

from pyobs_cloudcover.cloud_cover import build_state, fraction
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.pipeline.night.altaz_grid_generator.spherical_alt_az_generator import fibonacci_sphere
from pyobs_cloudcover.sky_query import SkyGrid, SkyPixelQuery

OBS_TIME = datetime.datetime(2026, 3, 20, 22, 0, tzinfo=datetime.UTC)


def sky_grid(points: int = 2000, min_alt: float = 10.0) -> SkyGrid:
    alt, az = fibonacci_sphere(points)
    above = alt >= np.deg2rad(min_alt)
    return SkyGrid(alt[above], az[above])


def query(grid: SkyGrid, value: float) -> SkyPixelQuery:
    return SkyPixelQuery(grid, np.full(len(grid), value))


def test_clear_and_overcast() -> None:
    grid = sky_grid()
    assert fraction(query(grid, 0.0), 90, 0, 90, 0.5) == 0.0
    assert fraction(query(grid, 1.0), 45, 120, 20, 0.5) == 1.0


def test_mean_of_known_values() -> None:
    grid = sky_grid()
    values = np.where(np.rad2deg(grid.alt) > 60, 1.0, 0.0)
    result = fraction(SkyPixelQuery(grid, values), 90, 0, 90, 0.5)
    assert result is not None
    # equal-area grid: share of the sky above 60 deg among positions above 10 deg
    assert result == pytest.approx((1 - np.sin(np.deg2rad(60))) / (1 - np.sin(np.deg2rad(10))), abs=0.03)


def test_masked_area_is_none() -> None:
    grid = sky_grid()
    q = query(grid, 0.0)
    q.mask_radius(np.deg2rad(40), 0.0, np.deg2rad(30))
    assert fraction(q, 40, 0, 20, 0.5) is None
    # partly masked: enough left
    assert fraction(q, 40, 0, 40, 0.1) == 0.0
    # same area, stricter threshold
    assert fraction(q, 40, 0, 40, 0.9) is None


def test_outside_grid_is_none() -> None:
    grid = sky_grid(min_alt=30.0)
    assert fraction(query(grid, 0.0), 5, 0, 3, 0.5) is None
    assert fraction(query(grid, 0.0), 5, 0, 0, 0.5) is None


def test_radius_zero_is_single_position() -> None:
    grid = sky_grid()
    values = np.where(np.rad2deg(grid.alt) > 45, 1.0, 0.0)
    q = SkyPixelQuery(grid, values)
    assert fraction(q, 80, 10, 0, 0.5) == 1.0
    assert fraction(q, 20, 10, 0, 0.5) == 0.0


def test_radius_zero_nan_is_none() -> None:
    grid = sky_grid()
    q = query(grid, 0.0)
    q.mask_radius(np.deg2rad(60), 0.0, np.deg2rad(10))
    assert fraction(q, 60, 0, 0, 0.5) is None


@pytest.mark.parametrize(
    "alt,az,radius", [(91, 0, 1), (-91, 0, 1), (45, 0, -1), (45, float("nan"), 1), (45, 0, float("nan"))]
)
def test_invalid_arguments(alt: float, az: float, radius: float) -> None:
    with pytest.raises(InvalidArgumentError):
        fraction(query(sky_grid(), 0.0), alt, az, radius, 0.5)


def test_build_state_day() -> None:
    info = CloudCoverageInfo(query(sky_grid(), 0.25), None, OBS_TIME, pipeline="day")
    state = build_state(info, 20.0, 0.5)
    assert state.total == pytest.approx(0.25)
    assert state.zenith == pytest.approx(0.25)
    assert state.extinction is None
    assert state.limiting_magnitude is None
    assert state.sky_brightness is None
    assert state.pipeline == "day"
    assert state.obs_time.datetime == OBS_TIME.replace(tzinfo=None)


def test_build_state_night() -> None:
    grid = sky_grid()
    info = CloudCoverageInfo(
        query(grid, 0.0),
        None,
        OBS_TIME,
        value_query=query(grid, 5.5),
        value_name="limiting_magnitude",
        pipeline="night",
        extinction_query=query(grid, 0.2),
        sky_brightness=21.3,
    )
    state = build_state(info, 20.0, 0.5)
    assert state.total == 0.0
    assert state.zenith == 0.0
    assert state.sky_brightness == 21.3
    assert state.extinction == pytest.approx(0.2)
    assert state.limiting_magnitude == pytest.approx(5.5)
    assert state.pipeline == "night"


def test_build_state_color_ratio_is_not_limiting_magnitude() -> None:
    grid = sky_grid()
    info = CloudCoverageInfo(query(grid, 0.0), None, OBS_TIME, value_query=query(grid, 0.7), value_name="color_ratio")
    assert build_state(info, 20.0, 0.5).limiting_magnitude is None


def test_build_state_fully_masked_is_none() -> None:
    grid = sky_grid()
    info = CloudCoverageInfo(SkyPixelQuery(grid, np.full(len(grid), np.nan)), None, OBS_TIME)
    state = build_state(info, 20.0, 0.5)
    assert state.total is None
    assert state.zenith is None


def test_state_fields() -> None:
    from pyobs.interfaces import CloudCoverState

    from pyobs_cloudcover.cloud_cover import state_fields

    state = CloudCoverState(total=0.5, extinction=0.1, pipeline="night")
    assert state_fields(state) == {
        "total": 0.5,
        "zenith": None,
        "sky_brightness": None,
        "extinction": 0.1,
        "limiting_magnitude": None,
    }
