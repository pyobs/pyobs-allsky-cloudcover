from typing import Literal

from pydantic import BaseModel, ConfigDict


class StarReverseMatcherOptions(BaseModel):
    """Options of the star detection.

    ``type`` selects the detector: ``aperture`` (aperture photometry with a local background, see
    :class:`ApertureMatcher`) or ``sigma`` (any pixel within ``distance`` of the predicted position brighter than
    mean + ``sigma_threshold`` x std of the window). ``max_background`` (fraction of the saturation level) skips
    stars on too bright a background; ``median_limit`` is the absolute version in ADU (sigma only).
    ``min_sigma`` (aperture only) floors the background noise per pixel, in ADU of the analysed (binned) image; set
    it for 8-bit/JPEG input, where the measured noise is often 0.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["aperture", "sigma"] = "aperture"
    snr: float = 3.0
    search_radius: float = 2.0
    aperture_radius: float = 1.5
    annulus: tuple[float, float] = (4.0, 7.0)
    max_background: float = 0.8
    min_sigma: float = 0.0
    sigma_threshold: float = 3.0
    distance: float = 4.0
    median_limit: float | None = None
    window_size: float = 6.0
