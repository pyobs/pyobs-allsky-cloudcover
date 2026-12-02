from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pyobs_cloudcover.pipeline.night.aligner import AlignOptions
from pyobs_cloudcover.pipeline.night.altaz_grid_generator.altaz_grid_options import AltAzGridOptions
from pyobs_cloudcover.pipeline.night.catalog.catalog_constructor_options import CatalogConstructorOptions
from pyobs_cloudcover.pipeline.night.cloud_map_generator.cloud_map_generator_options import CloudMapGeneratorOptions
from pyobs_cloudcover.pipeline.night.lim_magnitude_map_generator.lim_magnitude_map_generator_options import (
    LimMagnitudeMapGeneratorOptions,
)
from pyobs_cloudcover.pipeline.night.star_reverse_matcher.star_reverse_matcher_options import StarReverseMatcherOptions
from pyobs_cloudcover.pipeline.option_types import LooseInt


def _default_cloud_map() -> CloudMapGeneratorOptions:
    # camera specific; defaults chosen on simulated images (benchmarks/night_method.py)
    return CloudMapGeneratorOptions(threshold=4.6)


class PhotometryOptions(BaseModel):
    """Photometric mode (needs the aperture detector): cloud extinction per star and its map, the zero point and
    the zenith sky brightness. With ``cloud_map: true`` (benchmarks/photometry.py) the cloud map comes from the
    extinction instead of the limiting magnitude, with a threshold in magnitudes of extinction, the same for every
    camera; the limiting-magnitude map is used while no zero point is known."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    extinction_coefficient: float = 0.2
    zero_point: float | None = None
    radius: float = 7.0
    cloud_threshold: float = 0.5
    cloud_map: bool = True


class NightPipelineOptions(BaseModel):
    """Options of the night pipeline.

    The world model and sky mask come from the camera profile (canonical, full-resolution pixels) unless
    ``world_model`` is set here.
    """

    model_config = ConfigDict(extra="forbid")

    world_model: dict[str, Any] | None = None
    bin_size: LooseInt = 2
    catalog: CatalogConstructorOptions = Field(default_factory=CatalogConstructorOptions)
    detector: StarReverseMatcherOptions = Field(default_factory=StarReverseMatcherOptions)
    altaz_grid: AltAzGridOptions = Field(default_factory=AltAzGridOptions)
    lim_mag_map: LimMagnitudeMapGeneratorOptions = Field(default_factory=LimMagnitudeMapGeneratorOptions)
    cloud_map: CloudMapGeneratorOptions = Field(default_factory=_default_cloud_map)
    moon_apparent_size: float = 10.0
    photometry: PhotometryOptions = Field(default_factory=PhotometryOptions)
    align: AlignOptions = Field(default_factory=AlignOptions)
