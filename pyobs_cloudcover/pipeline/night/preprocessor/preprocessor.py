import numpy as np
import numpy.typing as npt

from pyobs_cloudcover.camera.profile import Frame
from pyobs_cloudcover.pipeline.night.preprocessor.image_binner import ImageBinner


class Preprocessor:
    """Turns a frame into the binned luminance image the night pipeline works on.

    Bayer mosaics are binned into (at least) 2x2 superpixels, so ``bin_size`` must be even for them; RGB
    images are averaged over the colour planes first.
    """

    def __init__(self, bin_size: int = 2) -> None:
        self._bin_size = bin_size
        self._binner = ImageBinner(bin_size)

    @property
    def bin_size(self) -> int:
        return self._bin_size

    def __call__(self, frame: Frame) -> npt.NDArray[np.float64]:
        data = np.asarray(frame.data, dtype=np.float64)
        if data.ndim == 3:
            data = data.mean(axis=2)
        elif frame.bayer is not None and self._bin_size % 2:
            raise ValueError(f"bin_size must be even for Bayer images (got {self._bin_size})")
        return self._binner(data)
