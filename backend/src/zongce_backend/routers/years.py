"""规则版本与学年。"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog import AbilityCatalog
from ..deps import AdminUser, CurrentUser, DbSession, get_db
from ..models import RuleVersion, User
from ..schemas.years import (
    RuleVersionCreate,
    RuleVersionOut,
    UnassignedStudent,
    YearClassOut,
    YearClassUpdate,
    YearCreate,
    YearOut,
    YearStatusUpdate,
)
from ..services import rules as rule_service
from ..services import years as service
from ..services.events import DOCUMENT

router = APIRouter(tags=["规则与学年"])


def _rule_out(version: RuleVersion) -> RuleVersionOut:
    return RuleVersionOut(
        id=version.id,
        rule_id=version.rule_id,
        version=version.version,
        title=version.title,
        sha256=version.sha256,
        has_ability_catalog=version.ability_catalog is not None,
        created_at=version.created_at,
    )


@router.get("/rules", response_model=list[RuleVersionOut], summary="规则版本列表")
def list_rules(_: CurrentUser, db: DbSession) -> list[RuleVersionOut]:
    return [_rule_out(v) for v in db.scalars(select(RuleVersion).order_by(RuleVersion.id))]


@router.post("/rules", response_model=RuleVersionOut, status_code=201, summary="导入规则版本")
def create_rules(body: RuleVersionCreate, admin: AdminUser, db: DbSession) -> RuleVersionOut:
    return _rule_out(
        rule_service.create_rule_version(db, admin, body.content, body.ability_catalog)
    )


@router.get("/rules/{version_id}/content", summary="规则版本原文（规则 JSON 与能力分目录）")
def rule_content(version_id: int, _: CurrentUser, db: DbSession) -> dict[str, Any]:
    version = rule_service.get_rule_version(db, version_id)
    return {"rules": version.content, "ability_catalog": version.ability_catalog}


@router.get("/years", response_model=list[YearOut], summary="学年列表")
def list_years(_: CurrentUser, db: DbSession) -> list[YearOut]:
    return [YearOut.model_validate(y) for y in service.list_years(db)]


@router.post("/years", response_model=YearOut, status_code=201, summary="新建学年")
def create_year(body: YearCreate, admin: AdminUser, db: DbSession) -> YearOut:
    return YearOut.model_validate(service.create_year(db, admin, body.name, body.rule_version_id))


@router.get("/years/{year_id}/unassigned-students", summary="核对全学年未归班学生")
def unassigned_students(year_id: int, _: AdminUser, db: DbSession) -> list[UnassignedStudent]:
    roster = service.unassigned_students(service.get_year(db, year_id)).order_by(User.username)
    return [
        UnassignedStudent(username=username, name=name) for username, name in db.execute(roster)
    ]


@router.get(
    "/years/{year_id}/classes/{username}",
    response_model=YearClassOut,
    summary="查看学年综测归属班级",
)
def get_class(year_id: int, username: str, _: AdminUser, db: DbSession) -> YearClassOut:
    return YearClassOut(class_name=service.roster_entry(db, year_id, username).class_name)


@router.put(
    "/years/{year_id}/classes/{username}",
    response_model=YearClassOut,
    summary="核定学年综测归属班级",
)
def update_class(
    year_id: int, username: str, body: YearClassUpdate, admin: AdminUser, db: DbSession
) -> YearClassOut:
    row = service.update_class(db, admin, year_id, username, body.class_name, body.reason)
    return YearClassOut(class_name=row.class_name)


@router.patch(
    "/years/{year_id}/status",
    response_model=YearOut,
    summary="学年状态流转",
    responses={
        409: {"description": "无法关账。error.details 按学生或未匹配原表行列出 ReadinessRow 缺项。"}
    },
)
def set_status(
    year_id: int,
    body: YearStatusUpdate,
    admin: AdminUser,
    db: Annotated[Session, Depends(get_db, use_cache=False)],
) -> YearOut:
    # 独立事务先锁定学年，再读取核算资料，避免沿用鉴权时的 MySQL 读快照。
    return YearOut.model_validate(service.set_status(db, admin, year_id, body.status))


@router.get(
    "/years/{year_id}/catalog", response_model=AbilityCatalog, summary="该学年的能力分申报目录"
)
def year_catalog(year_id: int, _: CurrentUser, db: DbSession) -> AbilityCatalog:
    year = service.get_year(db, year_id)
    catalog = rule_service.catalog_of(year.rule_version)
    if year.rule_version.rule_id != DOCUMENT:
        return catalog
    notes = {
        "public_service_extra": "只填写本学年基础 10 次以外的公益劳动次数，累计最高计入 5 分。",
        "elective_course": "请按教务学年通选课学分加权平均分选择档次，每学年申报一次。",
        "campus_participation": "未获奖活动按项目分别申报，每项 0.2 分，学年累计最多计入 1 分。",
    }
    items = [
        item.model_copy(update={"notes": notes[item.code]}) if item.code in notes else item
        for item in catalog.items
    ]
    return catalog.model_copy(update={"items": items})
