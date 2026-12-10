"""学年：创建、状态流转。"""

from sqlalchemy import Select, func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from .. import audit
from ..db import begin_score_snapshot
from ..errors import AppError, ConflictError, NotFoundError
from ..models import AcademicYear, Role, ScoreResult, User, UserRole, YearClass, YearStatus
from .rules import get_rule_version

# 允许的状态流转：未开放 → 申报中 ⇄ 审核中 → 已结束
_TRANSITIONS = {
    YearStatus.DRAFT: {YearStatus.OPEN},
    YearStatus.OPEN: {YearStatus.REVIEWING},
    YearStatus.REVIEWING: {YearStatus.OPEN, YearStatus.CLOSED},
    YearStatus.CLOSED: set(),
}


def active_student() -> ColumnElement[bool]:
    return User.is_active.is_(True) & User.role_rows.any(UserRole.role == Role.STUDENT)


def roster_filter(year: AcademicYear) -> ColumnElement[bool]:
    if year.status == YearStatus.CLOSED:
        return YearClass.archived_student.is_(True)
    return active_student()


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


def _students_to_archive(year_id: int) -> Select[int]:
    saved = select(ScoreResult.student_id).where(ScoreResult.year_id == year_id)
    return select(User.id).where(active_student() | User.id.in_(saved))


def unassigned_students(year: AcademicYear) -> Select[str, str]:
    members = (
        YearClass.archived_student.is_(True)
        if year.status == YearStatus.CLOSED
        else YearClass.user_id.in_(_students_to_archive(year.id))
    )
    return (
        select(User.username, User.name)
        .join(YearClass, (YearClass.user_id == User.id) & (YearClass.year_id == year.id))
        .where(members, func.coalesce(func.trim(YearClass.class_name), "") == "")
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

    # 在同一事务按归档名单检查，包括已停用但有当年成绩的学生；失败时撤回全部变更。
    with db.begin_nested():
        db.execute(
            update(YearClass)
            .where(
                YearClass.year_id == year.id,
                YearClass.user_id.in_(_students_to_archive(year.id)),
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
