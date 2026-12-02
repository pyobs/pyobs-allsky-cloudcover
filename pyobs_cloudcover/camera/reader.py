"""Reading image files written by capture software."""

from __future__ import annotations

import datetime
import gzip
import io
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from astropy.io import fits

log = logging.getLogger(__name__)

FITS_SUFFIXES = (".fits", ".fit", ".fts", ".fits.gz", ".fits.fz", ".fz")
PIL_SUFFIXES = (".png", ".tif", ".tiff", ".jpg", ".jpeg")
RAW_SUFFIXES = (".dng",)

_warned_lossy: set[str] = set()


@dataclass
class RawImage:
    """Image data as stored in the file: (H, W) mono or Bayer mosaic, or (H, W, 3) RGB."""

    data: npt.NDArray[Any]
    header: dict[str, Any] = field(default_factory=dict)
    path: str = ""
    mtime: float | None = None
    format: str = "fits"
    bit_depth: int | None = None  # what the file format says, if anything
    obs_time: datetime.datetime | None = None  # aware UTC, if the source knows it better than the file (an event)

    @property
    def is_rgb(self) -> bool:
        return self.data.ndim == 3


def read_image(path: str | os.PathLike[str]) -> RawImage:
    """Read FITS (mono, raw Bayer or 3-plane RGB), PNG/TIFF/JPEG (8 or 16 bit) or, with ``rawpy``, DNG."""
    path = Path(path)
    return decode_image(path.read_bytes(), str(path), path.stat().st_mtime)


def decode_image(data: bytes, name: str, mtime: float | None = None) -> RawImage:
    """Decode an image file's content, like :func:`read_image`, e.g. for bytes read from the pyobs VFS.

    Args:
        data: File content.
        name: File name or path, its suffix gives the format.
        mtime: Modification time of the file, if known.
    """
    base = name.rsplit("/", 1)[-1]
    lower = base.lower()
    if lower.endswith(FITS_SUFFIXES):
        image = _read_fits(data, base)
    elif lower.endswith(PIL_SUFFIXES):
        image = _read_pil(data, base)
    elif lower.endswith(RAW_SUFFIXES):
        image = _read_dng(data, base)
    else:
        raise ValueError(f"Unsupported image format: {base}")
    image.path, image.mtime = name, mtime
    return image


def from_fits_hdu(data: npt.NDArray[Any], header: Any) -> RawImage:
    """Wrap FITS data + header (e.g. from a pyobs Image) like :func:`read_image` would."""
    data = np.asarray(data)
    if data.ndim == 3:
        if data.shape[0] == 3:
            data = np.moveaxis(data, 0, -1)
        elif data.shape[-1] != 3:
            raise ValueError(f"Can't interpret a FITS cube of shape {data.shape} as an image")
    elif data.ndim != 2:
        raise ValueError(f"Can't interpret FITS data of shape {data.shape} as an image")
    bitpix = int(header.get("BITPIX", 0)) if header is not None else 0
    return RawImage(data=data, header=dict(header or {}), format="fits",
                    bit_depth={8: 8, 16: 16}.get(bitpix))


def _read_fits(data: bytes, name: str) -> RawImage:
    # astropy only decompresses gzip itself when given a file name, not a file object
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    with fits.open(io.BytesIO(data), memmap=False) as hdul:
        for hdu in hdul:
            if hdu.data is not None and hdu.data.ndim >= 2:
                header = fits.Header(hdul[0].header)
                if hdu is not hdul[0]:
                    header.update(hdu.header)
                return from_fits_hdu(np.array(hdu.data), header)
    raise ValueError(f"No image data in {name}")


def _suffix(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def _warn_lossy(name: str, reason: str) -> None:
    key = f"{_suffix(name)}:{reason}"
    if key not in _warned_lossy:
        _warned_lossy.add(key)
        log.warning(
            "%s is %s. Stretched or compressed images lose the faint stars the night pipeline relies on; "
            "use raw FITS (or 16-bit PNG/TIFF) where the capture software allows it.", name, reason
        )


def _read_pil(data: bytes, name: str) -> RawImage:
    from PIL import Image as PILImage

    with PILImage.open(io.BytesIO(data)) as im:
        mode = str(im.mode)
        if mode in ("I;16", "I;16B", "I;16L", "I"):
            pixels = np.asarray(im, dtype=np.uint16 if mode.startswith("I;16") else np.int32)
            bits = 16
        elif mode in ("RGB", "L"):
            pixels = np.asarray(im)
            bits = 8
        else:
            pixels = np.asarray(im.convert("RGB"))
            bits = 8
        info = {str(k).upper(): v for k, v in im.info.items() if isinstance(v, (str, int, float))}
    if _suffix(name) in (".jpg", ".jpeg"):
        _warn_lossy(name, "a JPEG (lossy, usually stretched)")
    elif bits == 8:
        _warn_lossy(name, "8-bit")
    return RawImage(data=pixels, header=info, format=_suffix(name).lstrip("."), bit_depth=bits)


def _read_dng(data: bytes, name: str) -> RawImage:
    try:
        import rawpy
    except ImportError:
        raise ValueError(f"Reading {name} needs the optional 'rawpy' package") from None
    with rawpy.imread(io.BytesIO(data)) as raw:
        pixels = np.array(raw.raw_image_visible, dtype=np.uint16)
        pattern = "".join(raw.color_desc.decode()[i] for i in raw.raw_pattern.ravel())
    header = {"BAYERPAT": pattern} if set(pattern) <= set("RGB") and len(pattern) == 4 else {}
    return RawImage(data=pixels, header=header, format="dng", bit_depth=None)
