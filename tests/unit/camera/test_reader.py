import gzip
import io
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from PIL import Image as PILImage

from pyobs_cloudcover.camera.reader import decode_image, read_image

DATA16 = (np.arange(48 * 64).reshape(48, 64) % 4096).astype(np.uint16)
DATA8 = (DATA16 // 16).astype(np.uint8)
RGB8 = np.stack([DATA8, DATA8[::-1], DATA8[:, ::-1]], axis=-1)


def _write(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix == ".fits":
        fits.PrimaryHDU(DATA16, header=fits.Header({"DATE-OBS": "2026-03-20T22:00:00"})).writeto(path)
    elif suffix == ".png":
        PILImage.fromarray(DATA16).save(path)
    elif suffix == ".tif":
        PILImage.fromarray(RGB8).save(path)
    else:
        PILImage.fromarray(RGB8).save(path, quality=95)


@pytest.mark.parametrize("name", ["img.fits", "img.png", "img.tif", "img.jpg", "IMG.JPEG"])
def test_decode_image_matches_read_image(name: str, tmp_path: Path) -> None:
    path = tmp_path / name
    _write(path)

    from_file = read_image(path)
    from_bytes = decode_image(path.read_bytes(), f"/cam/2026/{name}", 123.0)

    np.testing.assert_array_equal(from_bytes.data, from_file.data)
    assert from_bytes.format == from_file.format
    assert from_bytes.bit_depth == from_file.bit_depth
    assert from_bytes.header == from_file.header
    assert from_bytes.path == f"/cam/2026/{name}"
    assert from_bytes.mtime == 123.0
    assert from_bytes.obs_time is None
    assert from_file.path == str(path)
    assert from_file.mtime == path.stat().st_mtime


def test_decode_fits_gz(tmp_path: Path) -> None:
    buf = io.BytesIO()
    fits.PrimaryHDU(DATA16).writeto(buf)
    path = tmp_path / "img.fits.gz"
    path.write_bytes(gzip.compress(buf.getvalue()))
    np.testing.assert_array_equal(decode_image(path.read_bytes(), path.name).data, DATA16)
    np.testing.assert_array_equal(read_image(path).data, DATA16)


def test_decode_unsupported_suffix() -> None:
    with pytest.raises(ValueError, match="Unsupported image format: img.bmp"):
        decode_image(b"BM", "/cam/img.bmp")
