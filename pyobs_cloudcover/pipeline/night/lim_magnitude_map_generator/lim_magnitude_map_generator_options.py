from typing import Literal

from pydantic import BaseModel, ConfigDict

from pyobs_cloudcover.pipeline.option_types import LooseInt


class LimMagnitudeMapGeneratorOptions(BaseModel):
    """``estimator``: ``robust`` (best separating cut) or ``border`` (faintest seen vs brightest unseen)."""

    model_config = ConfigDict(extra="forbid")

    radius: float = 7.0
    integration_length: LooseInt = 1
    estimator: Literal["robust", "border"] = "robust"
