import datetime

from influxdb_client.client.influxdb_client import InfluxDBClient
from influxdb_client.client.write.point import Point
from influxdb_client.client.write_api import SYNCHRONOUS

from pyobs_cloudcover.measurement_log.logger_strategies.measurement_log import LoggerStrategy


class Influx(LoggerStrategy):
    def __init__(
        self, url: str, bucket: str, org: str, token: str, timeout: float = 10.0, measurement: str = "cloudcover"
    ) -> None:
        """``timeout`` in seconds for each write; ``measurement`` is the name of the InfluxDB measurement."""
        self._client = InfluxDBClient(url=url, token=token, org=org, timeout=int(timeout * 1000))
        self._bucket = bucket
        self._org = org
        self._measurement = measurement

    def __call__(self, fields: dict[str, float | None], obs_time: datetime.datetime) -> None:
        point = Point(self._measurement)
        point.time(obs_time)
        for name, value in fields.items():
            if value is not None:
                point.field(name, float(value))

        with self._client.write_api(write_options=SYNCHRONOUS) as write_api:
            write_api.write(bucket=self._bucket, org=self._org, record=point)
