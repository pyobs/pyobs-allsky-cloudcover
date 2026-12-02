import asyncio
import datetime
import io
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from astropy.io import fits
from PIL import Image as PILImage
from pyobs.events import NewBitmapEvent, NewImageEvent
from pyobs.images import Image
from pyobs.utils.exceptions import InvalidArgumentError
from pyobs.utils.publisher import Publisher
from pyobs.utils.time import Time

from pyobs_cloudcover.application import Application
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.sky_query import SkyGrid, SkyPixelQuery
from tests.memory_publisher import FailingPublisher, MemoryPublisher

LOCATION = {"longitude": 20.81, "latitude": -32.38, "elevation": 1760.0}


def make_app(publisher: Publisher | None = None) -> Application:
    return Application(
        image_sender="camera",
        publisher=publisher or MemoryPublisher(),
        pipelines={},
        location=LOCATION,
    )


class SlowPipeline:
    """Stands in for the pipeline controller: takes a while, returns a fully cloudy sky."""

    def __init__(self, seconds: float = 0.3, fail: bool = False) -> None:
        self.seconds = seconds
        self.fail = fail
        self.calls: list[datetime.datetime] = []

    def __call__(self, frame: Any) -> CloudCoverageInfo:
        obs_time = frame.obs_time
        time.sleep(self.seconds)
        if self.fail:
            raise RuntimeError("pipeline exploded")
        self.calls.append(obs_time)
        return CloudCoverageInfo(SkyPixelQuery(SkyGrid([np.pi / 3], [0.0]), [1.0]), None, obs_time)


def fake_image(minute: int) -> Image:
    header = fits.Header({"DATE-OBS": f"2026-03-20T22:{minute:02d}:00"})
    return Image(data=np.zeros((4, 4), dtype=np.uint16), header=header)


@pytest.mark.asyncio
async def test_pipeline_runs_off_the_event_loop() -> None:
    app = make_app()
    app._pipeline_controller = SlowPipeline(0.3)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(0))

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    assert await app.analyse("image.fits")
    task.cancel()
    # a blocking pipeline would have frozen the ticker for 0.3 s
    assert ticks > 10


@pytest.mark.asyncio
async def test_errors_are_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    app = make_app()
    app._pipeline_controller = SlowPipeline(0.0, fail=True)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(0))
    assert await app.analyse("image.fits") is False
    assert "pipeline exploded" in caplog.text

    app._vfs.read_image = AsyncMock(side_effect=FileNotFoundError("gone"))
    assert await app.analyse("missing.fits") is False


@pytest.mark.asyncio
async def test_only_the_newest_image_is_processed_when_behind() -> None:
    app = make_app()
    pipeline = SlowPipeline(0.2)
    app._pipeline_controller = pipeline  # type: ignore[assignment]
    images = {f"{m}.fits": fake_image(m) for m in range(4)}
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(side_effect=lambda name: images[name])

    worker = asyncio.create_task(app._process_images())
    app.submit_image("0.fits")
    await asyncio.sleep(0.05)  # 0 is being analysed now
    for name in ("1.fits", "2.fits", "3.fits"):
        app.submit_image(name)
    await asyncio.sleep(0.6)
    worker.cancel()

    assert [t.minute for t in pipeline.calls] == [0, 3]


@pytest.mark.asyncio
async def test_results_go_to_api_and_publisher() -> None:
    app = make_app()
    app._pipeline_controller = SlowPipeline(0.0)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(5))
    assert await app.analyse("image.fits")

    publisher = app._publisher
    assert isinstance(publisher, MemoryPublisher)
    obs_time, fields = publisher.points[0]
    assert obs_time == datetime.datetime(2026, 3, 20, 22, 5, tzinfo=datetime.UTC)
    assert fields == {
        "total": 1.0,
        "zenith": None,
        "sky_brightness": None,
        "extinction": None,
        "limiting_magnitude": None,
    }
    assert app._measurement is not None and app._measurement.obs_time == obs_time


@pytest.mark.asyncio
async def test_consecutive_failures_set_error_and_recover() -> None:
    from pyobs.utils.enums import ModuleState

    app = make_app()
    await app.set_state(ModuleState.READY)
    pipeline = SlowPipeline(0.0, fail=True)
    app._pipeline_controller = pipeline  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(0))

    for _ in range(2):
        await app.analyse("image.fits")
        await app._update_state()
    assert await app.get_state() == ModuleState.READY

    await app.analyse("image.fits")
    await app._update_state()
    assert await app.get_state() == ModuleState.ERROR
    assert "3 consecutive frames failed" in await app.get_error_string()
    assert "pipeline exploded" in await app.get_error_string()

    # a manual reset doesn't hide a cause that's still there
    await app.reset_error()
    await app._update_state()
    assert await app.get_state() == ModuleState.ERROR

    pipeline.fail = False
    assert await app.analyse("image.fits")
    await app._update_state()
    assert await app.get_state() == ModuleState.READY
    assert await app.get_error_string() == ""


@pytest.mark.asyncio
async def test_no_result_is_not_an_error() -> None:
    from pyobs.utils.enums import ModuleState

    app = make_app()
    await app.set_state(ModuleState.READY)
    app._pipeline_controller = lambda frame: None  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(0))
    for _ in range(5):
        assert await app.analyse("image.fits") is False
        await app._update_state()
    assert await app.get_state() == ModuleState.READY


@pytest.mark.asyncio
async def test_other_states_are_left_alone() -> None:
    from pyobs.utils.enums import ModuleState

    app = make_app()
    app._status.consecutive_failures = 10
    await app.set_state(ModuleState.LOCAL)
    await app._update_state()
    assert await app.get_state() == ModuleState.LOCAL


def test_stale_images() -> None:
    from pyobs_cloudcover.status import ModuleStatus

    t0 = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    status = ModuleStatus(started=t0)
    later = t0 + datetime.timedelta(seconds=601)
    assert status.health_errors(3, None, later) == []
    assert status.health_errors(3, 600, later) == ["No new image for more than 600 s"]
    status.last_received_at = t0 + datetime.timedelta(seconds=300)
    assert status.health_errors(3, 600, later) == []


def test_invalid_health_options() -> None:
    with pytest.raises(ValueError):
        Application(image_sender="camera", pipelines={}, error_after_failures=0)
    with pytest.raises(ValueError):
        Application(image_sender="camera", pipelines={}, stale_after=0)


@pytest.mark.asyncio
async def test_open_publishes_placeholder_state() -> None:
    from pyobs.interfaces import CloudCoverState, ICloudCover

    app = make_app()
    app.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    await app.open()
    interface, state = app.comm.set_state.call_args.args
    assert interface is ICloudCover
    assert isinstance(state, CloudCoverState)
    assert state.total is None and state.zenith is None
    await app.close()


@pytest.mark.asyncio
async def test_result_publishes_state_and_answers_queries() -> None:
    from pyobs.interfaces import CloudCoverState, ICloudCover

    app = make_app()
    app.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    app._pipeline_controller = SlowPipeline(0.0)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(5))

    # nothing yet: None, but bad arguments still raise
    assert await app.get_cloud_cover(60, 0, 5) is None
    with pytest.raises(InvalidArgumentError):
        await app.get_cloud_cover(100, 0)

    assert await app.analyse("image.fits")

    app.comm.set_state.assert_called_once()
    interface, state = app.comm.set_state.call_args.args
    assert interface is ICloudCover
    assert isinstance(state, CloudCoverState)
    assert state.total == 1.0
    assert state.zenith is None  # no position within the zenith radius
    assert await app.get_cloud_cover(60, 0, 5) == 1.0
    assert await app.get_cloud_cover(60, 0) == 1.0
    assert await app.get_cloud_cover(10, 90, 3) is None  # nothing there


@pytest.mark.asyncio
async def test_old_result_gives_none() -> None:
    app = make_app()
    app._stale_after = 60.0
    app.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    app._pipeline_controller = SlowPipeline(0.0)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(5))  # taken in March 2026
    assert await app.analyse("image.fits")
    assert await app.get_cloud_cover(60, 0, 5) is None


@pytest.mark.asyncio
async def test_publishing_failure_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    app = make_app()
    app.comm.set_state = AsyncMock(side_effect=RuntimeError("no comm"))  # type: ignore[method-assign]
    app._pipeline_controller = SlowPipeline(0.0)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(5))
    assert await app.analyse("image.fits")
    assert "Publishing the cloud cover state failed" in caplog.text


@pytest.mark.parametrize(
    "kwargs", [{"zenith_radius": 0.0}, {"zenith_radius": 91.0}, {"min_coverage": -0.1}, {"min_coverage": 1.1}]
)
def test_invalid_state_config(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        Application(
            image_sender="camera",
            pipelines={},
            location=LOCATION,
            **kwargs,
        )


# ── NewBitmapEvent ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_bitmap_event_is_queued_with_obs_time() -> None:
    app = make_app()
    event = NewBitmapEvent("/cache/frame.jpg", obs_time=Time("2026-03-20T22:00:00", scale="utc"))

    assert await app.process_new_image(event, "camera")
    assert app._latest == ("/cache/frame.jpg", "bitmap", datetime.datetime(2026, 3, 20, 22, tzinfo=datetime.UTC))
    assert app._latest[2] is not None and app._latest[2].tzinfo is not None

    assert await app.process_new_image(NewBitmapEvent("/cache/next.jpg"), "camera")
    assert app._latest == ("/cache/next.jpg", "bitmap", None)
    assert app._status.skipped == 1


@pytest.mark.asyncio
async def test_bitmap_and_image_events_from_other_modules_are_ignored() -> None:
    app = make_app()
    assert not await app.process_new_image(NewBitmapEvent("/cache/frame.jpg"), "other")
    assert not await app.process_new_image(NewImageEvent("/cache/frame.fits"), "other")
    assert app._latest is None and app._status.received == 0


@pytest.mark.asyncio
async def test_load_bitmap_decodes_bytes_and_sets_obs_time() -> None:
    data = (np.arange(16 * 16).reshape(16, 16) % 256).astype(np.uint8)
    buf = io.BytesIO()
    PILImage.fromarray(data).save(buf, format="PNG")
    fd = MagicMock(read=AsyncMock(return_value=buf.getvalue()))
    ctx = MagicMock(__aenter__=AsyncMock(return_value=fd), __aexit__=AsyncMock(return_value=False))

    app = make_app()
    app._vfs = MagicMock()
    app._vfs.open_file = MagicMock(return_value=ctx)
    app._vfs.read_image = AsyncMock()
    obs_time = datetime.datetime(2026, 3, 20, 22, tzinfo=datetime.UTC)

    raw = await app._load("/cache/frame.png", "bitmap", obs_time)

    app._vfs.open_file.assert_called_once_with("/cache/frame.png", "rb")
    app._vfs.read_image.assert_not_called()
    np.testing.assert_array_equal(raw.data, data)
    assert raw.path == "/cache/frame.png"
    assert raw.obs_time == obs_time


@pytest.mark.asyncio
async def test_load_fits_has_no_obs_time_from_event() -> None:
    app = make_app()
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(0))

    raw = await app._load("/cache/frame.fits")

    assert raw.obs_time is None
    assert raw.path == "/cache/frame.fits"


@pytest.mark.asyncio
async def test_failing_publisher_doesnt_fail_the_frame() -> None:
    publisher = FailingPublisher()
    app = make_app(publisher)
    app._pipeline_controller = SlowPipeline(0.0)  # type: ignore[assignment]
    app._vfs = AsyncMock()
    app._vfs.read_image = AsyncMock(return_value=fake_image(5))
    assert await app.analyse("image.fits")
    assert publisher.calls == 1
    assert app._status.consecutive_failures == 0


def test_measurement_log_option_was_removed() -> None:
    with pytest.raises(ValueError, match="publisher"):
        Application(
            image_sender="camera", measurement_log={"logger": {"type": "none"}}, pipelines={}, location=LOCATION
        )
