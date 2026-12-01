"""The shipped example config builds a working module."""

from pathlib import Path
from typing import Any

import yaml

from pyobs_cloudcover.application import Application
from pyobs_cloudcover.measurement_log.logger_strategies.memory import MemoryLog

ROOT = Path(__file__).parents[2]


def build(config: dict[str, Any]) -> Application:
    config = dict(config)
    config.pop("class")
    config["measurement_log"]["logger"] = {"type": "memory"}
    location = config.pop("location", {"longitude": 0.0, "latitude": 0.0, "elevation": 0.0})
    return Application(**config, location=location)


def test_example_config(tmp_path: Path) -> None:
    config = yaml.safe_load((ROOT / "example.yaml").read_text())
    app = build(config)
    assert isinstance(app._measurement_log.strategy, MemoryLog)
    assert app._image_sender == "allskycam"


def test_config_errors_are_clear(tmp_path: Path) -> None:
    import pytest
    from pydantic import ValidationError

    config = yaml.safe_load((ROOT / "example.yaml").read_text())
    config["measurement_log"]["logger"] = {"type": "memory"}

    def broken(**changes: Any) -> dict[str, Any]:
        c = yaml.safe_load(yaml.safe_dump(config))
        for path, value in changes.items():
            node = c
            *parents, leaf = path.split(".")
            for key in parents:
                node = node[key]
            node[leaf] = value
        return c

    cases = {
        "measurement_log.logger": {"type": "mongodb"},
        "measurement_log.measurements": {"m": [{"type": "total", "name": "total"}]},  # field evaluators are gone
        "measurement_log.logger.measurement": "",
        "pipelines": {"dusk": {}},
        "camera.bayer": "RGBW",
        "image_sender": "",
        "watch": {"path": str(tmp_path)},  # removed in 2.0, use an ImageWatcherCamera
    }
    for path, value in cases.items():
        c = broken(**{path: value})
        c.pop("class")
        location = c.pop("location")
        with pytest.raises((ValidationError, ValueError)):
            Application(**c, location=location)

    c = broken(watch={"path": str(tmp_path)})
    c.pop("class")
    with pytest.raises(ValueError, match="ImageWatcherCamera"):
        Application(**c)


def test_numbers_yaml_reads_as_strings() -> None:
    # regression: the 1.x example's 'median_limit: 8e3' is a string to YAML 1.1 and broke the detector
    from pyobs_cloudcover.pipeline.night.pipeline_options import NightPipelineOptions

    assert yaml.safe_load("x: 8e3")["x"] == "8e3"
    options = NightPipelineOptions.model_validate(
        yaml.safe_load(
            "bin_size: 2\n"
            "detector: {type: sigma, median_limit: 8e3, sigma_threshold: 3e0}\n"
            "altaz_grid: {point_number: 1e5, limiting_altitude: 30}\n"
            "cloud_map: {threshold: 5.5}\n"
        )
    )
    assert options.detector.median_limit == 8000.0
    assert options.altaz_grid.point_number == 100000
