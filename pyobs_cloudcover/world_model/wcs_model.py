import datetime

import numpy as np
from astroplan import Observer
from astropy import units as u
from astropy.coordinates import Angle, SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from numpy import typing as npt

from pyobs_cloudcover.world_model.hour_angle_converter import HourAngleConverter
from pyobs_cloudcover.world_model.world_model import WorldModel


class WCSModel(WorldModel):
    """World model from a FITS file with a WCS, plus DATE-OBS and the site in LATITUDE/LONGITUD/HEIGHT."""

    def __init__(self, file_path: str) -> None:
        header = fits.getheader(file_path)

        self._wcs = WCS(header=header)
        self._config_obs_time = datetime.datetime.fromisoformat(header["DATE-OBS"])
        self._observer = Observer(
            latitude=header["LATITUDE"] * u.deg,
            longitude=header["LONGITUD"] * u.deg,
            elevation=header["HEIGHT"] * u.m,
        )

        self._ha_conv = HourAngleConverter(self._observer)

    def pix_to_altaz(self, x: npt.NDArray[np.float64] | float, y: npt.NDArray[np.float64] | float) -> \
            tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]] | tuple[float, float]:

        coord = self._wcs.pixel_to_world(x, y)
        ha = self._ha_conv(Angle(coord.ra.deg, unit="deg"), self._config_obs_time)

        coord = SkyCoord(ra=ha * u.rad, dec=coord.dec, location=self._observer.location, obstime=self._config_obs_time)
        coord = coord.transform_to("altaz")
        return coord.alt.rad, coord.az.rad

    def altaz_to_pix(self, alt: npt.NDArray[np.float64] | float, az: npt.NDArray[np.float64] | float) -> \
                tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]] | tuple[float, float]:

        coord = SkyCoord(alt=alt * u.rad, az=az * u.rad, frame="altaz",
                         location=self._observer.location, obstime=self._config_obs_time)
        coord = coord.transform_to(frame="icrs")
        ha = self._ha_conv(Angle(coord.ra.deg, unit="deg"), self._config_obs_time)

        coord = SkyCoord(ra=ha * u.rad, dec=coord.dec, location=self._observer.location, obstime=self._config_obs_time)

        pixel = self._wcs.world_to_pixel(coord)
        return pixel[0], pixel[1]
