from pydantic import BaseModel, ConfigDict, Field


class CatalogFilterOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alt: float = 20.0
    v_mag: float = 7.5
    distance: float = 0.0


class CatalogConstructorOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filepath: str = ""
    filter: CatalogFilterOptions = Field(default_factory=CatalogFilterOptions)
