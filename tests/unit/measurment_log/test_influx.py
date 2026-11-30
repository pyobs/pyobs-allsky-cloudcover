import datetime
from unittest.mock import Mock

import pytest

influxdb_client = pytest.importorskip("influxdb_client")

from pyobs_cloudcover.measurement_log.logger_strategies.influx import Influx  # noqa: E402


def test_call() -> None:
    influxdb_client.client.write_api.WriteApi.write = Mock()

    obs_time = datetime.datetime(2020, 1, 1, 0, 0, 0)
    fields = {"total": 0.5, "zenith": 0.25, "extinction": None}

    Influx("", "bucket", "org", "token")(fields, obs_time)

    kwargs = influxdb_client.client.write_api.WriteApi.write.call_args_list[0].kwargs
    assert kwargs["bucket"] == "bucket"
    assert kwargs["org"] == "org"

    data: influxdb_client.Point = kwargs["record"]
    assert data._time == obs_time
    assert data._name == "cloudcover"
    # fields without a value are not written
    assert data._fields == {"total": 0.5, "zenith": 0.25}


def test_measurement_name() -> None:
    influxdb_client.client.write_api.WriteApi.write = Mock()
    Influx("", "bucket", "org", "token", measurement="sky")({"total": 0.0}, datetime.datetime(2020, 1, 1))
    assert influxdb_client.client.write_api.WriteApi.write.call_args.kwargs["record"]._name == "sky"
