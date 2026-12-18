import asyncio
import concurrent.futures
import datetime
import logging
from pathlib import Path
from typing import Any, Literal

from astropy.io import fits
from pyobs.events import Event, NewBitmapEvent, NewImageEvent
from pyobs.interfaces import CloudCoverState, ICloudCover
from pyobs.modules import Module
from pyobs.utils.enums import ModuleState
from pyobs.utils.exceptions import InvalidArgumentError
from pyobs.utils.publisher import Publisher

from pyobs_cloudcover.camera.profile import CameraProfile, Frame
from pyobs_cloudcover.camera.reader import RawImage, decode_image, from_fits_hdu
from pyobs_cloudcover.cloud_cover import build_state, fraction, state_fields
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.config import PipelinesConfig
from pyobs_cloudcover.overlay import OverlayConfig, build_product
from pyobs_cloudcover.pipeline.pipeline_controller import PipelineController
from pyobs_cloudcover.status import ModuleStatus

log = logging.getLogger(__name__)

ImageKind = Literal["fits", "bitmap"]


class Application(Module, ICloudCover):  # type: ignore[misc]  # Module itself mixes IModule and IConfig capabilities
    """Estimates cloud cover from all-sky images.

    Images come from a pyobs camera module (``image_sender``), e.g. an ``ImageWatcherCamera`` watching the
    directory the capture software writes into: FITS files as ``NewImageEvent``, JPEG/PNG/TIFF as
    ``NewBitmapEvent``. A bitmap event's ``obs_time`` takes precedence over ``camera.timestamp`` (its ``offset``
    still applies). ``camera`` describes the camera (see ``CameraConfig``).
    """

    def __init__(
        self,
        pipelines: dict[str, dict[str, Any]],
        publisher: Publisher | dict[str, Any] | None = None,
        camera: dict[str, Any] | None = None,
        image_sender: str = "",
        error_after_failures: int = 3,
        stale_after: float | None = None,
        zenith_radius: float = 20.0,
        min_coverage: float = 0.5,
        overlay: dict[str, Any] | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """
        Args:
            image_sender: Name of the module whose ``NewImageEvent`` and ``NewBitmapEvent`` are analysed.
            error_after_failures: Set the module state to ERROR after this many frames in a row failed.
            stale_after: Set the module state to ERROR if no new image arrived for this many seconds. Off if not
                set, since some setups stop the camera during the day. Also the age after which ``get_cloud_cover``
                returns None.
            zenith_radius: Radius in degrees around the zenith for the ``zenith`` field of the state.
            min_coverage: Share of the positions in an area that must have a value for ``get_cloud_cover`` (and the
                state) to return a cloud fraction, otherwise None.
            publisher: Publisher for the numbers of each result (``total``, ``zenith``, ``sky_brightness``,
                ``extinction``, ``limiting_magnitude``), with the image time as ``time``. Wrap an unreliable one,
                like ``InfluxPublisher``, in a ``BufferedPublisher``. Off if not set.
            overlay: Write an overlay product (the frame with the cloud maps in its pixels, see ``OverlayConfig``)
                per result and announce it with a ``NewImageEvent``. Off if not set.
        """

        if "watch" in kwargs:
            raise ValueError(
                "'watch' was removed: run an ImageWatcherCamera on the directory and set 'image_sender' to it "
                "(see examples/*.camera.yaml)."
            )
        if "measurement_log" in kwargs:
            raise ValueError(
                "'measurement_log' was removed: use 'publisher', e.g. a pyobs.utils.publisher.BufferedPublisher around "
                "a pyobs.utils.publisher.InfluxPublisher (see example.yaml)."
            )
        super().__init__(*args, **kwargs)

        if not image_sender:
            raise ValueError("Configure an image source: 'image_sender' (a camera module, e.g. ImageWatcherCamera).")
        if error_after_failures < 1:
            raise ValueError("error_after_failures must be at least 1.")
        if stale_after is not None and stale_after <= 0:
            raise ValueError("stale_after must be positive.")
        if not 0.0 < zenith_radius <= 90.0:
            raise ValueError("zenith_radius must be in (0, 90].")
        if not 0.0 <= min_coverage <= 1.0:
            raise ValueError("min_coverage must be in [0, 1].")
        self._zenith_radius = zenith_radius
        self._min_coverage = min_coverage
        self._error_after_failures = error_after_failures
        self._stale_after = stale_after
        self._health_error = ""
        self._image_sender = image_sender
        self._camera = CameraProfile(camera)
        self._overlay = OverlayConfig.model_validate(overlay) if overlay is not None else None

        self._measurement: CloudCoverageInfo | None = None

        # e.g. a BufferedPublisher around an InfluxPublisher; opened and closed with the module
        self._publisher: Publisher | None = None
        if publisher is not None:
            self._publisher = self.add_child_object(publisher, Publisher)  # type: ignore[type-abstract]

        pipeline_config = PipelinesConfig.model_validate(pipelines)
        self._pipeline_controller = PipelineController.from_config(pipeline_config, self.observer, self._camera)
        # the pipelines keep state between frames, so they run one at a time, off the event loop
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="cloudcover")
        # newest image not analysed yet: filename, kind, observation time from the event
        self._latest: tuple[str, ImageKind, datetime.datetime | None] | None = None
        self._new_image = asyncio.Event()

        self._status = ModuleStatus()

        self.add_background_task(self._process_images)
        self.add_background_task(self._watch_health)

    async def open(self) -> None:
        await super().open()
        # Module.startup() complains about a stateful interface without published state
        await self.comm.set_state(ICloudCover, CloudCoverState())

        await self.comm.register_event(NewImageEvent, self.process_new_image)
        await self.comm.register_event(NewBitmapEvent, self.process_new_image)

    async def close(self) -> None:
        await super().close()
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def get_cloud_cover(self, alt: float, az: float, radius: float = 0.0, **kwargs: Any) -> float | None:
        info = self._measurement
        if info is not None and self._stale_after is not None:
            if (datetime.datetime.now(datetime.UTC) - info.obs_time).total_seconds() > self._stale_after:
                info = None
        if info is None:
            # still check the arguments, so a bad call fails the same way before the first result
            if not -90.0 <= alt <= 90.0 or radius < 0.0:
                raise InvalidArgumentError("alt must be in [-90, 90] and radius must not be negative.")
            return None
        return fraction(info.cloud_cover_query, alt, az, radius, self._min_coverage)

    async def _publish_state(self, state: CloudCoverState) -> None:
        try:
            await self.comm.set_state(ICloudCover, state)
        except Exception:
            log.exception("Publishing the cloud cover state failed.")

    async def _publish(self, state: CloudCoverState, obs_time: datetime.datetime) -> None:
        if self._publisher is None:
            return
        try:
            await self._publisher(time=obs_time, **state_fields(state))
        except Exception:
            log.exception("Publishing the measurement failed.")

    async def process_new_image(self, event: Event, sender: str) -> bool:
        if sender != self._image_sender:
            return False

        if isinstance(event, NewImageEvent):
            self.submit_image(event.filename)
        elif isinstance(event, NewBitmapEvent):
            obs_time = event.obs_time
            self.submit_image(
                event.filename, "bitmap", obs_time.to_datetime(timezone=datetime.UTC) if obs_time else None
            )
        else:
            return False
        return True

    def submit_image(
        self, filename: str, kind: ImageKind = "fits", obs_time: datetime.datetime | None = None
    ) -> None:
        """Queue an image (a pyobs VFS path) for analysis. Only the newest image is kept: if analysis falls
        behind, older images that haven't been started yet are skipped.

        Args:
            filename: VFS path of the image.
            kind: "fits" (read with ``vfs.read_image``) or "bitmap" (JPEG/PNG/TIFF, decoded here).
            obs_time: Observation time (aware), if the sender knows it. Overrides ``camera.timestamp``.
        """
        self._status.received += 1
        self._status.last_received_at = datetime.datetime.now(datetime.UTC)
        if self._latest is not None:
            log.info("Skipping %s, a newer image arrived before it was analysed.", self._latest[0])
            self._status.skipped += 1
        self._latest = (filename, kind, obs_time)
        self._new_image.set()

    async def _process_images(self) -> None:
        while True:
            await self._new_image.wait()
            self._new_image.clear()
            latest, self._latest = self._latest, None
            if latest is not None:
                await self.analyse(*latest)
                await self._update_state()

    async def _watch_health(self) -> None:
        # analysis updates the state itself; this catches images that stop arriving
        while True:
            await asyncio.sleep(10)
            await self._update_state()

    async def _update_state(self) -> None:
        """Switch between READY and ERROR depending on the status. Leaves other states (closed, starting, local)
        alone. A manual reset_error() goes back to READY; the next check sets ERROR again if the cause is still
        there."""
        error = "; ".join(self._status.health_errors(self._error_after_failures, self._stale_after))
        state = await self.get_state()
        if error:
            if state == ModuleState.READY or (state == ModuleState.ERROR and error != self._health_error):
                log.error("Module unhealthy: %s", error)
                await self.set_state(ModuleState.ERROR, error)
        elif self._health_error and state == ModuleState.ERROR:
            log.info("Module healthy again.")
            await self.set_state(ModuleState.READY, "")
        self._health_error = error

    async def _load(
        self, filename: str, kind: ImageKind = "fits", obs_time: datetime.datetime | None = None
    ) -> RawImage:
        if kind == "bitmap":
            async with self.vfs.open_file(filename, "rb") as f:
                data = await f.read()
            if isinstance(data, str):
                raise ValueError(f"{filename} was read as text, not bytes.")
            raw = await asyncio.to_thread(decode_image, data, filename)
        else:
            image = await self.vfs.read_image(filename)
            raw = from_fits_hdu(image.data, image.header)
            raw.path = filename
        raw.obs_time = obs_time
        return raw

    async def analyse(
        self, filename: str, kind: ImageKind = "fits", obs_time: datetime.datetime | None = None
    ) -> bool:
        """Analyse one image; errors are logged, never raised. See :meth:`submit_image` for the arguments."""
        try:
            log.info("Analysing %s.", filename)
            raw = await self._load(filename, kind, obs_time)
            loop = asyncio.get_running_loop()
            frame, result = await loop.run_in_executor(self._executor, self._run_pipeline, raw)
        except Exception as e:
            log.exception("Analysing %s failed.", filename)
            self._status.failed += 1
            self._status.consecutive_failures += 1
            self._status.last_error = f"{Path(filename).name}: {type(e).__name__}: {e}"
            self._status.last_error_at = datetime.datetime.now(datetime.UTC)
            return False

        self._status.consecutive_failures = 0
        self._status.last_file = filename
        if result is None:
            reason = getattr(self._pipeline_controller, "last_reason", "") or "no result"
            log.debug("No result for %s: %s.", filename, reason)
            self._status.without_result += 1
            self._status.last_reason = reason
            return False

        measurement, state, product = result
        self._measurement = measurement
        await self._publish(state, measurement.obs_time)
        await self._publish_state(state)
        if product is not None:
            await self._write_product(product, measurement.obs_time)
        self._status.analysed += 1
        self._status.last_obs_time = measurement.obs_time
        self._status.last_result_at = datetime.datetime.now(datetime.UTC)
        self._status.last_pipeline = measurement.pipeline
        self._status.last_reason = ""
        log.info("Finished %s.", filename)
        return True

    async def _write_product(self, product: fits.HDUList, obs_time: datetime.datetime) -> None:
        """Write the overlay product and announce it; errors are logged, the result counts anyway."""
        if self._overlay is None:
            return
        filename = obs_time.astimezone(datetime.UTC).strftime(self._overlay.filename)
        try:
            await self.vfs.write_fits(filename, product, overwrite=True)
            await self.comm.send_event(NewImageEvent(filename))
        except Exception:
            log.exception("Writing the overlay product %s failed.", filename)

    def _build_product(self, frame: Frame, measurement: CloudCoverageInfo) -> fits.HDUList | None:
        if self._overlay is None:
            return None
        try:
            return build_product(frame, measurement, self._overlay.binning)
        except Exception:
            log.exception("Building the overlay product failed.")
            return None

    def prepare(self, raw: RawImage) -> Frame:
        return self._camera.prepare(raw)

    def _run_pipeline(
        self, raw: RawImage
    ) -> tuple[Frame, tuple[CloudCoverageInfo, CloudCoverState, fits.HDUList | None] | None]:
        frame = self.prepare(raw)
        measurement = self._pipeline_controller(frame)
        if measurement is None:
            return frame, None
        state = build_state(measurement, self._zenith_radius, self._min_coverage)
        # here, not later: the night pipeline's world model changes with the next frame
        return frame, (measurement, state, self._build_product(frame, measurement))
