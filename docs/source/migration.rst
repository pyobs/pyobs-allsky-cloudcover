Migrating from 1.x
##################

1.x configs are no longer accepted as they are: a ``pipelines.night.options.preprocessor`` section,
``reverse_matcher`` and ``pipelines.day.options.mask_filepath`` are rejected with an error that names the key.
Unknown options are errors in every section. Convert the config as follows. The bundled star catalogue moved into
the package; ``catalog.filepath: data/catalog_v50.csv`` still finds it.

1. **Image source.** ``image_sender`` (the name of a pyobs camera module) is the only image source and is
   required; the module also needs a ``vfs`` that reaches the images and a ``comm``. To analyse files from a
   directory, run core's ``ImageWatcherCamera`` on it (``examples/*.camera.yaml``). By default it deletes
   every file once copied; with ``keep: true`` it watches the capture software's archive and leaves the
   files there (pyobs-core 2.35). JPEG, PNG and TIFF arrive as ``NewBitmapEvent``; its ``obs_time`` takes
   precedence over ``camera.timestamp`` (``offset`` still applies). A ``watch`` section (only in unreleased development versions) is rejected.

2. **Camera section.** Move the ``world_model`` out of the pipelines into a top-level ``camera`` section.
   Its coordinates change, though:

   * 1.x night models were fitted on the image *flipped vertically* and *binned 2x2*. New-style models use
     the full-resolution image in the camera's canonical orientation (``camera.orientation``; by default
     the image as stored). The flip mirrors the projection, which ``SimpleModel`` can't express, so
     convert to a ``FisheyeModel``. For a ``SimpleModel`` with ``F: 2`` fitted with ``bin_size: 2`` on
     an image of full-resolution height ``H``, the equivalent model is::

        class: pyobs_cloudcover.world_model.FisheyeModel
        projection: equisolid
        parity: -1
        a0: a0_old
        f: R_old
        c_x: 2 * c_x_old + 0.5
        c_y: H - 1 - (2 * c_y_old + 0.5)

     Other values of ``F`` have no exact equivalent; refit with ``pyobs-cloudcover calibrate``.
   * 1.x day models were in full-resolution raw pixels already; they carry over unchanged.

3. **Mask.** ``preprocessor.mask_filepath`` (night, flipped frame) and ``mask_filepath`` (day) become
   ``camera.mask`` (canonical frame, nonzero = sky). A mask is no longer multiplied into the image:
   stars outside it are simply not used, so obstructions no longer read as clouds.

4. **Night pipeline.** Replace ``preprocessor`` by ``bin_size``. The detector (``detector:``) and the
   estimator (``lim_mag_map.estimator``) default to ``aperture`` and ``robust``, which are considerably more
   accurate on simulated data; the limiting-magnitude threshold then needs re-tuning (typically 4-5.3 mag
   instead of 5.5), e.g. with ``pyobs-cloudcover replay``. To keep the 1.x method in a new-style config,
   set ``detector: {type: sigma, sigma_threshold: 3, window_size: 6}`` and
   ``lim_mag_map: {estimator: border}``. ``reverse_matcher.median_limit`` (ADU) becomes
   ``detector.max_background`` (fraction of the saturation level).

5. **Bayer pattern.** 1.x hardcoded the day pipeline's debayering (RGGB at the array origin). It now comes
   from the ``BAYERPAT``/``COLORTYP`` header keywords (honouring ``ROWORDER``) or ``camera.bayer``.

6. **No HTTP server.** The web service is gone, with the ``server`` option, the ``/query/*``, ``/weather`` and
   ``/status`` routes and the dashboard images. Query the module through the pyobs interface ``ICloudCover``
   (``get_cloud_cover(alt, az, radius)`` and its state) instead; it answers in fractions (0-1), not percent, and
   takes alt/az only (convert ra/dec in the caller). Remove ``server:`` from the config.

7. **Publisher instead of measurement log.** ``measurement_log`` is rejected. Use ``publisher`` with core's
   publishers (``pyobs-core>=2.36``): ``BufferedPublisher`` keeps the queue, retry and drop-oldest behaviour of the
   old logger, ``InfluxPublisher`` writes the points. ``logger: {type: influx, url, bucket, org, token, timeout,
   measurement}`` becomes::

       publisher:
         class: pyobs.utils.publisher.BufferedPublisher
         publisher:
           class: pyobs.utils.publisher.InfluxPublisher
           url: ...
           bucket: ...
           org: ...
           token: ...
           timeout: 10
           measurement: cloudcover

   ``type: none`` and ``type: memory`` become no ``publisher`` (or ``pyobs.utils.publisher.LogPublisher``). The
   points are the same, except that all numbers are written as float. A point InfluxDB rejects (HTTP 400/422) is
   dropped instead of blocking the queue. ``influxdb-client`` is not installed by default: use the ``influx``
   extra (``pyobs-allsky-cloudcover[influx]``).

8. **Fixed fields.** The configurable ``measurements`` (``total``, ``zenith`` with an altitude, ``sun``, ``moon``,
   ``change``, ``skymag``, ``extinction``, ``zero_point``, ``limiting_magnitude``) are gone, and a config that
   still has them is rejected. The Influx point is one measurement, ``cloudcover`` (``measurement`` of the ``InfluxPublisher``),
   with the fields ``total``, ``zenith`` (within ``zenith_radius`` of the zenith, not above an altitude),
   ``sky_brightness``, ``extinction`` and ``limiting_magnitude`` (means over the whole sky). Sun and moon cover,
   the change since the last image and the zero point are no longer written. Existing dashboards and queries
   need the new names.
