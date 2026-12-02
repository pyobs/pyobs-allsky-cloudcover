import asyncio
import datetime
import io
from typing import Any
from unittest.mock import AsyncMock

import numpy as np
import pytest
from astropy.io import fits
from pydantic import ValidationError
from pyobs.events import NewImageEvent
from pyobs.images import Image

from pyobs_cloudcover.application import Application
from pyobs_cloudcover.camera.profile import Frame
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.overlay import OverlayConfig, build_product, display_image, pixel_altaz, rasterise
from pyobs_cloudcover.sky_query import SkyGrid, SkyPixelQuery
from pyobs_cloudcover.world_model import FisheyeModel, ScaledModel
from tests.memory_publisher import MemoryPublisher

OBS_TIME = datetime.datetime(2026, 3, 20, 22, 5, tzinfo=datetime.UTC)
# 160x120 frame, fisheye centred, horizon at a radius of ~57 pixels
MODEL = FisheyeModel(c_x=79.5, c_y=59.5, f=36.0, projection="equidistant")


def _frame(data: np.ndarray, bayer: str | None = None, saturation: float = 4095.0) -> Frame:
    return Frame(data=data, obs_time=OBS_TIME, bayer=bayer, saturation=saturation)


def _sky_grid(step: float = 1.0) -> SkyGrid:
    alt, az = np.meshgrid(np.deg2rad(np.arange(0.0, 90.0, step)), np.deg2rad(np.arange(0.0, 360.0, step)))
    return SkyGrid(alt, az)


def _east_cloudy(grid: SkyGrid) -> SkyPixelQuery:
    """Cloudy in the east (az 0-180), clear in the west."""
    return SkyPixelQuery(grid, (grid.az < np.pi).astype(float))


def test_display_image_bins_and_stretches() -> None:
    rng = np.random.default_rng(1)
    mosaic = rng.integers(100, 4000, (120, 160)).astype(np.float64)
    image = display_image(_frame(mosaic, "RGGB"), 4)
    assert image.shape == (30, 40, 3)
    assert image.dtype == np.uint8
    assert image.min() == 0 and image.max() > 200

    # mono stays 2D; odd sizes drop the incomplete block
    assert display_image(_frame(mosaic[:119, :159]), 4).shape == (29, 39)

    # 8-bit frames are shown as they are
    rgb8 = np.full((120, 160, 3), 77.0)
    assert (display_image(_frame(rgb8, saturation=255), 2) == 77).all()


@pytest.mark.parametrize("binning, model_binning", [(1, 1), (4, 1), (4, 2), (2, 4)])
def test_pixel_altaz_matches_model(binning: int, model_binning: int) -> None:
    shape = (120 // binning, 160 // binning)
    alt, az = pixel_altaz(ScaledModel(MODEL, model_binning), model_binning, shape, binning)
    # a product pixel's centre, in full-resolution pixels
    iy, ix = 3 * shape[0] // 8, 5 * shape[1] // 8
    expected = MODEL.pix_to_altaz(ix * binning + (binning - 1) / 2, iy * binning + (binning - 1) / 2)
    assert alt[iy, ix] == pytest.approx(expected[0])
    assert az[iy, ix] == pytest.approx(expected[1])


def test_rasterise_nearest_and_unknown() -> None:
    # spacing 2 deg, so values reach 3 deg
    grid = SkyGrid(np.deg2rad([60.0, 62.0, 60.0, 62.0]), np.deg2rad([90.0, 90.0, 270.0, 270.0]))
    query = SkyPixelQuery(grid, [1.0, 1.0, 0.0, 0.0])
    alt = np.deg2rad(np.array([60.0, 60.0, 55.0, np.nan]))
    az = np.deg2rad(np.array([93.0, 267.0, 90.0, 0.0]))
    values = rasterise(query, alt, az)
    # far from every grid position (more than 1.5 spacings) and off the sky are unknown
    assert values[:2].tolist() == [1.0, 0.0]
    assert np.isnan(values[2:]).all()


def test_rasterise_empty_grid() -> None:
    query = SkyPixelQuery(SkyGrid([], []), [])
    assert np.isnan(rasterise(query, np.zeros(3), np.zeros(3))).all()


def _info(night: bool) -> CloudCoverageInfo:
    grid = _sky_grid()
    clouds = _east_cloudy(grid)
    info = CloudCoverageInfo(
        clouds,
        None,
        OBS_TIME,
        SkyPixelQuery(grid, np.full(len(grid), 5.5)) if night else SkyPixelQuery(grid, np.ones(len(grid))),
        "limiting_magnitude" if night else "color_ratio",
        "night" if night else "day",
        extinction_query=SkyPixelQuery(grid, np.full(len(grid), 0.3)) if night else None,
    )
    info.model, info.model_binning = ScaledModel(MODEL, 2), 2
    return info


def _write_read(hdus: fits.HDUList) -> fits.HDUList:
    out = io.BytesIO()
    hdus.writeto(out)
    out.seek(0)
    return fits.open(out)


def test_product_night() -> None:
    mosaic = np.random.default_rng(2).integers(100, 4000, (120, 160)).astype(np.float64)
    product = _write_read(build_product(_frame(mosaic, "RGGB"), _info(night=True), 4))

    assert [h.name for h in product] == ["PRIMARY", "CLOUDS", "EXTINCTION", "LIMMAG"]
    assert product[0].data.shape == (3, 30, 40)
    assert product[0].data.dtype == np.uint8
    assert product[0].header["DATE-OBS"] == "2026-03-20T22:05:00.000"
    assert product[0].header["PIPELINE"] == "night"
    assert product["EXTINCTION"].header["BUNIT"] == "mag"

    clouds = product["CLOUDS"].data
    assert clouds.shape == (30, 40)
    # lossless: only 0, 1 and NaN; corners are off the sky
    assert set(np.unique(clouds[np.isfinite(clouds)])) == {0.0, 1.0}
    assert np.isnan(clouds[0, 0])
    assert np.nanmax(product["LIMMAG"].data) == pytest.approx(5.5)

    # the cloudy half is where the model puts azimuths 0-180
    alt, az = pixel_altaz(MODEL, 1, (30, 40), 4)
    sky = np.isfinite(clouds)
    assert ((clouds[sky] == 1.0) == (az[sky] < np.pi)).mean() > 0.95


def test_product_day_has_no_night_maps() -> None:
    rgb = np.random.default_rng(3).integers(100, 4000, (120, 160, 3)).astype(np.float64)
    product = _write_read(build_product(_frame(rgb), _info(night=False), 4))
    assert [h.name for h in product] == ["PRIMARY", "CLOUDS"]
    assert product[0].header["PIPELINE"] == "day"


def test_product_needs_model() -> None:
    info = _info(night=False)
    info.model = None
    with pytest.raises(ValueError):
        build_product(_frame(np.zeros((120, 160))), info, 4)


def test_overlay_config() -> None:
    assert OverlayConfig(filename="/cache/x.fits").binning == 4
    with pytest.raises(ValidationError):
        OverlayConfig(filename="/cache/x.fits", binning=0)
    with pytest.raises(ValidationError):
        OverlayConfig(filename="/cache/x.fits", bin=2)  # type: ignore[call-arg]


class ModelPipeline:
    def __init__(self, fail_model: bool = False) -> None:
        self.fail_model = fail_model

    def __call__(self, frame: Any) -> CloudCoverageInfo:
        info = _info(night=True)
        info.obs_time = frame.obs_time
        if self.fail_model:
            info.model = None
        return info


def _app(**kwargs: Any) -> Application:
    app = Application(
        image_sender="camera",
        publisher=MemoryPublisher(),
        pipelines={},
        location={"longitude": 20.81, "latitude": -32.38, "elevation": 1760.0},
        **kwargs,
    )
    app._vfs = AsyncMock()
    header = fits.Header({"DATE-OBS": "2026-03-20T22:05:00", "BAYERPAT": "RGGB"})
    mosaic = np.random.default_rng(4).integers(100, 4000, (120, 160)).astype(np.uint16)
    app._vfs.read_image = AsyncMock(return_value=Image(data=mosaic, header=header))
    app._comm = AsyncMock()
    return app


@pytest.mark.asyncio
async def test_application_writes_and_announces_product() -> None:
    app = _app(overlay={"filename": "/cache/cloudcover-%Y%m%d-%H%M%S.fits", "binning": 4})
    app._pipeline_controller = ModelPipeline()  # type: ignore[assignment]
    assert await app.analyse("image.fits")

    filename, product = app._vfs.write_fits.call_args.args
    assert filename == "/cache/cloudcover-20260320-220500.fits"
    assert [h.name for h in product] == ["PRIMARY", "CLOUDS", "EXTINCTION", "LIMMAG"]
    event = app._comm.send_event.call_args.args[0]
    assert isinstance(event, NewImageEvent) and event.filename == filename


@pytest.mark.asyncio
async def test_application_without_overlay_writes_nothing() -> None:
    app = _app()
    app._pipeline_controller = ModelPipeline()  # type: ignore[assignment]
    assert await app.analyse("image.fits")
    app._vfs.write_fits.assert_not_called()
    app._comm.send_event.assert_not_called()


@pytest.mark.asyncio
async def test_product_failures_dont_fail_the_result(caplog: pytest.LogCaptureFixture) -> None:
    # building fails
    app = _app(overlay={"filename": "/cache/c.fits"})
    app._pipeline_controller = ModelPipeline(fail_model=True)  # type: ignore[assignment]
    assert await app.analyse("image.fits")
    assert "Building the overlay product failed" in caplog.text
    app._vfs.write_fits.assert_not_called()

    # writing fails
    app = _app(overlay={"filename": "/cache/c.fits"})
    app._pipeline_controller = ModelPipeline()  # type: ignore[assignment]
    app._vfs.write_fits = AsyncMock(side_effect=OSError("disk full"))
    assert await app.analyse("image.fits")
    assert "Writing the overlay product /cache/c.fits failed" in caplog.text
    app._comm.send_event.assert_not_called()
    assert app._status.consecutive_failures == 0
    await asyncio.sleep(0)
