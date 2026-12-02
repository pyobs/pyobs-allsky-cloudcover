from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@dataclass
class ModuleStatus:
    """What the module has been doing, for the /status route."""

    started: datetime.datetime = field(default_factory=_utcnow)
    received: int = 0
    analysed: int = 0
    skipped: int = 0  # a newer image arrived before analysis started
    without_result: int = 0  # no pipeline for the sun altitude, or the pipeline couldn't analyse the image
    failed: int = 0
    last_file: str = ""
    last_obs_time: datetime.datetime | None = None
    last_result_at: datetime.datetime | None = None
    last_pipeline: str = ""
    last_reason: str = ""  # why the last image gave no result
    last_error: str = ""
    last_error_at: datetime.datetime | None = None
    last_received_at: datetime.datetime | None = None
    consecutive_failures: int = 0  # reset by any analysis that didn't raise, with or without result

    def health_errors(
        self, error_after_failures: int, stale_after: float | None, now: datetime.datetime | None = None
    ) -> list[str]:
        """Reasons the module should be in ERROR state, empty if it's healthy. A missing result (no pipeline
        for the sun altitude, too few stars, ...) is expected and never counts."""
        now = now or _utcnow()
        errors = []
        if self.consecutive_failures >= error_after_failures:
            errors.append(f"{self.consecutive_failures} consecutive frames failed, last: {self.last_error}")
        if stale_after is not None:
            since = self.last_received_at or self.started
            if (now - since).total_seconds() > stale_after:
                errors.append(f"No new image for more than {stale_after:g} s")
        return errors

    def to_dict(self, now: datetime.datetime | None = None) -> dict[str, Any]:
        now = now or _utcnow()

        def iso(t: datetime.datetime | None) -> str | None:
            return t.isoformat() if t else None

        return {
            "started": iso(self.started),
            "uptime": (now - self.started).total_seconds(),
            "frames": {
                "received": self.received,
                "analysed": self.analysed,
                "skipped": self.skipped,
                "without_result": self.without_result,
                "failed": self.failed,
                "consecutive_failures": self.consecutive_failures,
            },
            "last_received_at": iso(self.last_received_at),
            "last_file": self.last_file,
            "last_obs_time": iso(self.last_obs_time),
            # age of the result the API currently serves
            "result_age": (now - self.last_obs_time).total_seconds() if self.last_obs_time else None,
            "last_result_at": iso(self.last_result_at),
            "pipeline": self.last_pipeline,
            "reason": self.last_reason,
            "last_error": self.last_error,
            "last_error_at": iso(self.last_error_at),
        }
