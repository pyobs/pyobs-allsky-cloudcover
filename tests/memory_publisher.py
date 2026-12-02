"""A publisher that keeps the points in memory, for tests."""

from typing import Any

from pyobs.utils.publisher import Publisher


class MemoryPublisher(Publisher):
    """Records ``(time, fields)`` per call."""

    def __init__(self, **kwargs: Any) -> None:
        Publisher.__init__(self, **kwargs)
        self.points: list[tuple[Any, dict[str, Any]]] = []

    async def __call__(self, **kwargs: Any) -> None:
        time = kwargs.pop("time", None)
        self.points.append((time, kwargs))


class FailingPublisher(Publisher):
    """Raises on every call, like an unbuffered publisher with the database down."""

    def __init__(self, **kwargs: Any) -> None:
        Publisher.__init__(self, **kwargs)
        self.calls = 0

    async def __call__(self, **kwargs: Any) -> None:
        self.calls += 1
        raise ConnectionError("down")
