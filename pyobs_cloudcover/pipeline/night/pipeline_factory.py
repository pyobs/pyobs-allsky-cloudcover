import numpy as np
from astroplan import Observer
from pyobs.object import get_object

from pyobs_cloudcover.camera.profile import CameraProfile
from pyobs_cloudcover.cloud_info_calculator.coverage_change_calculator import CoverageChangeCalculator
from pyobs_cloudcover.cloud_info_calculator.coverage_info_calculator import CoverageInfoCalculator
from pyobs_cloudcover.data import resolve_catalog_path
from pyobs_cloudcover.pipeline.night.aligner import PointingAligner
from pyobs_cloudcover.pipeline.night.altaz_grid_generator.spherical_alt_az_generator import SphericalAltAzGenerator
from pyobs_cloudcover.pipeline.night.catalog.altaz_catalog_loader import AltAzCatalogLoader
from pyobs_cloudcover.pipeline.night.catalog.catalog_constructor import CatalogConstructor
from pyobs_cloudcover.pipeline.night.cloud_map_generator.cloud_map_generator import CloudMapGenerator
from pyobs_cloudcover.pipeline.night.lim_magnitude_map_generator.lim_magnitude_map_generator import (
    LimMagnitudeMapGenerator,
)
from pyobs_cloudcover.pipeline.night.moon_masker import MoonMasker
from pyobs_cloudcover.pipeline.night.photometry import PhotometricCalibrator
from pyobs_cloudcover.pipeline.night.pipeline import NightPipeline, PhotometrySettings
from pyobs_cloudcover.pipeline.night.pipeline_options import NightPipelineOptions
from pyobs_cloudcover.pipeline.night.preprocessor.image_masker import ImageMasker
from pyobs_cloudcover.pipeline.night.preprocessor.preprocessor import Preprocessor
from pyobs_cloudcover.pipeline.night.star_reverse_matcher.star_reverse_matcher_factory import StarReverseMatcherFactory
from pyobs_cloudcover.world_model import AlignedModel, ScaledModel, WorldModel


class NightPipelineFactory:
    def __init__(self, observer: Observer, camera: CameraProfile | None = None):
        self._observer = observer
        self._camera = camera or CameraProfile()

    def world_model(self, options: NightPipelineOptions) -> WorldModel:
        """The model in the coordinates of the binned image the pipeline analyses."""
        if options.legacy:
            # 1.x: the model was fitted on the flipped, binned image
            return get_object(options.model_options, WorldModel)
        config = options.model_options or self._camera.config.world_model
        if not config:
            raise ValueError("No world model: set camera.world_model (or pipelines.night.options.world_model)")
        model: WorldModel = ScaledModel(get_object(config, WorldModel), options.preprocessor_options.bin_size)
        if options.align.enabled:
            # corrected per frame by the PointingAligner; the catalogue projects through the same object
            model = AlignedModel(model)
        return model

    def __call__(self, options: NightPipelineOptions) -> NightPipeline:
        model = self.world_model(options)

        pre = options.preprocessor_options
        masker = ImageMasker.from_npy_file(pre.mask_file_path) if pre.mask_file_path else None
        preprocessor = Preprocessor(pre.bin_size, pre.flip_vertical, masker)

        cat = options.catalog_options
        catalog_constructor = CatalogConstructor(
            AltAzCatalogLoader.from_csv(resolve_catalog_path(cat.filepath)),
            model,
            self._observer,
            cat.alt_filter,
            cat.v_mag_filter,
            cat.distance_filter,
        )

        grid = options.altaz_grid_options
        altaz_map_generator = SphericalAltAzGenerator(grid.point_number, grid.limiting_altitude)
        star_reverse_matcher = StarReverseMatcherFactory(options.star_matcher_options)()
        lim = options.lim_mag_map_generator_options
        lim_mag_map_generator = LimMagnitudeMapGenerator(lim.radius, lim.integration_length, lim.estimator)
        cloud_map_generator = CloudMapGenerator(options.cloud_generator_options.threshold)
        coverage_info_calculator = CoverageInfoCalculator(CoverageChangeCalculator())
        moon_masker = MoonMasker(options.moon_apparent_size, self._observer)

        photometry = None
        ph = options.photometry
        if ph is not None and ph.get("enabled", True) and options.star_matcher_options.type == "aperture":
            unknown = set(ph) - {"enabled", "extinction_coefficient", "zero_point", "radius", "cloud_threshold",
                                 "cloud_map"}
            if unknown:
                raise ValueError(f"Unknown photometry option(s): {sorted(unknown)}")
            photometry = PhotometrySettings(
                PhotometricCalibrator(float(ph["extinction_coefficient"]), ph["zero_point"]),
                np.deg2rad(float(ph["radius"])),
                float(ph["cloud_threshold"]),
                bool(ph["cloud_map"]),
            )

        return NightPipeline(
            preprocessor,
            catalog_constructor,
            altaz_map_generator,
            star_reverse_matcher,
            lim_mag_map_generator,
            cloud_map_generator,
            moon_masker,
            coverage_info_calculator,
            sky_mask=None if options.legacy else self._camera.mask,
            photometry=photometry,
            model=model,
            aligner=PointingAligner(model, self._observer, options.align) if isinstance(model, AlignedModel) else None,
        )
