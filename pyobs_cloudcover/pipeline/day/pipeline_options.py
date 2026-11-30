from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pyobs_cloudcover.pipeline.night.cloud_map_generator.cloud_map_generator_options import CloudMapGeneratorOptions
from pyobs_cloudcover.pipeline.option_types import LooseInt


def _default_cloud_map() -> CloudMapGeneratorOptions:
    # blue/red + blue/green below which a pixel is cloudy; camera specific (this suits the simulated presets)
    return CloudMapGeneratorOptions(threshold=1.85)


class DayPipelineOptions(BaseModel):
    """Options of the day pipeline.

    The world model and mask come from the camera profile (unless ``world_model`` is set here); ``bin_size`` sets the
    binning of the colour-ratio map.
    """

    model_config = ConfigDict(extra="forbid")

    world_model: dict[str, Any] | None = None
    bin_size: LooseInt = 2
    cloud_map: CloudMapGeneratorOptions = Field(default_factory=_default_cloud_map)
    # radius (deg) masked around the sun: its glare, not just its disc
    sun_apparent_size: float = 12.0
