from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo


class CoverageQueryExecutor:
    """Holds the latest result for the HTTP server and for ``ICloudCover`` queries."""

    def __init__(self) -> None:
        self._measurement: CloudCoverageInfo | None = None

    def set_measurement(self, measurement: CloudCoverageInfo) -> None:
        self._measurement = measurement

    @property
    def measurement(self) -> CloudCoverageInfo | None:
        return self._measurement

    def get_obs_time(self) -> float | None:
        """Observation time of the latest result as Unix timestamp."""
        return None if self._measurement is None else self._measurement.obs_time.timestamp()
