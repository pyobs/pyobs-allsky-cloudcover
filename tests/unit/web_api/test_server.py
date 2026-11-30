import pytest

from pyobs_cloudcover.web_api.coverage_query_executor import CoverageQueryExecutor
from pyobs_cloudcover.web_api.server import Server


@pytest.mark.asyncio
async def test_server_binds_configured_host(unused_tcp_port: int) -> None:
    # regression: the server always bound to 'localhost', whatever the config said
    import aiohttp

    server = Server(CoverageQueryExecutor(), url="127.0.0.1", port=unused_tcp_port)
    await server.start()
    try:
        assert server._runner is not None
        assert server._runner.addresses[0][:2] == ("127.0.0.1", unused_tcp_port)
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{unused_tcp_port}/status") as response:
                assert response.status == 200
    finally:
        await server.stop()
