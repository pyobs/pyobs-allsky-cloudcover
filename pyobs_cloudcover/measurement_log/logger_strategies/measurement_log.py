import abc
import datetime


class LoggerStrategy(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    def __call__(self, fields: dict[str, float | None], obs_time: datetime.datetime) -> None:
        """Write one point: the fields of ``CloudCoverState`` that are numbers, at the time of the image."""
