"""Validation of the module config (pydantic), so mistakes surface at startup with a clear message.

The camera section is validated by ``CameraConfig``; pipeline options by the pipelines' own option classes.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from pyobs_cloudcover.pipeline.day.pipeline_options import DayPipelineOptions
from pyobs_cloudcover.pipeline.night.pipeline_options import NightPipelineOptions


class IntervalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: float | None = None
    end: float | None = None


class DayPipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alt_interval: IntervalConfig = Field(default_factory=IntervalConfig)
    options: DayPipelineOptions = Field(default_factory=DayPipelineOptions)


class NightPipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alt_interval: IntervalConfig = Field(default_factory=IntervalConfig)
    options: NightPipelineOptions = Field(default_factory=NightPipelineOptions)


class PipelinesConfig(BaseModel):
    """The ``pipelines`` section: a pipeline that isn't listed isn't run."""

    model_config = ConfigDict(extra="forbid")

    day: DayPipelineConfig | None = None
    night: NightPipelineConfig | None = None

    @field_validator("day", "night", mode="before")
    @classmethod
    def _empty_means_defaults(cls, value: Any) -> Any:
        # `night:` with nothing under it in YAML
        return {} if value is None else value
