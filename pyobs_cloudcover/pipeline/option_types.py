from typing import Annotated, Any

from pydantic import BeforeValidator


def _loose_int(value: Any) -> Any:
    # YAML 1.1 reads numbers like 1e5 (no '.' or exponent sign) as strings
    if isinstance(value, str):
        return int(float(value))
    return value


LooseInt = Annotated[int, BeforeValidator(_loose_int)]
