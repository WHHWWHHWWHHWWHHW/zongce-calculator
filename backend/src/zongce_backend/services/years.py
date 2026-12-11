"""学年：创建、状态流转。"""

from sqlalchemy import Select, func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from .. import audit
from ..db import begin_score_snapshot
from ..errors import AppError, ConflictError, NotFoundError
from ..models import (
    AcademicYear,
    CollegeRecord,
    Declaration,
    DeclarationStatus,
    Role,
    ScoreInputIssue,
    ScoreResult,
    User,
    UserRole,
    YearClass,
    YearStatus,
)
from ..models.entities import DeductionRegister
from .rules import get_rule_version

# 允许的状态流转：未开放 → 申报中 ⇄ 审核中 → 已结束
_TRANSITIONS = {
    YearStatus.DRAFT: {YearStatus.OPEN},
    YearStatus.OPEN: {YearStatus.REVIEWING},
    YearStatus.REVIEWING: {YearStatus.OPEN, YearStatus.CLOSED},
    YearStatus.CLOSED: set(),
}


def roster_filter(year: AcademicYear) -> ColumnElement[bool]:
    """当前学年使用在籍学生和已有该学年业务依据的学生，关账后只使用归档名单。"""
    if year.status == YearStatus.CLOSED:
        return YearClass.archived_student.is_(True)
    active = select(User.id).where(
        User.is_active.is_(True), User.role_rows.any(UserRole.role == Role.STUDENT)
    )
    members = active.union_all(
        select(ScoreResult.student_id).where(ScoreResult.year_id == year.id),
        select(CollegeRecord.student_id).where(CollegeRecord.year_id == year.id),
        select(Declaration.student_id).where(
            Declaration.year_id == year.id,
            Declaration.status.in_((DeclarationStatus.SUBMITTED, DeclarationStatus.APPROVED)),
        ),
        select(DeductionRegister.student_id).where(DeductionRegister.year_id == year.id),
        select(ScoreInputIssue.student_id).where(
            ScoreInputIssue.year_id == year.id,
            ScoreInputIssue.student_id.is_not(None),
            ScoreInputIssue.resolved.is_(False),
        ),
    )
    return YearClass.user_id.in_(members)


def year_students(year: AcademicYear) -> Select[User]:
    return (
        select(User)
        .join(YearClass, (YearClass.user_id == User.id) & (YearClass.year_id == year.id))
        .where(roster_filter(year))
    )


def create_year(db: Session, actor: User, name: str, rule_version_id: int) -> AcademicYear:
    get_rule_version(db, rule_version_id)
    if db.scalar(select(AcademicYear).where(AcademicYear.name == name)) is not None:
        raise ConflictError(f"学年 {name} 已存在")
    year = AcademicYear(name=name, rule_version_id=rule_version_id, status=YearStatus.DRAFT)
    db.add(year)
    db.flush()
    audit.record(
        db, actor=actor, action="year.created", entity_type="academic_year", entity_id=year.id,
        after=f"{name} rule_version={rule_version_id}",
    )  # fmt: skip
    db.commit()
    db.expire_all()  # 新学年的名册也适用于此会话先前加载的账号
    return year


def get_year(db: Session, year_id: int, *, for_write: bool = False) -> AcademicYear:
    if for_write:
        begin_score_snapshot(db, write=True)
        year = db.scalar(
            select(AcademicYear)
            .where(AcademicYear.id == year_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    else:
        year = db.get(AcademicYear, year_id)
    if year is None:
        raise NotFoundError("学年不存在")
    return year


def unassigned_students(year: AcademicYear) -> Select[str, str]:
    return (
        year_students(year)
        .with_only_columns(User.username, User.name)
        .where(func.coalesce(func.trim(YearClass.class_name), "") == "")
    )


def roster_entry(db: Session, year_id: int, username: str, *, lock: bool = False) -> YearClass:
    query = (
        select(YearClass)
        .join(User, User.id == YearClass.user_id)
        .where(YearClass.year_id == year_id, User.username == username)
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFoundError("该账号不在本学年名册中")
    return row


def update_class(
    db: Session, actor: User, year_id: int, username: str, name: str, reason: str
) -> YearClass:
    begin_score_snapshot(db, write=True)
    row = roster_entry(db, year_id, username, lock=True)
    if row.class_name != name:
        audit.record(
            db,
            actor=actor,
            action="year.class_updated",
            entity_type="user",
            entity_id=row.user_id,
            field=f"year.{year_id}.class_name",
            before=row.class_name,
            after=name,
            reason=reason,
        )
        row.class_name = name
    db.commit()
    return row


def list_years(db: Session) -> list[AcademicYear]:
    return list(db.scalars(select(AcademicYear).order_by(AcademicYear.name.desc())))


def set_status(db: Session, actor: User, year_id: int, status: YearStatus) -> AcademicYear:
    begin_score_snapshot(db, write=True)
    year = db.scalar(select(AcademicYear).where(AcademicYear.id == year_id).with_for_update())
    if year is None:
        raise NotFoundError("学年不存在")
    if status not in _TRANSITIONS[year.status]:
        raise AppError(f"学年状态不能从 {year.status.value} 变为 {status.value}")
    previous = year.status
    if status == YearStatus.CLOSED:
        _close_year(db, year)
    audit.record(
        db, actor=actor, action="year.status_changed", entity_type="academic_year",
        entity_id=year.id, field="status", before=previous.value, after=status.value,
    )  # fmt: skip
    year.status = status
    db.commit()
    return year


def _close_year(db: Session, year: AcademicYear) -> None:
    from .readiness import check  # 核算检查也使用学年服务。

    # 先冻结本次检查的名单，发现缺项时连同归档标志一起回滚。
    with db.begin_nested():
        db.execute(
            update(YearClass)
            .where(
                YearClass.year_id == year.id,
                roster_filter(year),
            )
            .values(archived_student=True)
            .execution_options(synchronize_session=False)
        )
        year.status = YearStatus.CLOSED
        issues = check(db, year, show_unmatched=True, closing=True)
        if issues:
            raise ConflictError(
                "本学年仍有未处理事项，请补齐后再关闭学年",
                details=[row.model_dump() for row in issues],
            )


def require_not_closed(year: AcademicYear) -> None:
    if year.status == YearStatus.CLOSED:
        raise AppError("该学年已结束，不能再修改")
