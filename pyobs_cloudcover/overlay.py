"""Overlay product: the camera frame with the cloud maps in its pixels, one FITS file per result, for display (e.g.
pyobs-gui's QFitsWidget with image overlays).

The primary HDU is the frame in canonical orientation, binned and stretched for display (uint8, RGB as (3, H, W)).
Each map is an image extension with the same pixels: ``CLOUDS`` (1 cloudy, 0 clear, NaN unknown), and at night
``EXTINCTION`` and ``LIMMAG`` (mag). The maps are on the pipeline's sky grid; every product pixel gets the value of
the nearest grid position, through the world model the pipeline used for this frame.
"""

from __future__ import annotations

import datetime
from typing import Any

import cv2
import numpy as np
import numpy.typing as npt
from astropy.io import fits
from pydantic import BaseModel, ConfigDict, Field

from pyobs_cloudcover.camera.bayer import debayer
from pyobs_cloudcover.camera.profile import Frame
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.sky_query import SkyPixelQuery, altaz_to_xyz, angle_to_chord
from pyobs_cloudcover.world_model.world_model import WorldModel

FloatArray = npt.NDArray[np.float64]


class OverlayConfig(BaseModel):
    """Where and how the overlay product is written."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(
        description="VFS path, strftime format of the observation time (UTC), "
        "e.g. '/cache/cloudcover-%Y%m%d-%H%M%S.fits'"
    )
    binning: int = Field(default=4, ge=1, description="Binning of the product relative to the full-resolution frame")


def display_image(frame: Frame, binning: int) -> npt.NDArray[np.uint8]:
    """The frame binned by ``binning`` and stretched for display: (H, W, 3) for colour, (H, W) for mono.

    8-bit frames (JPEG/PNG from capture software) are already processed for display and stay as they are. Deeper,
    linear data are stretched per channel: black at the 1st percentile, white at the 99.5th, square root between.
    """
    data: npt.NDArray[Any] = np.asarray(frame.data)
    if frame.bayer is not None and data.ndim == 2:
        data = debayer(data, frame.bayer)
    h, w = data.shape[0] // binning, data.shape[1] // binning
    data = data[: h * binning, : w * binning].astype(np.float32)
    if binning > 1:
        data = cv2.resize(data, (w, h), interpolation=cv2.INTER_AREA)
    if frame.saturation <= 255:
        return np.clip(data, 0, 255).astype(np.uint8)
    axes = (0, 1)
    data = data - np.percentile(data, 1, axis=axes)
    white = float(np.percentile(data, 99.5))
    stretched = np.sqrt(np.clip(data / white, 0, 1)) if white > 0 else np.zeros_like(data)
    return (255 * stretched).astype(np.uint8)


def pixel_altaz(
    model: WorldModel, model_binning: int, shape: tuple[int, int], binning: int
) -> tuple[FloatArray, FloatArray]:
    """Altitude and azimuth (rad, NaN off the sky) of the pixel centres of a product binned by ``binning``, for a
    world model in pixels binned by ``model_binning`` (both relative to the full-resolution frame)."""
    y, x = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float64)

    # pixel i of a b-binned image is centred on full-resolution coordinate i * b + (b - 1) / 2
    def to_model(i: FloatArray) -> FloatArray:
        return (i * binning + (binning - 1) / 2 - (model_binning - 1) / 2) / model_binning

    with np.errstate(invalid="ignore"):
        alt, az = model.pix_to_altaz(to_model(x), to_model(y))
    return np.asarray(alt, dtype=np.float64), np.asarray(az, dtype=np.float64)


def rasterise(query: SkyPixelQuery, alt: FloatArray, az: FloatArray) -> npt.NDArray[np.float32]:
    """Values of ``query`` at the given positions: the nearest grid position's, NaN if none is within 1.5 grid
    spacings (or the position is off the sky)."""
    values = np.full(alt.shape, np.nan, dtype=np.float32)
    grid = query.grid
    on_sky = np.isfinite(alt) & np.isfinite(az)
    if len(grid) == 0 or not on_sky.any():
        return values
    max_distance = angle_to_chord(1.5 * grid.spacing) if grid.spacing > 0 else np.inf
    dist, idx = grid.tree.query(altaz_to_xyz(alt[on_sky], az[on_sky]), distance_upper_bound=max_distance)
    found = np.isfinite(dist)
    sampled = np.full(len(dist), np.nan, dtype=np.float32)
    sampled[found] = query.get_pixels()[idx[found]]
    values[on_sky] = sampled
    return values


def build_product(frame: Frame, info: CloudCoverageInfo, binning: int) -> fits.HDUList:
    """The overlay product for one result. Needs ``info.model``, the world model the pipeline used."""
    if info.model is None:
        raise ValueError("The result carries no world model.")

    image = display_image(frame, binning)
    primary = fits.PrimaryHDU(np.moveaxis(image, 2, 0) if image.ndim == 3 else image)
    header = primary.header
    header["DATE-OBS"] = info.obs_time.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]
    header["PIPELINE"] = (info.pipeline, "cloudcover pipeline of this result")
    header["BINNING"] = (binning, "binning relative to the camera frame")
    header["IMAGETYP"] = "cloudcover"

    alt, az = pixel_altaz(info.model, info.model_binning, image.shape[:2], binning)
    maps: list[tuple[str, SkyPixelQuery | None, str, str]] = [
        ("CLOUDS", info.cloud_cover_query, "", "1 cloudy, 0 clear, NaN unknown"),
        ("EXTINCTION", info.extinction_query, "mag", "cloud extinction"),
        ("LIMMAG", info.value_query if info.value_name == "limiting_magnitude" else None, "mag", "limiting magnitude"),
    ]
    hdus: list[Any] = [primary]
    for name, query, unit, comment in maps:
        if query is None:
            continue
        hdu = fits.CompImageHDU(rasterise(query, alt, az), name=name, compression_type="GZIP_2", quantize_level=0)
        hdu.header["BUNIT"] = unit
        hdu.header["COMMENT"] = comment
        hdus.append(hdu)
    return fits.HDUList(hdus)
