pyobs-allsky-cloudcover
########################

A `pyobs <https://www.pyobs.org>`_ module that estimates cloud cover from all-sky camera images. It works with
any camera, from a Raspberry Pi HQ camera to a cooled ZWO, mono or colour, at any resolution and bit depth: it
picks images up from the directory your capture software writes into (or from a pyobs camera module), can write
cloud fractions to InfluxDB and answers queries over HTTP.

.. toctree::
   :maxdepth: 1

   calibration
   simulator
   accuracy
   migration


How it works
************

Every new image goes through the **camera profile** (``camera`` section): it is read (FITS, PNG/TIFF/JPEG,
DNG), dark-subtracted and cleaned of hot pixels, turned into the canonical orientation, and given its Bayer
pattern, saturation level and an exact UTC timestamp. The **pipeline** for the sun's altitude at that time then
analyses it on a fixed grid of sky positions:

Night (sun below -18 deg by default)
    The catalogue stars above the horizon are projected into the image with the **world model** (the lens),
    and each is tested for a star at its position (aperture photometry against the local background). Around
    every sky position, the cut between the magnitudes of the seen and unseen stars within 7 deg is the
    **limiting magnitude**; below a camera-specific threshold the position is cloudy. Stars behind the sky
    mask aren't used; the area around the moon is masked.

Night, photometric (default in new-style configs)
    The stars that are detected are also measured. Against a zero point (learnt from frames that look clear,
    or set in the config) and the atmospheric extinction per airmass, each gives the **cloud extinction** in
    front of it in magnitudes; stars that should have been easy to see but weren't give a lower limit. The map
    of that extinction (cloudy from 0.5 mag) replaces the limiting-magnitude cloud map wherever stars measure it:
    there it isn't fooled by moonlight, sees thin cloud, and needs no camera-specific threshold. Elsewhere (under a
    bright moon, often more than half the sky) and until a zero point is known, the limiting magnitude decides.
    The same zero point gives the zenith **sky brightness** in mag/arcsec^2.
    Stretched (non-linear) images can't be measured; use ``photometry: {cloud_map: false}`` for them.

Day (sun above -6 deg in the examples)
    Clear sky is blue and clouds are white or grey: the colour ratio blue/red + blue/green of the raw colours
    is thresholded; the area around the sun is masked. Needs a colour camera.

Twilight (in between)
    Neither method is reliable (a brighter sky looks like cloud to the night method, the sky loses its colour
    for the day method), so there is no result; ``/status`` says why.

Images are analysed one at a time off the event loop; if the analysis falls behind, only the newest image is
analysed. If a measurement log is configured, results are queued for InfluxDB and retried if the database is
down.


Installation and running
************************

::

    uv venv /opt/pyobs-cloudcover && uv pip install --python /opt/pyobs-cloudcover pyobs-allsky-cloudcover
    /opt/pyobs-cloudcover/bin/pyobs cloudcover.yaml

Writing to InfluxDB needs the ``influx`` extra (``pyobs-allsky-cloudcover[influx]``).

``deploy/`` has a systemd unit and a Dockerfile. To set up a camera, see :doc:`calibration`.


Configuration
*************

``example.yaml`` is a commented, generic config; ``examples/`` has complete configs for the camera presets
of the simulator. In outline::

    class: pyobs_cloudcover.application.Application
    watch:            # directory the capture software writes into (and/or image_sender: <camera module>)
      path: /var/lib/allsky/images
      pattern: "*.fits"
    error_after_failures: 3   # optional, see "Module state"
    stale_after: 600          # optional, off by default
    zenith_radius: 20         # optional, degrees around the zenith for the state's "zenith" value
    min_coverage: 0.5         # optional, see "pyobs interface"
    camera:           # Bayer pattern, orientation, timestamps, dark, hot pixels, mask, world model
      ...
    server: {url: 0.0.0.0, port: 8080}
    measurement_log:  # optional: which fields to compute and where to write them (type: influx, memory or none)
      logger: {type: influx, url: ..., bucket: ..., org: ..., token: ...}
      measurements:
        cloud_total: [{type: total, name: cloudcover}]
        cloud_zenith: [{type: zenith, name: cloudcover, altitude: 80}]
    pipelines:
      night: {alt_interval: {end: -18}, options: {cloud_map: {threshold: 4.6}}}
      day: {alt_interval: {start: -6}, options: {cloud_map: {threshold: 1.85}}}
    location: {latitude: ..., longitude: ..., elevation: ...}

The config is validated at startup. Measurement field types: ``total`` (whole sky), ``zenith`` (above
``altitude``), ``sun``/``moon`` (within ``radius`` of it) and ``change`` (fraction of positions that changed
since the previous image). Fractions are 0-1. From the photometric mode (night): ``skymag`` (zenith sky
brightness, mag/arcsec^2, like pyobs' SKYMAG sensor), ``extinction`` (mean cloud extinction in mag above
``altitude``), ``zero_point``; and ``limiting_magnitude`` (mean above ``altitude``).

Camera
======

``bayer``
    ``auto`` (``BAYERPAT``/``COLORTYP`` header keywords, honouring ``ROWORDER`` and ``X/YBAYROFF``), ``none``
    (mono) or the pattern of the stored array's first row (RGGB, BGGR, GRBG, GBRG).
``orientation``
    ``flip_x``, ``flip_y``, ``rotate`` (0/90/180/270): raw image to canonical image. Masks and the world model
    refer to the canonical image.
``timestamp``
    ``source`` (``auto``, ``header``, ``filename``, ``mtime``), ``keywords``, ``filename_format`` (strptime),
    ``timezone`` for timestamps without one, ``offset`` in seconds.
``saturation`` / ``bit_depth``
    Saturation level in ADU; guessed from the data if not given (left-shifted 12/14-bit data is recognised).
``dark``, ``hot_pixels``, ``mask``
    Files from ``pyobs-cloudcover darks|hot-pixels|mask``.
``world_model``
    ``FisheyeModel`` (equidistant, equisolid, stereographic, orthographic or polynomial lens; from
    ``pyobs-cloudcover calibrate``), ``SimpleModel`` or ``WCSModel`` (a FITS file with a WCS).

Night pipeline options
======================

``bin_size`` (2; even for colour cameras), ``catalog`` (``filepath`` empty for the bundled Bright Star
Catalogue, ``filter.alt``, ``filter.v_mag``), ``detector`` (``type: aperture`` with ``snr``, ``search_radius``,
``aperture_radius``, ``annulus``, ``max_background``; or ``type: sigma``, the 1.x detector), ``altaz_grid``
(``point_number``, ``limiting_altitude``), ``lim_mag_map`` (``radius``, ``estimator: robust|border``,
``integration_length``), ``cloud_map.threshold`` (limiting magnitude), ``moon_apparent_size``,
``photometry`` (``enabled``, ``cloud_map`` true/false, ``cloud_threshold`` in mag of extinction (0.5),
``zero_point`` (from ``pyobs-cloudcover replay``; learnt if not set), ``extinction_coefficient`` (mag per
airmass, 0.2), ``radius``; needs the aperture detector).

Day pipeline options
====================

``bin_size`` (2), ``cloud_map.threshold`` (colour ratio), ``sun_apparent_size``.

pyobs interface
===============

The module implements ``pyobs.interfaces.ICloudCover`` (pyobs-core, design: ``specs/design/icloudcover.md``
there).

* ``get_cloud_cover(alt, az, radius=0)`` returns the cloud fraction (0 clear, 1 overcast) within ``radius``
  degrees of the position, or ``None``. Radius 0 is a single position.
* The state, published after every analysed image, has ``total`` (whole sky) and ``zenith`` (within
  ``zenith_radius`` degrees of the zenith) cloud fractions, ``sky_brightness`` (night, V mag/arcsec^2),
  ``extinction`` and ``limiting_magnitude`` (night, means over the sky), ``pipeline`` and ``obs_time``.

A value is ``None`` if there is no result yet or it is older than ``stale_after``, or if less than
``min_coverage`` (0.5) of the grid positions in the area have a value (masked, outside the image, no star
data), so a masked horizon can't read as clear. Positions are counted, not area: the night grid is equal-area,
the day grid is the image pixels, which weight the horizon somewhat more.

Module state
============

The pyobs module state (shown in pyobs-gui and pyobs-web-admin) goes to ``error``, with the reason as error
string, when

* ``error_after_failures`` (3) frames in a row failed (exceptions while reading or analysing), or
* no new image arrived for ``stale_after`` seconds. Off unless set, since some setups stop the camera during the
  day.

It goes back to ``ready`` on its own once the cause is gone. A frame without result (no pipeline for the sun's
altitude, too few stars, ...) is not a failure. A manual error reset only lasts until the next check (every
10 s) if the cause is still there.


Web service
***********

All positions are degrees, either ``alt``/``az`` or ``ra``/``dec``. Every query answer has ``obs_time`` (Unix
time of the image the answer is based on), ``pipeline`` (``night``/``day``) and, if the latest image gave no
result, ``reason``.

``/query/point?alt=..&az=..``
    ``value``: whether the analysed position closest to the given one is cloudy (null if unknown).
``/query/area?alt=..&az=..&radius=..``
    ``fraction``: cloudy fraction (0-1) within ``radius``; ``value``: the same in percent (deprecated).
``/query/limiting_magnitude?alt=..&az=..``
    ``value``: limiting magnitude (V) at the closest analysed position (night only).
``/query/limiting_magnitude/area?alt=..&az=..&radius=..``
    ``mean``, ``min``, ``max`` of the limiting magnitude within ``radius``.
``/query/extinction?alt=..&az=..[&radius=..]``
    ``value``: cloud extinction (mag) at the closest position, or the mean within ``radius``; also
    ``sky_brightness`` (zenith, mag/arcsec^2) and ``zero_point`` (photometric mode, night only).
``/weather``
    A flat snapshot for weather aggregators such as pyobs-weather's JSON station: ``time`` (ISO, UTC),
    ``clouds`` and ``clouds_zenith`` (percent, above 30 deg and within 10 deg of the zenith), ``skymag``,
    ``extinction``, ``lim_mag`` (night), ``pipeline``.
``/status``
    Frames received/analysed/skipped/without result/failed/failed in a row, last file, ``last_received_at``,
    ``result_age`` (seconds since the
    observation the API serves), pipeline, ``reason``, last error.
``/cloud_map.png``, ``/limiting_magnitude.png``, ``/extinction.png``, ``/cloud_map.html``
    Sky maps (north up, east left) for dashboards. The extinction map (0-3 mag) needs the photometric mode.
    When there is no map to show, these return a placeholder image of the same size saying why (also in the
    ``X-Placeholder`` header): no image yet, camera stopped, analysis failed, or no pipeline for the sun's
    altitude. For an expected gap (e.g. daylight with only the night pipeline) it names what it is waiting for
    and the configured sun altitude ("Daytime pipeline is off / Waiting for night: sun below -18°").
``/image.png``
    The latest analysed camera image (canonical orientation, debayered, at most 720 px, stretched for display),
    also when it gave no result.


Command-line tools
******************

``pyobs-cloudcover``
    ``calibrate``, ``mask``, ``darks``, ``hot-pixels``, ``replay``, ``catalog``: see :doc:`calibration`.
``pyobs-cloudcover-sim``
    Simulated all-sky images with ground truth: see :doc:`simulator`.
