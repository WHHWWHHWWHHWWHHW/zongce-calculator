"""逐项核定的附减分。"""

from typing import Annotated

from pydantic import Field, StringConstraints

from .common import ApiModel, NonNegativeDecimalStr, Reason

EventKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class DeductionEntry(ApiModel):
    incident: EventKey
    kind: str = Field(max_length=32)
    source: Source
    points: NonNegativeDecimalStr | None = None


class DeductionRegister(ApiModel):
    revision: int = Field(ge=0)
    entries: list[DeductionEntry] = Field(max_length=200)


class DeductionUpdate(DeductionRegister):
    reason: Reason
