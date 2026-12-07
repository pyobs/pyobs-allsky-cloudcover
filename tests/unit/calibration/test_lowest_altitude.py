from typing import Any

import numpy as np
import pytest

from pyobs_cloudcover.calibration import astrometry


class _Model:
    def altaz_to_pix(self, alt: np.ndarray, az: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return np.full(len(alt), 50.0), np.full(len(alt), 50.0)


@pytest.mark.parametrize(
    "fractions, expected",
    [
        # match fraction per 5 deg band, from the zenith down
        ([1.0, 1.0, 1.0, 0.0, 0.0, 1.0], 75.0),  # two bad bands end the search
        ([0.0, 1.0, 0.0, 1.0, 1.0], 65.0),  # single bad bands are skipped, also at the zenith
        ([1.0, 1.0, 0.0], 80.0),  # a bad band at the end doesn't count
        ([0.0, 0.0, 1.0], 90.0),
    ],
)
def test_lowest_reliable_altitude(monkeypatch: pytest.MonkeyPatch, fractions: list[float], expected: float) -> None:
    alt = np.repeat([87.5 - 5 * i for i in range(len(fractions))], 10)
    matched = np.concatenate([np.arange(10) < 10 * f for f in fractions])
    obs = astrometry.Observation(alt, alt, np.deg2rad(alt), alt, alt)

    def match(*args: Any) -> tuple[np.ndarray, None, None]:
        return np.flatnonzero(matched), None, None

    monkeypatch.setattr(astrometry, "_match", match)
    assert astrometry._lowest_reliable_altitude(_Model(), [obs], 1.0, (100, 100)) == expected  # type: ignore[arg-type]
