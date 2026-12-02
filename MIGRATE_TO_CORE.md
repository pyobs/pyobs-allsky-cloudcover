# Cloudcover vs. pyobs-core: what to reuse, what to move

Survey of `pyobs_cloudcover` against `pyobs-core`. First written against core 2.32.0 and cloudcover `e087866`;
items 1, 6, 7, 8 and 9 are done since (core 2.33.0 added `ICloudCover`). Not a plan, just the findings and what is
left. The design of the interface is in `pyobs-core/specs/design/icloudcover.md`.

## Summary

The overlap is smaller than it looks. Most of cloudcover is all-sky specific (world models, star
matching, limiting magnitude, photometric calibration, simulator) and has no counterpart in core.
The real duplicates are infrastructure (1-7), plus two gaps that need something new (8, 9):

| # | Cloudcover | Core | Action |
|---|---|---|---|
| 1 | hand-written factories with hardcoded class names | `pyobs.object.get_object` | **Done** (world models use `get_object`, the others are gone) |
| 2 | `ingest/watcher.py` (`DirectoryWatcher`) | `ImageWatcherCamera` | **Done**: watcher removed, bitmaps arrive as `NewBitmapEvent` (core 2.34.0) |
| 3 | `measurement_log/` strategies + retry queue | `pyobs.utils.publisher.Publisher` | **Done**: `InfluxPublisher` + `BufferedPublisher` in core 2.36.0, `measurement_log/` removed |
| 4 | `camera/bayer.py` | nothing | **Optional**: a `Debayer` processor + header helper in core would serve the GUI, `Kiosk` and `to_jpeg`; cloudcover works without it. Header checked, see 4 |
| 5 | `obs_time.py` | `parse_time`, `time_from_filename`, `time_from_header` | **Done**: moved into core 2.34.0, `obs_time.py` removed |
| 6 | `status.py` | `Module.set_state` / `set_error_string` | **Done** |
| 7 | pydantic validate, then `model_dump()` to dicts | `pyobs_model_validate`, `pydantic_to_schema` | **Done** (pipelines and `publisher`, no factories, no config dumped to dicts) |
| 8 | results only over HTTP | interfaces + module state | **Done**: `ICloudCover` in core 2.33.0, HTTP server removed |
| 9 | no images since the HTTP server is gone | `NewImageEvent`, `QFitsWidget` | **Done**: overlay product in cloudcover, overlay layers in qfitswidget 1.3.1, `CloudCoverWidget` in pyobs-gui |

Everything else should stay in cloudcover (see the last section for why).

## 1. Factories: use `get_object`

`WorldModelFactory`, `MeasurementLogFactory`, `FieldEvaluatorFactory`, `StarReverseMatcherFactory`,
`PipelineControllerFactory` etc. mapped config strings to classes by hand.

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
`create_star_matcher` (see 7). `MeasurementLogFactory` went with the publishers (3).

## 2. Image ingestion: `ImageWatcherCamera` instead of `DirectoryWatcher`

**Done** (core 2.34.0, cloudcover #21; `keep` in core 2.35.0, #22). `DirectoryWatcher` and the `watch:` section are
gone; `image_sender` is the only image source. A config with `watch:` is rejected. Plan:
`pyobs-core/specs/plans/2026-12-01-newbitmapevent.md`, design: `pyobs-core/specs/design/newbitmapevent.md`.

- **Non-FITS files.** Core `ImageWatcherCamera` passes JPEG/PNG/TIFF through unchanged and announces them with a
  new `NewBitmapEvent` (`filename`, `image_type`, `obs_time` in UTC, `exptime`), optionally timed from the file
  name (`bitmap_timestamp`). Cloudcover reads the bytes from the VFS and decodes them with
  `camera.reader.decode_image`. The event's `obs_time` takes precedence over `camera.timestamp`; `offset` still
  applies.
- **Keep files.** Core 2.35.0 added `keep` to `ImageWatcher` (design: `pyobs-core/specs/design/imagewatcher-keep.md`).
  The four examples that used `after: keep` watch the archive with `keep: true`; the SAAO example still deletes
  from indi-allsky's export folder, as before.
- **Hidden files.** The examples anchor `pattern` at a `/` (`*/raw_ccd1_*.jpg`), so dotfile temp names don't
  match.
- **Empty directories.** indi-allsky writes into an hour directory it created earlier; core `ImageWatcher` got
  `remove_empty_dirs` (`false` in the SAAO example) so it doesn't remove that directory between frames.
- **Settle check when polling.** Still only `wait_time`. Matters only for poll mode; the examples use inotify.
- **Backlog.** With `keep`, a restart only processes files newer than the last one handled, and the first start
  skips the archive. Without `keep` (SAAO), every file left in the export folder is copied and announced on
  start; cloudcover analyses only the newest.
- **SAAO deployment.** Configs, user units and install steps for the ROTSE mast are in `deploy/saao/` (XMPP,
  `HttpFileCache`, a separate venv for the core modules). Not installed yet: it needs someone with access to the
  Pi, an XMPP server and two accounts. Until then the mast runs the old `watch:` version and can't take cloudcover
  updates.

## 3. Measurement log: move into core as publishers

**Done** (core 2.36.0, design: `pyobs-core/specs/design/influx-buffered-publisher.md`). The `time` keyword carries
`obs_time`; the config is `publisher:` (see `example.yaml` and `docs/source/migration.rst` item 7). The text below
is the original analysis. Verified against a real InfluxDB (see below); only an outage test is open.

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
and `measurment_logger.py`. `MemoryLog`/`NullLog` become test doubles or `MultiPublisher([])`. Verified
against a real InfluxDB 2 on 2026-12-02 (`test_real_influxdb`, which starts it with testcontainers); a database outage
has not been tried.

Open question: core's `Publisher.__call__` has no explicit timestamp. Cloudcover needs `obs_time` (not "now").
Either pass it as a reserved `time=` kwarg that `InfluxPublisher` understands, or add an optional `time`
parameter to the base class. The second is cleaner but touches every publisher.

## 4. Bayer handling: move into core (optional)

**Status (2026-12-02):** not needed for cloudcover. The camera in use (ASI178MC on the allsky Pi, via Allsky and
`allsky2fits.py`) writes the right header: `BAYERPAT = RGGB`, no `ROWORDER`. Checked on four daytime FITS from the
Pi with `guess_pattern` (RGGB wins every time) and, decisively, against Allsky's own debayered PNG of the same
exposure: the red-minus-blue colour map correlates +0.95 with RGGB, -0.95 with BGGR, 0.31 with GRBG. The sky was
overcast, so `guess_pattern` alone (blue sky) is weak; comparing with a reference image is not. Allsky names its
files in local time, the FITS `DATE-OBS` is UTC (one hour apart in winter). SAAO (indi-allsky) sends JPEG
(`bayer: none`), so no Bayer question there. `pyobs-asi` is not used by any of these setups; the risk paragraph
below applies only if someone runs it.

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

**Done** in core 2.34.0: `pyobs.utils.time.parse_time` (on `datetime.fromisoformat`; a seventh fractional digit
is now cut, not rounded), `time_from_filename`, and `pyobs.utils.fits.time_from_header`. `CameraProfile.obs_time`
uses them; `obs_time.py` and its tests are gone. astropy's `Time` was no replacement: it fails on offsets and
whitespace and turns a date-only value into midnight.

## 6. Module state

Done: ERROR after `error_after_failures` (3) failed frames in a row, and, if `stale_after` is set, when no new
image arrived for that long. Back to READY on its own. Frames without result don't count. Other states (closed,
starting, local) are left alone. This replaces the old HTTP `/status`.

## 7. Config validation

Done: all `*Options` are pydantic models (`extra="forbid"`), the 1.x legacy detection is gone, `PipelinesConfig`
validates the `pipelines` section, and the factory classes are replaced by `NightPipeline.from_options`,
`DayPipeline.from_options`, `PipelineController.from_config` and `create_star_matcher`. The
`measurement_log` config is gone with 3 (`publisher`).
Core could also validate with `pyobs_model_validate` and produce GUI schemas with `pydantic_to_schema`; not
needed so far.

## 8. Results over comm: `ICloudCover`

Done. `pyobs.interfaces.ICloudCover` (core 2.33.0) has `get_cloud_cover(alt, az, radius=0)` returning the cloud
fraction in a circle (`None` if there is no recent result or less than `min_coverage` of the area has data) and a
`CloudCoverState` (`total`, `zenith`, `sky_brightness`, `extinction`, `limiting_magnitude`, `pipeline`,
`obs_time`) published after every result. `Application` implements it. The HTTP server (`/query/*`, `/weather`,
`/status`, the dashboard images) is gone, and so are the configurable field evaluators. Details and the
reasons: `pyobs-core/specs/design/icloudcover.md`.

Open: `zenith_radius` (20 deg) and `min_coverage` (0.5) are guesses, never tried on real frames. A "too cloudy"
threshold in `Mastermind` or the scheduler is not built (see the design doc). The GUI widget is done (see 9).

## 9. GUI: state and all-sky image with cloud overlay

Goal: a `CloudCoverWidget` in pyobs-gui showing the `CloudCoverState` numbers and the latest all-sky image as the
camera sees it, with the cloud map (and the other maps) as switchable overlays. Fills plan step 9 in
`pyobs-core/specs/plans/2026-11-30-icloudcover.md`, extended by the image.

The GUI can't place the maps itself: they're values per alt/az position, and putting them on pixels needs the
world model, which lives in cloudcover. So cloudcover provides them in image pixels, and the GUI only draws.

### Cloudcover: an overlay product per frame

Done (`pyobs_cloudcover/overlay.py`, optional `overlay: {filename, binning}` section, docs "Overlay product"):

- After every result, a FITS file to the VFS (`filename` is a strftime format of the observation time), announced
  with a `NewImageEvent`. Failures are logged, the result counts anyway.
- Primary HDU: the frame in canonical orientation, binned by `binning` (4) and stretched for display, uint8, colour
  as `(3, H, W)`. Header `DATE-OBS`, `PIPELINE`, `BINNING`, `IMAGETYP=cloudcover`.
- Extensions with the same pixels, float32, tile compressed (lossless): `CLOUDS` (0 clear, 1 cloudy, NaN no
  data), and at night `EXTINCTION` and `LIMMAG` (mag). Nearest grid position per product pixel, through the world
  model the pipeline used for that frame (the results carry it now; the product is built before the next frame
  changes the aligned model).
- Size: ~1.2 MB per frame for the iagvt camera (3096x2080, 774x520 at bin 4).
- `ImagePipeline`, `ImageWriter`, `Seeing` without `sources` pick these files up too.

How the GUI finds the file: a `NewImageEvent` from cloudcover (decided; no core change). Downside: a GUI that
starts more than about a minute after the last frame drops the event as stale and shows nothing until the next
one. The rejected alternative was an `image` field in `CloudCoverState` (retained, but a core change).

Clear pixels in `CLOUDS` drawn with a plain colormap get tinted too (e.g. white for 0 in "Reds"). The GUI handles
this: it draws only cloudy pixels (>= 0.5) and sets the rest to NaN. The file keeps 0 for clear.

### qfitswidget: overlay layers

Done in thusser/qfitswidget#54 (released, pyobs-gui requires 1.3.1): `set_overlay(name, data, cmap, vmin, vmax, alpha, visible,
label, redraw)`, `remove_overlay`, `clear_overlays`, `set_overlay_visible`, `set_overlay_alpha`. Each layer is an
extra `imshow` right after the image (in the cached background, survives blitting), NaN transparent, values in
the mouse-over text, hidden with `show_overlay`. Layers stay for the next image; `redraw=False` sets several
before one `display()`.

### pyobs-gui: `CloudCoverWidget`

Done in pyobs/pyobs-gui#276 (`pyobs_gui/cloudcoverwidget.py`):

- Registered for `ICloudCover` in `mainwindow.py`, like `IWeather` -> `WeatherWidget`.
- State panel: total, zenith, sky brightness, extinction, limiting magnitude, pipeline, age of `obs_time`.
- `QFitsWidget` with the product, a layer selector (none, clouds, extinction, limiting magnitude; only the ones
  the file has) and an opacity slider.
- Requires pyobs-core >= 2.33.0 and qfitswidget >= 1.3.1.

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
  Moving it adds a core API to maintain for no current gain. The GUI overlay didn't change that: it gets the
  maps in pixels from the overlay product (9) and never needs the world model. Revisit if a second all-sky
  consumer needs alt/az to pixel itself.
- **Star detection and photometry.** Core's `DaophotSourceDetection`/`SepSourceDetection` and the photutils/SEP
  photometry processors work on detected sources in an `Image`. Cloudcover does forced photometry at predicted
  catalogue positions on binned arrays, vectorised, and its thresholds are tuned against that. Swapping would
  change results and invalidate the benchmarks.
- **`RawImage`/`Frame` vs core `Image`.** Same data plus header, but core's layout is `(3, H, W)` and FITS
  centric; cloudcover's is `(H, W, 3)` with non-FITS inputs. Rewriting the pipelines around `Image` is a lot of
  churn for nothing measurable.
- `sky_query.py`, catalogue handling, limiting magnitude, simulator, CLI: all domain-specific.

## What is left, in order

1. ~~Core: `InfluxPublisher` + `BufferedPublisher` (3), then switch cloudcover.~~ Done, see 3.
2. Optional: core `Debayer` processor + header helper (4). The Bayer header check is done, see 4.
3. Try `ICloudCover` on real frames and fix `zenith_radius` and `min_coverage` (`pytel-dev/configs/cloudcover.yaml`
   runs against iagvtsrv's allskycam; needs a calibration of that camera first). This is the only one that
   blocks using `ICloudCover` in operation.
