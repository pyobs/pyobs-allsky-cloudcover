"""Validation of the module config (pydantic), so mistakes surface at startup with a clear message.

The camera and watch sections are validated by ``CameraConfig`` and ``WatchConfig``; pipeline options by the
pipelines' own option classes.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pyobs_cloudcover.pipeline.day.pipeline_options import DayPipelineOptions
from pyobs_cloudcover.pipeline.night.pipeline_options import NightPipelineOptions


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(default="localhost", description="Interface to listen on, e.g. 0.0.0.0 for all")
    port: int = Field(default=8080, ge=0, le=65535)
    stale_after: float = Field(
        default=900.0,
        gt=0,
        description="Seconds without a new image after which the image routes show a 'no new image' placeholder",
    )


class LoggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["influx", "memory", "none"]
    url: str = ""
    bucket: str = ""
    org: str = ""
    token: str = ""
    timeout: float = Field(default=10.0, gt=0, description="Seconds per write")

    @model_validator(mode="after")
    def _influx_needs_url(self) -> LoggerConfig:
        if self.type == "influx" and not self.url:
            raise ValueError("measurement_log.logger: type 'influx' needs a url (or use type 'none')")
        return self


class FieldConfig(BaseModel):
    """One field of a measurement: the cloud fraction in an area, or the change since the last image."""

    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "total", "zenith", "change", "sun", "moon", "skymag", "zero_point", "extinction", "limiting_magnitude"
    ]
    name: str
    altitude: float | None = Field(
        default=None, description="zenith (required), extinction, limiting_magnitude: lower altitude bound (deg)"
    )
    radius: float | None = Field(default=None, description="sun/moon: radius around it (deg)")

    @model_validator(mode="after")
    def _needs(self) -> FieldConfig:
        if self.type == "zenith" and self.altitude is None:
            raise ValueError(f"field {self.name!r} of type zenith needs an altitude")
        if self.type in ("sun", "moon") and self.radius is None:
            raise ValueError(f"field {self.name!r} of type {self.type} needs a radius")
        return self


class MeasurementLogConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logger: LoggerConfig = Field(default_factory=lambda: LoggerConfig(type="none"))
    measurements: dict[str, list[FieldConfig]] = Field(default_factory=dict)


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
