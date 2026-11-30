# Cloudcover vs. pyobs-core: what to reuse, what to move

Survey of `pyobs_cloudcover` (about 8k lines, state of `e087866`) against `pyobs-core` (`develop`, 2.32.0).
Not a plan, just the findings and a proposed order.

## Summary

The overlap is smaller than it looks. Most of cloudcover is all-sky specific (world models, star
matching, limiting magnitude, photometric calibration, rendering, simulator) and has no counterpart in core.
The real duplicates are infrastructure (1-7), plus one gap where core needs something new (8):

| # | Cloudcover | Core | Action |
|---|---|---|---|
| 1 | hand-written factories with hardcoded class names | `pyobs.object.get_object` | **Use core** (done for world models) |
| 2 | `ingest/watcher.py` (`DirectoryWatcher`) | `ImageWatcherCamera` | **Use core for FITS**, keep watcher for the rest (or extend core) |
| 3 | `measurement_log/` strategies + retry queue | `pyobs.utils.publisher.Publisher` | **Move into core** as an Influx publisher + buffered publisher |
| 4 | `camera/bayer.py` | nothing | **Move into core** as a `Debayer` processor + header helper |
| 5 | `obs_time.py` | nothing comparable | **Move into core** (`pyobs.utils.fits` or `pyobs.utils.time`) |
| 6 | `status.py`, HTTP `/status` only | `Module.set_state` / `set_error_string` | **Use core** in addition to `/status` (done) |
| 7 | pydantic validate, then `model_dump()` to dicts | `pyobs_model_validate`, `pydantic_to_schema` | **Use core**, pass models not dicts |
| 8 | results only over HTTP (`/query/*`, `/weather`) | interfaces + module state | **New interface in core** (`ICloudCover`), if anyone queries it |

Everything else should stay in cloudcover (see the last section for why).

## 1. Factories: use `get_object`

`WorldModelFactory`, `MeasurementLogFactory`, `FieldEvaluatorFactory`, `StarReverseMatcherFactory`,
`PipelineControllerFactory` etc. map config strings to classes by hand.

The worst case was `world_model/world_model_factory.py`: it already called `pyobs.object.get_object`, but only
after whitelisting four class strings. A user couldn't plug in their own `WorldModel` subclass, which is exactly
what `get_object` exists for. Only `WCSModel` needed special handling (it's built from a FITS file via
`WCSModelLoader`).

Done (world models):

- All call sites (`application.py`, `cli.py`, day and night `pipeline_factory.py`, tests) use
  `get_object(config, WorldModel)`. `world_model_factory.py` and `wcs_model_loader.py` are gone.
- `WCSModel(file_path)` reads the header itself. It still takes the observer from
  `LATITUDE/LONGITUD/HEIGHT` in the file, not from the module. Configs are unchanged.

Not `add_child_object`, and the world models don't become pyobs `Object`s:

- They're plain classes. `add_child_object` wants an `Object` with `open`/`close`, and `Module.get_object`
  passes `comm`/`vfs`/`timezone`/`observer` to every class it builds, so all models (including the
  `ScaledModel`/`AlignedModel` wrappers) would have to take them.
- The pipeline factories hold an `Observer`, not a `Module`, so the context injection wouldn't reach them anyway.
- Calibration builds a new `FisheyeModel`/`PointedModel` on every optimiser step; `Object.__init__` (VFS,
  DummyComm, timezone) would be pure overhead there.

Also done: deleted seven factories that only wrapped one constructor call (`XFactory(options)()`):
`CloudInfoCalculatorFactory`, `CloudMapGeneratorFactory`, `AltAzMapGeneratorFactory`,
`LimMagnitudeMapGeneratorFactory`, `PreprocessorFactory`, `CatalogConstructorFactory`, `ServerFactory`. The
constructors are called directly in `application.py` and the day/night `pipeline_factory.py`. No config change.

The remaining factories, and why they weren't removed in this pass (they go with 7, see there):

- `FieldEvaluatorFactory`: a real `type:` lookup (8 types, two need the observer). Could use `get_object`, but
  `class:` would break every `measurement_log` config for no current need. Stays.
- `MeasurementLogFactory` (`type: influx|memory|none`): goes away with the publishers (see 3).
- `StarReverseMatcherFactory`: picks one of two matchers and builds the detector for one of them. Internal
  choice, stays.
- `PipelineControllerFactory`, `DayPipelineFactory`, `NightPipelineFactory`, `MeasurementLoggerFactory`: real
  assembly of several parts, not lookups.

## 2. Image ingestion: `ImageWatcherCamera` instead of `DirectoryWatcher`

Core gained `ImageWatcherCamera` in 2.32.0 ("publish images from a camera pyobs doesn't control, e.g. an
allsky camera"). Cloudcover already consumes `NewImageEvent` via `image_sender`, so for FITS-writing cameras
the `watch:` section is redundant: run an `ImageWatcherCamera` and set `image_sender` to it.

It is not a drop-in replacement though. Gaps, in order of importance:

1. **Non-FITS files.** `ImageWatcherCamera` only announces FITS images. Cloudcover's reader handles
   PNG/TIFF/JPEG/DNG (`camera/reader.py`), and the analysis side reads them via `vfs.read_image`, which is FITS
   only. Cameras writing PNG/JPEG (common for cheap allsky setups) still need `watch:`.
2. **Files are always deleted.** `ImageWatcher` copies to `destinations` and then removes the source. Cloudcover
   defaults to `after: keep` (the capture software or another tool owns the files). Core has no keep mode.
3. **Backlog.** On start `ImageWatcher` queues and copies every existing file, each producing a
   `NewImageEvent`. Cloudcover only analyses the newest anyway (`submit_image` drops older ones), so the result
   is right, but on a directory with a night's worth of images that's a lot of pointless copying. Cloudcover's
   watcher has a state file and `process_existing` for this.
4. **Extra copy.** `ImageWatcherCamera` needs at least one destination, so every image is written twice.

Options:

- **A (recommended):** document `ImageWatcherCamera` + `image_sender` as the default for FITS cameras, keep
  `DirectoryWatcher` for non-FITS and keep-in-place setups. No core change. Cloudcover keeps ~220 lines it
  could otherwise drop.
- **B:** extend core `ImageWatcher` with a keep mode (`remove: false`) and optional "newest only" startup
  scan. Then cloudcover's watcher is only needed for non-FITS. Touches a module with three recent hardening
  rounds (`specs/design/2026-08-20-*`, `2026-09-02-*`, `2026-09-17-*`), so it needs its own design doc. Keep
  mode also conflicts with the current "a file that stays in watchpath is a stuck file" semantics.
- **C:** do nothing.

I'd do A now and B only if a second user needs keep mode.

## 3. Measurement log: move into core as publishers

Core already has the right abstraction: `pyobs.utils.publisher.Publisher` (`await publisher(**kwargs)`), with
`CsvPublisher`, `LogPublisher`, `MultiPublisher`, used by e.g. `modules/image/seeing.py`. Cloudcover's
`LoggerStrategy` is the same idea with a different signature, and its `MeasurementLogger` adds a non-blocking
queue with exponential backoff and drop-oldest, which core lacks.

Core's only Influx code is `pyobs.utils.influxdb.InfluxHandler`, a `logging.Handler` for log records. Not
reusable for measurements.

Proposal for core:

- `InfluxPublisher(url, org, bucket, token, measurement, timeout)`, writing `kwargs` as fields
  (`influxdb-client` is already in core's `full` extra).
- `BufferedPublisher(publisher, max_queue, retry_min, retry_max)`: wraps any publisher with cloudcover's
  queue/backoff logic, so a down InfluxDB never blocks or crashes a module. Useful for `Seeing` too.

Then cloudcover keeps only `Measurement`/field evaluators (cloud-specific) and calls the publisher once per
measurement name. Deletes `logger_strategies/` and most of `measurment_logger.py`. `MemoryLog`/`NullLog` become
test doubles or `MultiPublisher([])`.

Open question: core's `Publisher.__call__` has no explicit timestamp. Cloudcover needs `obs_time` (not "now").
Either pass it as a reserved `time=` kwarg that `InfluxPublisher` understands, or add an optional `time`
parameter to the base class. The second is cleaner but touches every publisher.

## 4. Bayer handling: move into core

Core has no Bayer support at all (`Image.is_color` only knows 3-plane cubes). Cloudcover's `camera/bayer.py`
is generic and well tested:

- `pattern_from_header`: `BAYERPAT`/`COLORTYP`, `XBAYROFF`/`YBAYROFF`, `ROWORDER = BOTTOM-UP`.
- `debayer` via OpenCV (already in core's `full` extra), with the OpenCV naming offset handled.
- `to_canonical`: pattern after flips/rotations.
- `guess_pattern`: pick the pattern that makes a daytime sky blue.

Proposal: `pyobs.images.processors.image.Debayer` producing a `(3, H, W)` `Image` (core's colour layout),
plus the header helper in `pyobs.utils`. Benefits the GUI, `Kiosk`/`to_jpeg` and anything showing colour
camera frames. Cloudcover would keep its `(H, W, 3)` internal layout and call the shared helper.

Related risk worth checking (inferred, not verified): `pyobs-asi` hardcodes `BAYERPAT = GBRG` in both
`asicamera.py` and `asivideo.py`, with no `ROWORDER`. Cloudcover's 1.x comment says the original camera's
header said `GBRG` without `ROWORDER` while `RGGB` at the array origin was right, which is what you'd see if the
pattern describes bottom-up rows. If that camera was an ASI, pyobs-asi writes a wrong (or at least
incomplete) header. `guess_pattern` on a few daytime frames would settle it.

## 5. Observation time parsing: move into core

`obs_time.parse_time` / `time_from_header` handle what third-party capture software writes: any number of
fractional digits (N.I.N.A. writes 7), space or `T`, missing seconds, `Z`/offsets, date-only `DATE-OBS` plus
`TIME-OBS`, and local-time timestamps with a configurable zone. Core parses `DATE-OBS` with
`astropy.time.Time` in about 18 files, which is fine for pyobs-written files and fragile for foreign ones.

Value is moderate: it matters mostly for `ImageWatcherCamera` users and anything ingesting foreign FITS.
Small, self-contained, tested. Candidate home: `pyobs.utils.fits`.

## 6. Module state

Cloudcover reports errors only via its own HTTP `/status`. It never calls `set_state`/`set_error_string`, so
pyobs-gui and pyobs-web-admin show it as healthy while every frame fails. Set an error string after N
consecutive failures and clear it on the next result. Small, cloudcover-only change.

Done: ERROR after `error_after_failures` (3) failed frames in a row, and, if `stale_after` is set, when no new
image arrived for that long. Back to READY on its own. Frames without result don't count. Other states (closed,
starting, local) are left alone.

## 7. Config validation

`application.py` validates with pydantic and immediately throws the model away:
`ServerConfig.model_validate(server).model_dump()`, then the factory reads the dict again. The pipeline options
use a second style (hand-written `from_dict` classes with `float()` coercion), and `AlignOptions` a third.

Core can validate pydantic models with object context (`pyobs_model_validate`) and turn them into GUI schemas
(`pydantic_to_schema`). Passing the models through instead of dicts, and moving the `*Options` classes to
pydantic, removes a layer of duplicated defaults. This is cloudcover-internal; nothing moves to core.

Done (pipelines): all `*Options` are pydantic models (`extra="forbid"`), the 1.x legacy detection is gone
(and with it `ImageMasker`, `Preprocessor` flip/mask, `DayPipeline.force_bayer`), `PipelinesConfig` in `config.py`
validates the `pipelines` section. `NightPipelineFactory`, `DayPipelineFactory`, `PipelineControllerFactory` and
`StarReverseMatcherFactory` are replaced by `NightPipeline.from_options`, `DayPipeline.from_options`,
`PipelineController.from_config` and `create_star_matcher`. Still open: server/measurement-log configs are still
dumped to dicts, and `FieldEvaluatorFactory`/`MeasurementLoggerFactory`/`MeasurementLogFactory` stay until 3
(the fixed field set decision goes with it).

### Remove the remaining factories along with it

Factory classes aren't the pyobs style. Core has exactly one (`EventFactory`, a static registry lookup that
could be a function). Everywhere else it uses `class:` in the config plus `get_object`/`add_child_object`, and
constructors that accept a config dict or a ready object (e.g. `Mastermind` building `TaskRunner` and the
archives). The object that needs a part builds it; there's no separate builder.

Most of cloudcover's remaining factories only exist to turn the hand-written `*Options.from_dict` classes into
objects. Once the options are pydantic models and get passed through, they can go:

| Factory | Replacement |
|---|---|
| `NightPipelineFactory`, `DayPipelineFactory` | pipeline `__init__` (or a `from_options` classmethod) takes its options model and builds its parts |
| `PipelineControllerFactory` | `PipelineController` takes the `pipelines` config itself |
| `StarReverseMatcherFactory` | plain function, or `type:` becomes `class:` |
| `FieldEvaluatorFactory` | module-level dict `type` → class to keep configs working, or `class:` per field (breaks configs) |
| `MeasurementLoggerFactory`, `MeasurementLogFactory` | replaced by the publishers (3) |

Doing this separately from the pydantic switch would mean rewriting the same constructors twice.

## 8. Results over comm: an `ICloudCover` interface

Cloudcover implements no pyobs interface and sends no events. Its results are only reachable over its own HTTP
server: sky queries (`/query/point`, `/query/area`, `/query/limiting_magnitude[/area]`, `/query/extinction`),
the `/weather` snapshot, `/status`, and the dashboard images. For the rest of the pyobs system the module is a
black box: a scheduler or `Mastermind` can't ask it whether a target is clear, and the GUI/web-admin see nothing.

Proposal: a new interface in core, along the lines of `IWeather` (methods plus a `state` dataclass):

- `state = CloudCoverState`: latest summary (`clouds`, `clouds_zenith`, `sky_brightness`, `extinction`,
  `lim_mag`, `pipeline`, `obs_time`), pushed via `set_state` after every result. Fits together with 6.
- Methods mirroring the queries: `get_cloud_cover(alt, az, radius=0)`, `get_limiting_magnitude(alt, az,
  radius=0)`, `get_extinction(alt, az, radius=0)`. Alt/az only; ra/dec conversion is the caller's job, like
  everywhere else in pyobs.

HTTP would then only be needed for the dashboard images (and `/weather` until pyobs-weather can read the
interface, see "Cloud cover as a weather sensor" below).

Open: who calls `/query/*` today? Nothing under `~/code/pyobs` does. If nobody does, the interface is the
replacement and the query routes can go. If something external does, keep them as a thin layer over the same
methods. Check the access log before deciding.

## Optional, lower value

- **Shared aiohttp server helper.** Core itself has four separate aiohttp setups (`Kiosk`, `HttpFileCache`,
  `BaseVideo`, the `HttpServer` processor), each with its own `AppRunner`/`TCPSite`/stop code; cloudcover adds a
  fifth. A small mixin in core would dedupe all of them. A core refactor first, cloudcover benefit is ~15 lines.
- **Hot pixels.** `_replace_hot_pixels` (Bayer-safe median of same-colour neighbours) and
  `calibration/darks.py` could become a core `HotPixels` processor. Core's `Calibration` needs an archive and
  ccdproc and has no hot-pixel step. Only worth it if another camera needs it.
- **Orientation.** Core's `Flip` processor has no rotation. `camera/orientation.py` could extend it. Tiny.
- **Cloud cover as a weather sensor.** The `/weather` route feeds pyobs-weather over HTTP. If cloud cover
  should show up in `IWeather`/FITS headers, `WeatherSensors` would need a cloud entry. That's a pyobs-weather
  decision more than a core one.

## What should stay in cloudcover

- **World models** (`FisheyeModel`, `PointedModel`, `ScaledModel`, `AlignedModel`) and the astrometric
  calibration (`calibration/astrometry.py`, `pointed.py`). Generic for all-sky cameras, but there's one user.
  Moving it adds a core API to maintain for no current gain. Revisit if a second all-sky consumer appears
  (e.g. a GUI overlay).
- **Star detection and photometry.** Core's `DaophotSourceDetection`/`SepSourceDetection` and the photutils/SEP
  photometry processors work on detected sources in an `Image`. Cloudcover does forced photometry at predicted
  catalogue positions on binned arrays, vectorised, and its thresholds are tuned against that. Swapping would
  change results and invalidate the benchmarks.
- **`RawImage`/`Frame` vs core `Image`.** Same data plus header, but core's layout is `(3, H, W)` and FITS
  centric; cloudcover's is `(H, W, 3)` with non-FITS inputs. Rewriting the pipelines around `Image` is a lot of
  churn for nothing measurable.
- `sky_query.py`, catalogue handling, limiting magnitude, rendering, placeholders, simulator, CLI: all
  domain-specific.

## Suggested order

1. Factories to `get_object` (1, done for world models) and module state (6, done): cloudcover only, small.
2. Docs: `ImageWatcherCamera` + `image_sender` as the FITS default (2A).
3. Core: `InfluxPublisher` + `BufferedPublisher` (3), then switch cloudcover. Needs the timestamp decision.
4. Core: `Debayer` processor + header helper (4), check the pyobs-asi `BAYERPAT` question on the way.
5. Core: `parse_time` (5).
6. `ICloudCover` (8), once it's clear who uses `/query/*`. Can go together with module state (6).
7. Cloudcover config cleanup (7), together with removing the remaining factories. Whenever, but after 3 so the
   measurement log factories are already gone.
