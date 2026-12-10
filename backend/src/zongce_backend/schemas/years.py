"""规则版本与学年。"""

from typing import Annotated, Any

from pydantic import StringConstraints

from ..models import YearStatus
from .common import ApiModel, UtcDatetime


class RuleVersionCreate(ApiModel):
    content: dict[str, Any]
    ability_catalog: dict[str, Any] | None = None


class RuleVersionOut(ApiModel):
    id: int
    rule_id: str
    version: str
    title: str
    sha256: str
    has_ability_catalog: bool
    created_at: UtcDatetime


class YearCreate(ApiModel):
    name: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{4}$")]
    rule_version_id: int


class UnassignedStudent(ApiModel):
    username: str
    name: str


class YearClassOut(ApiModel):
    class_name: str | None


class YearClassUpdate(ApiModel):
    class_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class YearStatusUpdate(ApiModel):
    status: YearStatus


class YearOut(ApiModel):
    rule_code: str | None = None
    id: int
    name: str
    rule_version_id: int
    status: YearStatus
    created_at: UtcDatetime
