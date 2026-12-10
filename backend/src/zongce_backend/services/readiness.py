"""正式排名与公示前，按当前班级名册、学院记录和已核定申报核对上次核算。"""

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from zongce_ai.activity_records import class_key

from ..db import begin_score_snapshot
from ..errors import ConflictError
from ..models import (
    AcademicYear,
    CollegeRecord,
    Declaration,
    DeclarationStatus,
    ScoreField,
    ScoreInputIssue,
    ScoreResult,
    User,
    YearClass,
)
from ..models.entities import DeductionRegister
from ..schemas.events import DeductionEntry
from ..schemas.scores import ReadinessRow
from . import events
from .years import roster_filter

LABELS = {
    ScoreField.GPA: "学年 GPA",
    ScoreField.ELECTIVE_AVERAGE: "通选课学分加权平均分",
    ScoreField.QUALITY_DIRECT: "综合素质净分",
    ScoreField.POLITICAL: "政治素养",
    ScoreField.MORALITY: "品德修养",
    ScoreField.DISCIPLINE: "纪律观念",
    ScoreField.INTEGRITY: "诚信评价",
    ScoreField.SECOND_CLASSROOM: "第二课堂",
    ScoreField.PUBLIC_SERVICE: "公益劳动",
    ScoreField.FITNESS_TEST: "体测",
    ScoreField.DORM_CHECK: "宿舍检查",
    ScoreField.MORAL_DEDUCTION: "思想品德附减分",
}
_DETAIL = tuple(
    f
    for f in LABELS
    if f not in (ScoreField.ELECTIVE_AVERAGE, ScoreField.QUALITY_DIRECT, ScoreField.MORAL_DEDUCTION)
)


def input_text(record: CollegeRecord) -> list[str] | str | None:
    if record.ratings is not None:
        return list(record.ratings)
    return None if record.value is None else format(record.value, "f")


def check(
    db: Session,
    year: AcademicYear,
    class_name: str | None = None,
    *,
    student_id: int | None = None,
    show_unmatched: bool = False,
    closing: bool = False,
) -> list[ReadinessRow]:
    begin_score_snapshot(db)
    class_name = class_name or None
    roster = (
        select(User)
        .join(YearClass, (YearClass.user_id == User.id) & (YearClass.year_id == year.id))
        .where(roster_filter(year))
    )
    if class_name is not None:
        roster = roster.where(YearClass.class_name == class_name)
    if student_id is not None:
        roster = roster.where(User.id == student_id)
    students = list(db.scalars(roster.order_by(User.username)))
    ids = roster.with_only_columns(User.id)
    records: dict[int, dict[ScoreField, CollegeRecord]] = defaultdict(dict)
    for record in db.scalars(
        select(CollegeRecord).where(
            CollegeRecord.year_id == year.id, CollegeRecord.student_id.in_(ids)
        )
    ):
        records[record.student_id][record.field] = record
    problems: dict[int, dict[ScoreField, str]] = defaultdict(dict)
    exempt_fitness: set[int] = set()
    output: list[ReadinessRow] = []
    for issue in db.scalars(
        select(ScoreInputIssue)
        .where(ScoreInputIssue.year_id == year.id, ScoreInputIssue.resolved.is_(False))
        .order_by(ScoreInputIssue.id)
    ):
        if issue.student_id is not None:
            if issue.field is not None:
                problems[issue.student_id][ScoreField(issue.field)] = issue.message
                if issue.field == ScoreField.FITNESS_TEST and issue.kind == "exempt":
                    exempt_fitness.add(issue.student_id)
        elif student_id is None and (
            class_name is None
            or issue.class_name is None
            or class_key(issue.class_name) == class_key(class_name)
        ):
            message = (
                f"批次 #{issue.batch_id} 第 {issue.source_row} 行：{issue.message}"
                if show_unmatched
                else "有导入记录尚未匹配名册，请学院管理员核实"
            )
            output.append(
                ReadinessRow(
                    student_username=None,
                    class_name=issue.class_name,
                    issues=[message],
                    unmatched_id=issue.id if show_unmatched else None,
                )
            )
    stored = {
        s.student_id: s
        for s in db.scalars(
            select(ScoreResult).where(
                ScoreResult.year_id == year.id, ScoreResult.student_id.in_(ids)
            )
        ).unique()
    }
    registers = (
        {
            reg.student_id: reg
            for reg in db.scalars(
                select(DeductionRegister).where(
                    DeductionRegister.year_id == year.id, DeductionRegister.student_id.in_(ids)
                )
            )
        }
        if year.rule_version.rule_id == events.DOCUMENT
        else {}
    )
    approved: dict[int, list[Declaration]] = defaultdict(list)
    pending: set[int] = set()
    for decl in db.scalars(
        select(Declaration)
        .where(
            Declaration.year_id == year.id,
            Declaration.student_id.in_(ids),
            Declaration.status.in_((DeclarationStatus.APPROVED, DeclarationStatus.SUBMITTED)),
        )
        .order_by(Declaration.id)
    ):
        if decl.status == DeclarationStatus.SUBMITTED:
            pending.add(decl.student_id)
            continue
        approved[decl.student_id].append(decl)
    for student in students:
        current = records[student.id]
        flagged = problems[student.id]
        inputs = {f.value: input_text(r) for f, r in current.items() if f not in flagged}
        direct = inputs.get(ScoreField.QUALITY_DIRECT) is not None
        required: Sequence[ScoreField] = (
            (ScoreField.GPA, ScoreField.QUALITY_DIRECT) if direct else _DETAIL
        )
        issues = [
            flagged.get(f, f"{LABELS[f]} 缺失") for f in required if inputs.get(f) in (None, [])
        ]
        if closing and year.rule_version.rule_id == events.DOCUMENT:
            # 附件 3 的公益劳动次数只能取自学院记录；体测总分还可来自报送时的等级表。
            service = current.get(ScoreField.PUBLIC_SERVICE)
            count = service.value if service else None
            if direct and (count is None or ScoreField.PUBLIC_SERVICE in flagged):
                issues.append(flagged.get(ScoreField.PUBLIC_SERVICE, "公益劳动次数缺失"))
            elif count is not None and (count < 0 or count != count.to_integral_value()):
                issues.append("报送的公益劳动次数须为非负整数")
            fitness = current.get(ScoreField.FITNESS_TEST)
            if direct and ScoreField.FITNESS_TEST in flagged and student.id not in exempt_fitness:
                issues.append(flagged[ScoreField.FITNESS_TEST])
            elif (
                fitness
                and fitness.value is not None
                and fitness.value < 0
                and student.id not in exempt_fitness
            ):
                issues.append("报送的体测总分须为非负数")
        if not (student.class_for_year(year.id) or "").strip():
            issues.append("学年综测归属班级待核定")
        for f in (ScoreField.QUALITY_DIRECT, ScoreField.MORAL_DEDUCTION):
            if not direct and f in flagged:
                issues.append(flagged[f])
        if not direct and student.id in pending:
            issues.append("能力分申报待审核")
        rows, award_issues = events.score_rows(
            year,
            approved[student.id],
            {field: r.value for field, r in current.items() if field not in flagged},
        )
        register = registers.get(student.id)
        if not direct and year.rule_version.rule_id == events.DOCUMENT:
            issues.extend(award_issues)
            reported = current.get(ScoreField.MORAL_DEDUCTION)
            if reported and reported.value is not None:
                if not register and reported.value > 0:
                    issues.append("已有附减分合计，请补录逐项通报依据")
                if register:
                    lines = events.deduction_lines(
                        [DeductionEntry.model_validate(e) for e in register.entries]
                    )
                    if sum(Decimal(line["counted"]) for line in lines) != reported.value:
                        issues.append("附减分台账与录入合计不一致，请复核")
        snap = stored.get(student.id)
        if snap is None:
            issues.append("尚未核算")
        elif not issues and (
            snap.rule_version_id != year.rule_version_id
            or snap.detail.get("inputs") != inputs
            or snap.detail.get("ability", {}).get("declarations", []) != rows
            or snap.detail.get("deduction_revision") != (register.revision if register else None)
            or snap.detail.get("input_issues")
        ):
            issues.append("资料已变更，请重新核算")
        if issues:
            output.append(
                ReadinessRow(
                    student_username=student.username,
                    student_name=student.name,
                    class_name=student.class_for_year(year.id),
                    issues=issues,
                )
            )
    return output


def require_ready(db: Session, year: AcademicYear, class_name: str | None) -> None:
    issues = check(db, year, class_name)
    if issues:
        raise ConflictError(
            "资料不齐或尚待重新核算，请在核算页查看并处理缺项",
            details=[row.model_dump() for row in issues],
        )
