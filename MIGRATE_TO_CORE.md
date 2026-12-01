# Cloudcover vs. pyobs-core: what to reuse, what to move

Survey of `pyobs_cloudcover` against `pyobs-core`. First written against core 2.32.0 and cloudcover `e087866`;
items 1, 6, 7 and 8 are done since (core 2.33.0 added `ICloudCover`). Not a plan, just the findings and what is
left. The design of the interface is in `pyobs-core/specs/design/icloudcover.md`.

## Summary

The overlap is smaller than it looks. Most of cloudcover is all-sky specific (world models, star
matching, limiting magnitude, photometric calibration, simulator) and has no counterpart in core.
The real duplicates are infrastructure (1-7), plus two gaps that need something new (8, 9):

| # | Cloudcover | Core | Action |
|---|---|---|---|
| 1 | hand-written factories with hardcoded class names | `pyobs.object.get_object` | **Done** (world models use `get_object`, the others are gone) |
| 2 | `ingest/watcher.py` (`DirectoryWatcher`) | `ImageWatcherCamera` | **Use core for FITS**, keep watcher for the rest (or extend core) |
| 3 | `measurement_log/` strategies + retry queue | `pyobs.utils.publisher.Publisher` | **Move into core** as an Influx publisher + buffered publisher (smaller now, see 3) |
| 4 | `camera/bayer.py` | nothing | **Move into core** as a `Debayer` processor + header helper |
| 5 | `obs_time.py` | nothing comparable | **Move into core** (`pyobs.utils.fits` or `pyobs.utils.time`) |
| 6 | `status.py` | `Module.set_state` / `set_error_string` | **Done** |
| 7 | pydantic validate, then `model_dump()` to dicts | `pyobs_model_validate`, `pydantic_to_schema` | **Mostly done** (pipelines, no factories); logger config still dumped to a dict |
| 8 | results only over HTTP | interfaces + module state | **Done**: `ICloudCover` in core 2.33.0, HTTP server removed |
| 9 | no images since the HTTP server is gone | `NewImageEvent`, `QFitsWidget` | **New**: overlay product in cloudcover, overlay layers in qfitswidget, widget in pyobs-gui |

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

Done later: `FieldEvaluatorFactory` and `MeasurementLoggerFactory` went with the field evaluators, and the
pipeline factories and `StarReverseMatcherFactory` were replaced by `from_options`/`from_config`/
`create_star_matcher` (see 7). Only `MeasurementLogFactory` (`type: influx|memory|none`) is left; it goes
with the publishers (3).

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

Since the field evaluators are gone, the cloudcover side is small: one point per image with the numbers of
`CloudCoverState` (`state_fields()`), written by `Influx` (one measurement name, `logger.measurement`) through
`MeasurementLogger`'s queue.

Proposal for core:

- `InfluxPublisher(url, org, bucket, token, measurement, timeout)`, writing `kwargs` as fields
  (`influxdb-client` is already in core's `full` extra).
- `BufferedPublisher(publisher, max_queue, retry_min, retry_max)`: wraps any publisher with cloudcover's
  queue/backoff logic, so a down InfluxDB never blocks or crashes a module. Useful for `Seeing` too.

Then cloudcover calls the publisher once per image with `**state_fields(state)` and deletes `logger_strategies/`
and `measurment_logger.py`. `MemoryLog`/`NullLog` become test doubles or `MultiPublisher([])`. Not verified
against a real InfluxDB yet (`test_real_influxdb` needs Docker and has never been run).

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

Done: ERROR after `error_after_failures` (3) failed frames in a row, and, if `stale_after` is set, when no new
image arrived for that long. Back to READY on its own. Frames without result don't count. Other states (closed,
starting, local) are left alone. This replaces the old HTTP `/status`.

## 7. Config validation

Done: all `*Options` are pydantic models (`extra="forbid"`), the 1.x legacy detection is gone, `PipelinesConfig`
validates the `pipelines` section, and the factory classes are replaced by `NightPipeline.from_options`,
`DayPipeline.from_options`, `PipelineController.from_config` and `create_star_matcher`. Still open: the
`measurement_log` config is dumped to a dict before `MeasurementLogFactory` reads it. That goes away with 3.
Core could also validate with `pyobs_model_validate` and produce GUI schemas with `pydantic_to_schema`; not
needed so far.

## 8. Results over comm: `ICloudCover`

Done. `pyobs.interfaces.ICloudCover` (core 2.33.0) has `get_cloud_cover(alt, az, radius=0)` returning the cloud
fraction in a circle (`None` if there is no recent result or less than `min_coverage` of the area has data) and a
`CloudCoverState` (`total`, `zenith`, `sky_brightness`, `extinction`, `limiting_magnitude`, `pipeline`,
`obs_time`) published after every result. `Application` implements it. The HTTP server (`/query/*`, `/weather`,
`/status`, the dashboard images) is gone, and so are the configurable field evaluators. Details and the
reasons: `pyobs-core/specs/design/icloudcover.md`.

Open: `zenith_radius` (20 deg) and `min_coverage` (0.5) are guesses, never tried on real frames. A GUI widget
and a "too cloudy" threshold in `Mastermind` or the scheduler are not built (see the plan, step 9, and the design
doc).

## 9. GUI: state and all-sky image with cloud overlay

Goal: a `CloudCoverWidget` in pyobs-gui showing the `CloudCoverState` numbers and the latest all-sky image as the
camera sees it, with the cloud map (and the other maps) as switchable overlays. Fills plan step 9 in
`pyobs-core/specs/plans/2026-11-30-icloudcover.md`, extended by the image.

The GUI can't place the maps itself: they're values per alt/az position, and putting them on pixels needs the
world model, which lives in cloudcover. So cloudcover provides them in image pixels, and the GUI only draws.

### Cloudcover: an overlay product per frame

- After every result, write a FITS file to the VFS (e.g. `/cache/cloudcover-<time>.fits`) and announce it.
- Primary HDU: the frame in canonical orientation (what the world model and the masks refer to), debayered and
  binned, colour as `(3, H, W)` (core's layout, which `QFitsWidget` reads). Plus the usual header (`DATE-OBS`,
  pipeline).
- One image extension per map, same pixels: `CLOUDS` (0 clear, 1 cloudy, NaN no data), and at night
  `EXTINCTION` (mag) and `LIMMAG` (mag). The day pipeline has a per-pixel map already; the night maps are on the
  alt/az grid and get rasterised through the world model (nearest grid point per binned pixel).
- Parts of the deleted `web_api/render.py` (in git before `2f39296`: `_display_rgb`, `_canvas_altaz`, `_sample`)
  do most of this and can come back in a smaller form.

Size: at the night pipeline's `bin_size` 2 a 2028x1520 frame is 1014x760; as float32 that's ~9 MB for the colour
image plus ~3 MB per map, every minute. Needs a product binning of its own (4 gives ~1/4 of that), integer
image data and/or tile compression (`CompImageHDU`). Decide when building it.

How the GUI finds the file:

- **State field (recommended):** add `image: str = ""` (VFS path of the latest product) to `CloudCoverState`.
  The state is retained, so a GUI started later gets the latest image right away. Core change (2.34).
- **`NewImageEvent` from cloudcover:** no core change, but a GUI that starts more than about a minute after the
  last frame drops the event as stale and shows nothing until the next one.

### qfitswidget: overlay layers

`QFitsWidget` already has an overlay concept (`show_overlay`, drawn after the image and blitted), but only for
built-in items: centre mark, N/E arrows, text, zoom. There's no way to add an image layer. Proposal:

- `set_overlay(name, data, cmap, vmin, vmax, alpha)` / `remove_overlay(name)`, drawn as an extra `imshow` right
  after the image in `_draw_image` (so it's in the cached background and survives blitting), NaN transparent.
- Overlay values in the mouse-over text (e.g. "extinction 0.8 mag").
- Generic, so other users (e.g. a guiding or flat-field mask) get it for free.

Colour `(3, H, W)` data is already supported (moved to `(H, W, 3)` in `display`).

### pyobs-gui: `CloudCoverWidget`

- Registered for `ICloudCover` in `mainwindow.py`, like `IWeather` -> `WeatherWidget`.
- State panel: total, zenith, sky brightness, extinction, limiting magnitude, pipeline, age of `obs_time`.
- `QFitsWidget` with the product, a layer selector (none, clouds, extinction, limiting magnitude; only the ones
  the file has) and an opacity slider.
- Needs pyobs-core >= 2.33 (the GUI pins 2.31.0) and the new qfitswidget.

Order: qfitswidget overlays, cloudcover product (plus the core state field), then the widget. If this grows a
design doc, it's cross-repo, so it goes to `pyobs-core/specs/`.

## Optional, lower value

- **Hot pixels.** `_replace_hot_pixels` (Bayer-safe median of same-colour neighbours) and
  `calibration/darks.py` could become a core `HotPixels` processor. Core's `Calibration` needs an archive and
  ccdproc and has no hot-pixel step. Only worth it if another camera needs it.
- **Orientation.** Core's `Flip` processor has no rotation. `camera/orientation.py` could extend it. Tiny.
- **Cloud cover as a weather sensor.** Nothing feeds pyobs-weather any more (the `/weather` route is gone). If
  cloud cover should show up in `IWeather`/FITS headers, `WeatherSensors` would need a cloud entry and
  pyobs-weather would read `ICloudCover`. That's a pyobs-weather decision more than a core one.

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
- `sky_query.py`, catalogue handling, limiting magnitude, simulator, CLI: all domain-specific.

## What is left, in order

1. Docs: `ImageWatcherCamera` + `image_sender` as the FITS default (2A).
2. Core: `InfluxPublisher` + `BufferedPublisher` (3), then switch cloudcover. Needs the timestamp decision.
3. Core: `Debayer` processor + header helper (4), check the pyobs-asi `BAYERPAT` question on the way.
4. Core: `parse_time` (5).
5. Try `ICloudCover` on real frames and fix `zenith_radius` and `min_coverage` (`pytel-dev/configs/cloudcover.yaml`
   runs against iagvtsrv's allskycam; needs a calibration of that camera first).
6. GUI: overlay layers in qfitswidget, overlay product in cloudcover, `CloudCoverWidget` in pyobs-gui (9).
