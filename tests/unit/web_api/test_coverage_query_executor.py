import datetime

from pyobs_cloudcover.cloud_coverage_info import CloudCoverageInfo
from pyobs_cloudcover.sky_query import SkyGrid, SkyPixelQuery
from pyobs_cloudcover.web_api.coverage_query_executor import CoverageQueryExecutor


def test_no_measurement_yet() -> None:
    executor = CoverageQueryExecutor()
    assert executor.measurement is None
    assert executor.get_obs_time() is None


def test_obs_time_is_unix_time_of_the_utc_timestamp() -> None:
    # obs times are aware UTC datetimes now; a naive one was turned into Unix time using the server's local zone
    executor = CoverageQueryExecutor()
    obs_time = datetime.datetime(2024, 3, 9, 1, 48, 48, tzinfo=datetime.UTC)
    info = CloudCoverageInfo(SkyPixelQuery(SkyGrid([0], [0]), [1.0]), None, obs_time)
    executor.set_measurement(info)
    assert executor.measurement is info
    assert executor.get_obs_time() == 1709948928.0
