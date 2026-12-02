from pydantic import BaseModel, ConfigDict


class CloudMapGeneratorOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float
