import asyncio
import concurrent.futures
import datetime
import logging
from pathlib import Path
from typing import Any

from pyobs.events import Event, NewImageEvent
from pyobs.modules import Module
from pyobs.object import get_object
from pyobs.utils.enums import ModuleState

from pyobs_cloudcover.camera.profile import CameraProfile, Frame
from pyobs_cloudcover.camera.reader import RawImage, from_fits_hdu, read_image
from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.config import MeasurementLogConfig, PipelinesConfig, ServerConfig
from pyobs_cloudcover.ingest.watcher import DirectoryWatcher
from pyobs_cloudcover.measurement_log.measurment_logger_factory import MeasurementLoggerFactory
from pyobs_cloudcover.pipeline.intervall import Interval
from pyobs_cloudcover.pipeline.pipeline_controller import PipelineController
from pyobs_cloudcover.pipeline.schedule import AnalysisSchedule
from pyobs_cloudcover.status import ModuleStatus
from pyobs_cloudcover.web_api.coverage_query_executor import CoverageQueryExecutor
from pyobs_cloudcover.web_api.server import Server
from pyobs_cloudcover.world_model import WorldModel

log = logging.getLogger(__name__)


class Application(Module):
    """Estimates cloud cover from all-sky images.

    Images come from a directory the capture software writes into (``watch``) and/or as ``NewImageEvent``
    from a pyobs camera module (``image_sender``). ``camera`` describes the camera (see ``CameraConfig``).
    """

    def __init__(
        self,
        server: dict[str, Any],
        pipelines: dict[str, dict[str, Any]],
        measurement_log: dict[str, Any] | None = None,
        camera: dict[str, Any] | None = None,
        watch: dict[str, Any] | None = None,
        image_sender: str | None = None,
        error_after_failures: int = 3,
        stale_after: float | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """
        Args:
            error_after_failures: Set the module state to ERROR after this many frames in a row failed.
            stale_after: Set the module state to ERROR if no new image arrived for this many seconds. Off if not
                set, since some setups stop the camera during the day.
        """

        super().__init__(*args, **kwargs)

        if watch is None and image_sender is None:
            raise ValueError("Configure an image source: 'watch' (a directory) and/or 'image_sender' (a camera).")
        if error_after_failures < 1:
            raise ValueError("error_after_failures must be at least 1.")
        if stale_after is not None and stale_after <= 0:
            raise ValueError("stale_after must be positive.")
        self._error_after_failures = error_after_failures
        self._stale_after = stale_after
        self._health_error = ""
        self._image_sender = image_sender
        self._camera = CameraProfile(camera)

        self._server = Server(
            query_executor=CoverageQueryExecutor(self.observer), **ServerConfig.model_validate(server).model_dump()
        )

        measurement_logger_factory = MeasurementLoggerFactory(self.observer)
        log_config = MeasurementLogConfig.model_validate(measurement_log or {}).model_dump()
        self._measurement_log = measurement_logger_factory(log_config)

        pipeline_config = PipelinesConfig.model_validate(pipelines)
        self._pipeline_controller = PipelineController.from_config(pipeline_config, self.observer, self._camera)
        intervals = {
            name: Interval(**cfg.alt_interval.model_dump())
            for name, cfg in (("day", pipeline_config.day), ("night", pipeline_config.night))
            if cfg is not None
        }
        self._server.set_schedule(AnalysisSchedule(intervals))

        # the pipelines keep state between frames, so they run one at a time, off the event loop
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="cloudcover")
        self._latest: tuple[str, bool] | None = None
        self._new_image = asyncio.Event()

        self._status = ModuleStatus()
        self._server.set_status_provider(self._status.to_dict)
        if self._camera.config.world_model:
            # for the north-up image (/sky.png); the night pipeline's per-frame alignment isn't applied there
            self._server.set_world_model(get_object(self._camera.config.world_model, WorldModel))

        self._watcher = DirectoryWatcher(watch, self._submit_file) if watch is not None else None
        if self._watcher is not None:
            self.add_background_task(self._watcher.run)
        self.add_background_task(self._process_images)
        self.add_background_task(self._measurement_log.run)
        self.add_background_task(self._watch_health)

    async def open(self) -> None:
        await super().open()
        await self._server.start()

        if self._image_sender is not None:
            await self.comm.register_event(NewImageEvent, self.process_new_image)

    async def close(self) -> None:
        await self._server.stop()
        await super().close()
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def process_new_image(self, event: Event, sender: str) -> bool:
        if not isinstance(event, NewImageEvent):
            return False

        if sender != self._image_sender:
            return False

        self.submit_image(event.filename)
        return True

    def _submit_file(self, path: str) -> None:
        self.submit_image(path, local=True)

    def submit_image(self, filename: str, local: bool = False) -> None:
        """Queue an image (a pyobs VFS path, or a local file if ``local``) for analysis. Only the newest image is
        kept: if analysis falls behind, older images that haven't been started yet are skipped."""
        self._status.received += 1
        self._status.last_received_at = datetime.datetime.now(datetime.UTC)
        if self._latest is not None:
            log.info("Skipping %s, a newer image arrived before it was analysed.", self._latest[0])
            self._status.skipped += 1
            self._finished(*self._latest)
        self._latest = (filename, local)
        self._new_image.set()

    def _finished(self, filename: str, local: bool) -> None:
        if local and self._watcher is not None:
            self._watcher.done(filename)

    async def _process_images(self) -> None:
        while True:
            await self._new_image.wait()
            self._new_image.clear()
            latest, self._latest = self._latest, None
            if latest is not None:
                try:
                    await self.analyse(*latest)
                finally:
                    self._finished(*latest)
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

    async def _load(self, filename: str, local: bool) -> RawImage:
        if local:
            return await asyncio.to_thread(read_image, filename)
        image = await self.vfs.read_image(filename)
        raw = from_fits_hdu(image.data, image.header)
        raw.path = filename
        return raw

    async def analyse(self, filename: str, local: bool = False) -> bool:
        """Analyse one image; errors are logged, never raised."""
        try:
            log.info("Analysing %s.", filename)
            raw = await self._load(filename, local)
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
        self._server.set_frame(frame)
        if result is None:
            reason = getattr(self._pipeline_controller, "last_reason", "") or "no result"
            log.info("No result for %s: %s.", filename, reason)
            self._status.without_result += 1
            self._status.last_reason = reason
            return False

        measurement, fields = result
        self._server.set_measurement(measurement)
        self._measurement_log.submit(fields, measurement.obs_time)
        self._status.analysed += 1
        self._status.last_obs_time = measurement.obs_time
        self._status.last_result_at = datetime.datetime.now(datetime.UTC)
        self._status.last_pipeline = measurement.pipeline
        self._status.last_reason = ""
        log.info("Finished %s.", filename)
        return True

    def prepare(self, raw: RawImage) -> Frame:
        return self._camera.prepare(raw)

    def _run_pipeline(
        self, raw: RawImage
    ) -> tuple[Frame, tuple[CloudCoverageInfo, dict[str, dict[str, float | None]]] | None]:
        frame = self.prepare(raw)
        measurement = self._pipeline_controller(frame)
        if measurement is None:
            return frame, None
        return frame, (measurement, self._measurement_log.evaluate(measurement))
