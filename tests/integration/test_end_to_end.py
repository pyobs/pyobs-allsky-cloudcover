"""End to end: simulated images, announced by a camera module -> the real module (pyobs, local comm) -> measurement
log."""

import asyncio
import datetime
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from PIL import Image as PILImage
from pyobs.events import NewBitmapEvent, NewImageEvent
from pyobs.modules import Module
from pyobs.utils.time import Time

from pyobs_cloudcover.application import Application
from pyobs_cloudcover.simulation import CloudLayer, GroundTruth, Simulator, get_preset
from tests.memory_publisher import MemoryPublisher

ROOT = Path(__file__).parents[2]
NIGHT = datetime.datetime(2026, 3, 20, 22, 0, tzinfo=datetime.UTC)
SCALE = 1.0


def vfs_config(images: Path) -> dict[str, Any]:
    return {
        "class": "pyobs.vfs.VirtualFileSystem",
        "roots": {"cam": {"class": "pyobs.vfs.LocalFile", "root": str(images)}},
    }


def module_config(preset: str, images: Path, name: str, sender: str) -> dict[str, Any]:
    """The preset's example config, listening to ``sender``, with a VFS root ``/cam`` at ``images``, an publisher
    (passed by the test) and a local comm."""
    config = yaml.safe_load((ROOT / "examples" / f"{preset}.yaml").read_text())
    config.pop("class")
    config["image_sender"] = sender
    config["vfs"] = vfs_config(images)
    config["camera"]["world_model"] = Simulator(get_preset(preset, SCALE)).world_model.to_config()
    # learn the zero point (the first frame is overcast, so the limiting magnitude decides until a clear one)
    config["pipelines"]["night"]["options"].pop("photometry", None)
    config.pop("publisher", None)  # tests pass a MemoryPublisher
    config["comm"] = {"class": "pyobs.comm.local.LocalComm", "name": name}
    return config


def camera_module(images: Path, name: str) -> Module:
    """Stands in for the ImageWatcherCamera: sends NewImageEvents for files in the same VFS root."""
    return Module(comm={"class": "pyobs.comm.local.LocalComm", "name": name}, vfs=vfs_config(images))


async def publish(camera: Module, path: Path) -> None:
    await camera.comm.send_event(NewImageEvent(f"/cam/{path.name}"))


async def wait_for_points(log: MemoryPublisher, count: int, timeout: float = 30) -> None:
    for _ in range(int(timeout / 0.1)):
        if len(log.points) >= count:
            return
        await asyncio.sleep(0.1)
    raise TimeoutError(f"{len(log.points)} of {count} measurements after {timeout} s")


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["zwo-asi224mc", "zwo-asi178mm"])
async def test_new_images_to_publisher_and_query(preset: str, tmp_path: Path) -> None:
    images = tmp_path / "images"
    images.mkdir()
    log = MemoryPublisher()
    app = Application(**module_config(preset, images, f"cloudcover-{preset}", f"camera-{preset}"), publisher=log)
    camera = camera_module(images, f"camera-{preset}")
    await app.open()
    await camera.open()
    try:
        # first an overcast frame, then a clear one 10 minutes later; the simulator acts as the camera
        for minutes, cover in ((0, 1.0), (10, 0.0)):
            sim = Simulator(get_preset(preset, SCALE), clouds=[CloudLayer(cover=cover, seed=5)], seed=5)
            frame = sim.render(NIGHT + datetime.timedelta(minutes=minutes))
            await publish(camera, frame.write(images))
            await wait_for_points(log, 1 if cover == 1.0 else 2)

        (t1, overcast), (t2, clear) = log.points
        assert t1 == NIGHT and t2 == NIGHT + datetime.timedelta(minutes=10)
        assert overcast["total"] > 0.7
        assert clear["total"] < 0.3

        # the module answers for the latest (clear) frame
        assert app._measurement is not None and app._measurement.obs_time == t2
        cover = await app.get_cloud_cover(90, 0, 60)
        assert cover is not None and cover < 0.3
        assert await app.get_cloud_cover(60, 200) in (0.0, 1.0, None)
        state = app._measurement
        assert state is not None and state.pipeline == "night"
        assert state.value_query is not None and 3 < state.value_query.query_radius(1.5707963, 0.0, 0.5) < 8
        status = app._status.to_dict()
        assert status["frames"]["analysed"] == 2 and status["frames"]["failed"] == 0
        assert status["pipeline"] == "night" and status["last_obs_time"] == t2.isoformat()
    finally:
        await camera.close()
        await app.close()


@pytest.mark.asyncio
async def test_events_from_other_modules_are_ignored(tmp_path: Path) -> None:
    images = tmp_path / "images"
    images.mkdir()
    app = Application(**module_config("zwo-asi224mc", images, "cloudcover-other", "camera-a"))
    other = camera_module(images, "camera-b")
    await app.open()
    await other.open()
    try:
        sim = Simulator(get_preset("zwo-asi224mc", SCALE), clouds=[CloudLayer(cover=1.0, seed=5)], seed=5)
        await publish(other, sim.render(NIGHT).write(images))
        await asyncio.sleep(1.0)
        assert app._status.received == 0
    finally:
        await other.close()
        await app.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_influxdb(tmp_path: Path) -> None:
    """Optional: writes to a real InfluxDB 2 in Docker (pytest -m integration; needs testcontainers)."""
    influx_module = pytest.importorskip("testcontainers.influxdb2")
    token, org, bucket = "token", "pyobs", "allsky"
    with influx_module.InfluxDb2Container(
        init_mode="setup", admin_token=token, org_name=org, bucket=bucket, username="test", password="5_B2D_Y-Y7hL"
    ) as influx:
        images = tmp_path / "images"
        images.mkdir()
        config = module_config("zwo-asi224mc", images, "cloudcover-influx", "camera-influx")
        config["publisher"] = {
            "class": "pyobs.utils.publisher.BufferedPublisher",
            "publisher": {
                "class": "pyobs.utils.publisher.InfluxPublisher",
                "url": influx.get_url(),
                "org": org,
                "bucket": bucket,
                "token": token,
                "measurement": "cloudcover",
            },
        }
        app = Application(**config)
        camera = camera_module(images, "camera-influx")
        await app.open()
        await camera.open()
        try:
            sim = Simulator(get_preset("zwo-asi224mc", SCALE), clouds=[CloudLayer(cover=1.0, seed=5)], seed=5)
            await publish(camera, sim.render(NIGHT).write(images))
            client, _ = influx.get_client(token=token, org_name=org)
            for _ in range(300):
                tables = client.query_api().query(
                    f'from(bucket:"{bucket}") |> range(start: 2026-01-01T00:00:00Z)', org=org
                )
                if tables:
                    break
                await asyncio.sleep(0.1)
            values = {r.get_measurement() + "/" + r.get_field(): r.get_value() for t in tables for r in t.records}
            assert values["cloudcover/total"] > 0.7
        finally:
            await camera.close()
            await app.close()


@pytest.mark.asyncio
async def test_bitmap_with_obs_time_from_event(tmp_path: Path) -> None:
    """A PNG announced with NewBitmapEvent: decoded from the VFS, timed by the event, not by the file name."""
    images = tmp_path / "images"
    images.mkdir()
    log = MemoryPublisher()
    app = Application(**module_config("budget-8bit", images, "cloudcover-bitmap", "camera-bitmap"), publisher=log)
    camera = camera_module(images, "camera-bitmap")
    await app.open()
    await camera.open()
    try:
        sim = Simulator(get_preset("budget-8bit", SCALE), clouds=[CloudLayer(cover=1.0, seed=5)], seed=5)
        frame = sim.render(NIGHT)
        assert frame.raw.dtype == np.uint8
        # lossless 8-bit mosaic; a name the configured filename_format doesn't match, so only the event can time it
        PILImage.fromarray(frame.raw).save(images / "frame.png")
        await camera.comm.send_event(NewBitmapEvent("/cam/frame.png", obs_time=Time(NIGHT)))
        await wait_for_points(log, 1)

        ((t, values),) = log.points
        assert t == NIGHT
        assert values["total"] > 0.7
        status = app._status.to_dict()
        assert status["frames"]["analysed"] == 1 and status["frames"]["failed"] == 0
    finally:
        await camera.close()
        await app.close()


def test_truth_sidecars_are_not_mistaken_for_images(tmp_path: Path) -> None:
    sim = Simulator(get_preset("zwo-asi224mc", 0.1))
    path = sim.render(NIGHT).write(tmp_path)
    assert GroundTruth.path_for(path).exists()
    shutil.copy(path, tmp_path / "copy.fits")
    assert sorted(p.name for p in tmp_path.glob("ccd1_*.fits")) == [path.name]
