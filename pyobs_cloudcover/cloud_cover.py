"""Answers for ``ICloudCover``: cloud fraction in a circle on the sky, and the summary state."""

from __future__ import annotations

import numpy as np
from pyobs.interfaces import CloudCoverState
from pyobs.utils.exceptions import InvalidArgumentError
from pyobs.utils.time import Time

from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.sky_query import SkyPixelQuery


def fraction(query: SkyPixelQuery, alt: float, az: float, radius: float, min_coverage: float) -> float | None:
    """Mean of ``query`` within ``radius`` degrees of ``alt``/``az`` (all in degrees).

    Returns None if less than ``min_coverage`` of the grid positions in that circle have a value (masked, outside
    the image, no star data). Positions are counted, not area: night grids are equal-area, day grids are image
    pixels, which over-weight the horizon somewhat.

    ``radius = 0`` is a single position: the nearest grid position, or None if that is further away than the grid
    spacing.

    Raises:
        InvalidArgumentError: If alt is outside [-90, 90], az is not finite or radius is negative.
    """
    if not -90.0 <= alt <= 90.0:
        raise InvalidArgumentError(f"alt must be in [-90, 90], got {alt}.")
    if not np.isfinite(az):
        raise InvalidArgumentError(f"az must be finite, got {az}.")
    if radius < 0.0 or not np.isfinite(radius):
        raise InvalidArgumentError(f"radius must be zero or positive, got {radius}.")

    grid = query.grid
    alt_rad, az_rad = np.deg2rad(alt), np.deg2rad(az)

    if radius == 0.0:
        # a point outside the part of the sky the grid covers must not return its nearest, far-away neighbour
        index = grid.nearest(alt_rad, az_rad)
        if index is None:
            return None
        if len(grid.within(alt_rad, az_rad, 2.0 * grid.spacing)) == 0:
            return None
        return query.query_nearest_coordinate(alt_rad, az_rad)

    values = query.get_pixels()[grid.within(alt_rad, az_rad, np.deg2rad(radius))]
    if len(values) == 0:
        return None
    known = values[~np.isnan(values)]
    if len(known) == 0 or len(known) / len(values) < min_coverage:
        return None
    return float(np.mean(known))


def _mean(query: SkyPixelQuery | None) -> float | None:
    """Mean over the whole sky, ignoring unknown positions."""
    return None if query is None else query.query_radius(np.pi / 2, 0.0, np.pi)


def build_state(info: CloudCoverageInfo, zenith_radius: float, min_coverage: float) -> CloudCoverState:
    """The summary published as ``CloudCoverState``.

    Args:
        zenith_radius: Radius in degrees around the zenith for ``zenith``.
        min_coverage: See :func:`fraction`.
    """
    query = info.cloud_cover_query
    lim_mag = info.value_query if info.value_name == "limiting_magnitude" else None
    return CloudCoverState(
        total=fraction(query, 90.0, 0.0, 90.0, min_coverage),
        zenith=fraction(query, 90.0, 0.0, zenith_radius, min_coverage),
        sky_brightness=info.sky_brightness,
        extinction=_mean(info.extinction_query),
        limiting_magnitude=_mean(lim_mag),
        pipeline=info.pipeline,
        obs_time=Time(info.obs_time),
    )


def state_fields(state: CloudCoverState) -> dict[str, float | None]:
    """The numbers of the state, as written to the measurement log."""
    return {
        "total": state.total,
        "zenith": state.zenith,
        "sky_brightness": state.sky_brightness,
        "extinction": state.extinction,
        "limiting_magnitude": state.limiting_magnitude,
    }
