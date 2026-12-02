pyobs-allsky-cloudcover
########################

A `pyobs <https://www.pyobs.org>`_ module that estimates cloud cover from all-sky camera images. It works with
any camera, from a Raspberry Pi HQ camera to a cooled ZWO, mono or colour, at any resolution and bit depth: it
picks images up from the directory your capture software writes into (or from a pyobs camera module), can write
cloud fractions to InfluxDB and answers queries through the pyobs interface ``ICloudCover``.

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
    for the day method), so there is no result; the log says why.

Images are analysed one at a time off the event loop; if the analysis falls behind, only the newest image is
analysed. If a publisher is configured (``publisher``), the numbers of each result are written through it; with a
``BufferedPublisher`` around an ``InfluxPublisher`` they are queued and retried if the database is down.


Installation and running
************************

::

    uv venv /opt/pyobs-cloudcover && uv pip install --python /opt/pyobs-cloudcover pyobs-allsky-cloudcover
    /opt/pyobs-cloudcover/bin/pyobs cloudcover.yaml

Writing to InfluxDB needs the ``influx`` extra (``pyobs-allsky-cloudcover[influx]``, which installs ``pyobs-core[influx]``).

``deploy/`` has a systemd unit and a Dockerfile. To set up a camera, see :doc:`calibration`.


Configuration
*************

``example.yaml`` is a commented, generic config; ``examples/`` has complete configs for the camera presets
of the simulator. In outline::

    class: pyobs_cloudcover.application.Application
    image_sender: allskycam   # the camera module, e.g. an ImageWatcherCamera (examples/*.camera.yaml)
    vfs: ...                  # with the root that module copies images to
    comm: ...                 # a pyobs comm that reaches it
    error_after_failures: 3   # optional, see "Module state"
    stale_after: 600          # optional, off by default
    zenith_radius: 20         # optional, degrees around the zenith for the state's "zenith" value
    min_coverage: 0.5         # optional, see "pyobs interface"
    overlay:                  # optional, see "Overlay product"
      filename: /cache/cloudcover-%Y%m%d-%H%M%S.fits
    camera:           # Bayer pattern, orientation, timestamps, dark, hot pixels, mask, world model
      ...
    publisher:        # optional: write the state, e.g. to InfluxDB (pyobs.utils.publisher)
      class: pyobs.utils.publisher.BufferedPublisher
      publisher:
        class: pyobs.utils.publisher.InfluxPublisher
        url: ...
        bucket: ...
        org: ...
        token: ...
        measurement: cloudcover
    pipelines:
      night: {alt_interval: {end: -18}, options: {cloud_map: {threshold: 4.6}}}
      day: {alt_interval: {start: -6}, options: {cloud_map: {threshold: 1.85}}}
    location: {latitude: ..., longitude: ..., elevation: ...}

The config is validated at startup. With a ``publisher`` every analysed image writes one point at the time of the
image (the ``time`` argument; for InfluxDB the measurement name is the publisher's ``measurement``), with the numbers
of the state: ``total``, ``zenith``, ``sky_brightness``, ``extinction`` and ``limiting_magnitude``. Fractions are 0-1;
fields without a value are left out. The field set is fixed: there are no configurable measurements any more.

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
    ``timezone`` for timestamps without one, ``offset`` in seconds. A ``NewBitmapEvent`` with an ``obs_time``
    (UTC) takes precedence over all of these except ``offset``.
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

Overlay product
===============

With an ``overlay`` section, every result also writes a FITS file for display and announces it with a
``NewImageEvent`` (pyobs-gui shows it with the cloud map on top):

* primary HDU: the frame in canonical orientation, binned by ``overlay.binning`` (4) and stretched for display
  (uint8, colour as (3, H, W)), with ``DATE-OBS`` and ``PIPELINE``;
* image extensions with the same pixels: ``CLOUDS`` (1 cloudy, 0 clear, NaN unknown), and at night ``EXTINCTION``
  and ``LIMMAG`` (mag). Tile compressed, lossless.

``overlay.filename`` is a VFS path and a strftime format of the observation time (UTC); a fixed name is
overwritten every time. The maps are put on the pixels through the world model, so they only line up once the
camera is calibrated. Image pipelines, writers etc. that listen to ``NewImageEvent`` from every module (no
``sources`` set) get these files too.


Command-line tools
******************

``pyobs-cloudcover``
    ``calibrate``, ``mask``, ``darks``, ``hot-pixels``, ``replay``, ``catalog``: see :doc:`calibration`.
``pyobs-cloudcover-sim``
    Simulated all-sky images with ground truth: see :doc:`simulator`.
