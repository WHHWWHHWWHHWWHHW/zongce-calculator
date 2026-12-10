"""023 号文件附件一第五条、附件二第二条的事项认定。"""

import unicodedata
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..catalog import identity_scope
from ..db import begin_score_snapshot
from ..errors import AppError, ConflictError, NotFoundError
from ..models import AcademicYear, Declaration, Role, ScoreField, User
from ..models.entities import DeductionRegister
from ..schemas.declarations import AwardFacts
from ..schemas.events import DeductionEntry, DeductionUpdate
from . import ability_review
from .rules import catalog_of
from .years import get_year, require_not_closed

DOCUMENT = "ujn-2020-023"
# (label, fixed deduction), or None for a decision in the original notice.
DEDUCTIONS: dict[str, tuple[str, str | None]] = {
    "warning": ("校级警告", "5"),
    "serious_warning": ("严重警告", "7.5"),
    "demerit": ("记过", "10"),
    "probation": ("留校察看", "15"),
    "absence": ("旷课", "1"),
    "overnight": ("旷宿、留宿他人", "2"),
    "dorm_average": ("通报认定宿舍检查平均成绩60分以下", "1"),
    "dorm_duty": ("未参加宿舍值日", "1"),
    "prohibited": ("违章电器等违禁物品", "2"),
    "unsafe": ("安全隐患物品", "5"),
    "college_notice": ("普通院级通报批评", "2.5"),
    "inspection": ("学院三查通报", None),
    "plagiarism": ("冒名顶替、抄袭或剽窃", "3"),
    "late_project": ("未按期结题或上交社会实践报告", "2"),
    "online": ("自媒体不当言论造成恶劣影响", None),
}
_SANCTIONS = {"warning", "serious_warning", "demerit", "probation"}


def normalized(key: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", key).casefold().split())


def deduction_lines(entries: list[DeductionEntry]) -> list[dict[str, str]]:
    rows = []
    seen: set[tuple[str, str]] = set()
    sanctions: set[str] = set()
    for e in entries:
        key = normalized(e.incident)
        if e.kind not in DEDUCTIONS:
            raise AppError("未知附减分事项")
        if (key, e.kind) in seen or (key in sanctions and e.kind in _SANCTIONS):
            raise AppError("同一事实重复登记或校级处分档次冲突，请核对通报")
        seen.add((key, e.kind))
        if e.kind in _SANCTIONS:
            sanctions.add(key)
        label, fixed = DEDUCTIONS[e.kind]
        points = fixed or e.points
        if points is None or (
            fixed and e.points is not None and Decimal(e.points) != Decimal(fixed)
        ):
            raise AppError(f"{label}须按规定填写分值")
        if e.kind == "online" and not 5 <= Decimal(points) <= 15:
            raise AppError("自媒体事项的核定扣分应在 5 至 15 之间")
        rows.append(
            {
                "incident": e.incident,
                "kind": e.kind,
                "label": label,
                "source": e.source,
                "points": points,
                "counted": points,
            }
        )
    for row in rows:
        if row["kind"] == "inspection" and normalized(row["incident"]) in sanctions:
            row["counted"] = "0"
        if row["kind"] == "college_notice" and (normalized(row["incident"]), "inspection") in seen:
            raise AppError("普通院级通报不包含同一事实的三查通报")
    return rows


def student_register(
    db: Session, year_id: int, username: str
) -> tuple[User, DeductionRegister | None]:
    year = get_year(db, year_id)
    if year.rule_version.rule_id != DOCUMENT:
        raise AppError("该学年未绑定 023 号文件规则")
    student = db.scalar(select(User).where(User.username == username))
    if student is None or not student.is_active or not student.has_role(Role.STUDENT):
        raise NotFoundError("学号未匹配在籍学生")
    return student, db.get(DeductionRegister, (year_id, student.id))


def save_register(
    db: Session, actor: User, year_id: int, username: str, body: DeductionUpdate
) -> None:
    begin_score_snapshot(db, write=True)
    require_not_closed(get_year(db, year_id, for_write=True))
    student, old = student_register(db, year_id, username)
    if actor.id == student.id:
        raise AppError("不能核定本人的附减分")
    deduction_lines(body.entries)
    entries = [e.model_dump(exclude_none=True) for e in body.entries]
    message = "台账已由其他人修改，请重新载入后复核"
    if (old.revision if old else 0) != body.revision:
        raise ConflictError(message)
    before = old.entries if old else None
    if old is None:
        db.add(
            DeductionRegister(year_id=year_id, student_id=student.id, entries=entries, revision=1)
        )
    else:
        result = db.connection().execute(
            update(DeductionRegister)
            .where(
                DeductionRegister.year_id == year_id,
                DeductionRegister.student_id == student.id,
                DeductionRegister.revision == body.revision,
            )
            .values(revision=body.revision + 1, entries=entries)
        )
        if result.rowcount != 1:
            raise ConflictError(message)
    previous = {(normalized(e["incident"]), e["kind"]): e for e in before or []}
    current = {(normalized(e["incident"]), e["kind"]): e for e in entries}
    for key in sorted(previous.keys() | current.keys()):
        if previous.get(key) != current.get(key):
            audit.record(
                db,
                actor=actor,
                action="deductions.item",
                entity_type="student",
                entity_id=student.id,
                field=f"{year_id}.deductions",
                before=previous.get(key),
                after=current.get(key),
                reason=body.reason,
            )
    audit.record(
        db,
        actor=actor,
        action="deductions.review",
        entity_type="student",
        entity_id=student.id,
        field=f"{year_id}.revision",
        before=body.revision,
        after=body.revision + 1,
        reason=body.reason,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message) from exc


def score_rows(
    year: AcademicYear, declarations: list[Declaration], sources: dict[ScoreField, Decimal | None]
) -> tuple[list[dict[str, Any]], list[str]]:
    """同项同分保留先申报者；赛事和作品分别比对，不把间接相连的独立项目合为一项。"""
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    groups: dict[tuple[str, str], list[Declaration]] = defaultdict(list)
    annual_units: dict[str, int] = defaultdict(int)
    for d in declarations:
        if d.catalog_code in ability_review.SOURCE_FIELDS:
            annual_units[d.catalog_code] += ability_review.units(d.catalog_code, d.quantity)
    for d in declarations:
        row: dict[str, Any] = {
            "id": d.id,
            "catalog_code": d.catalog_code,
            "score": format(d.approved_score or Decimal(0), "f"),
        }
        rows.append(row)
        if year.rule_version.rule_id != DOCUMENT:
            continue
        try:
            ability_review.check_award(
                catalog_of(year.rule_version),
                d.catalog_code,
                AwardFacts.model_validate(d),
                d.approved_score or Decimal(0),
                sources,
                annual_units[d.catalog_code],
            )
        except AppError as exc:
            row["review_issue"] = exc.message
            problems.append(f"申报 #{d.id} 待复核：{exc.message}")
            continue
        scope = identity_scope(d.catalog_code)
        if scope:
            if not d.event_key or (scope == "competition" and not d.work_key):
                row["review_issue"] = "缺少经审核的事项或作品编号"
                problems.append(f"申报 #{d.id} {row['review_issue']}")
                continue
            if d.event_key:
                row["event_key"] = d.event_key
                groups[scope, normalized(d.event_key)].append(d)
            if scope == "competition" and d.work_key:
                row["work_key"] = d.work_key
                groups["work", normalized(d.work_key)].append(d)
    winners: dict[tuple[str, str], int] = {}
    excluded: dict[int, set[int]] = defaultdict(set)
    for key, members in groups.items():
        best = max(members, key=lambda d: (d.approved_score or Decimal(0), -d.id))
        winners[key] = best.id
        for d in members:
            if d.id != best.id:
                excluded[d.id].add(best.id)
    for row in rows:
        if row["id"] in excluded:
            row["superseded_by"] = sorted(excluded[row["id"]])
    for key, winner in winners.items():
        if (
            winner in excluded
            and all(d.id in excluded for d in groups[key])
            and len(groups[key]) > 1
        ):
            problems.append(f"赛事与作品认定交叉（申报 #{winner}），请核实加分归属")
    return rows, problems
