from pydantic import BaseModel, ConfigDict

from pyobs_cloudcover.pipeline.option_types import LooseInt


class AltAzGridOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    point_number: LooseInt = 100000
    limiting_altitude: float = 30.0
