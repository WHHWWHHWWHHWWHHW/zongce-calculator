"""学院成绩表导入与单项修改（每次分值变化都写审计日志）。"""

import hashlib
import json
import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from zongce_ai.activity_records import class_key
from zongce_engine import extract_numbers

from .. import audit
from ..errors import AppError, NotFoundError
from ..models import (
    MORAL_SCORE_FIELDS,
    AcademicYear,
    CollegeRecord,
    ImportBatch,
    Role,
    ScoreField,
    ScoreInputIssue,
    User,
    year_class,
)
from ..schemas.scores import CollegeImportResult, CollegeRecordUpdate
from ..tabular import read_sheets
from .events import DOCUMENT
from .readiness import LABELS
from .years import get_year, require_not_closed

# 表头关键词沿用 legacy importFieldDefs（CLAUDE.md §2.1），按最长匹配识别
FIELD_KEYWORDS: dict[ScoreField, tuple[str, ...]] = {
    ScoreField.GPA: (
        "学分绩点",
        "平均学分绩点",
        "绩点",
        "GPA",
        "学业水平评价",
        "学业水平",
        "学业成绩",
    ),
    # 到梦空间学分汇总的“积分总和”即第二课堂积分；志愿章汇总的“总章数”即公益劳动次数
    # （负责人 2026-10-21 确定，CLAUDE.md §13 第 8 项）
    ScoreField.SECOND_CLASSROOM: ("第二课堂", "积分总和"),
    ScoreField.PUBLIC_SERVICE: ("公益劳动", "公益", "总章数"),
    ScoreField.FITNESS_TEST: ("体质健康", "体测", "体育测试"),
    ScoreField.DORM_CHECK: ("宿舍",),
    ScoreField.QUALITY_DIRECT: ("综合素质评价总分", "综合素质评价成绩", "综合素质总分"),
    ScoreField.POLITICAL: ("政治素养", "政治"),
    ScoreField.MORALITY: ("品德修养",),
    ScoreField.DISCIPLINE: ("纪律观念", "纪律"),
    ScoreField.MORAL_DEDUCTION: ("思想品德附减分", "思想品德减分合计"),
    ScoreField.INTEGRITY: ("诚信评价", "诚信"),
}
STUDENT_COLUMN = "学号"
CLASS_COLUMN = "班级"
NAME_COLUMN = "姓名"


def normalize_label(label: str) -> str:
    """与 legacy normalizeLabel 相同：去掉括号内容、冒号和空白。"""
    return re.sub(r"[:：\s]", "", re.sub(r"[（(].*?[)）]", "", label))


def match_field(label: str) -> ScoreField | None:
    norm = normalize_label(label)
    if "排名" in norm or norm.endswith("绩点和"):
        return None
    best: ScoreField | None = None
    best_len = 0
    for field, keywords in FIELD_KEYWORDS.items():
        for keyword in keywords:
            if keyword in norm and len(keyword) > best_len:
                best, best_len = field, len(keyword)
    return best


def _describe(value: Decimal | None, ratings: list[str] | None) -> str | None:
    if ratings is not None:
        return "评议名单:" + ",".join(ratings)
    return None if value is None else format(value, "f")


def _known_key(student_id: int, field: ScoreField) -> str:
    return f"{student_id}.{field.value}"


def _flag(
    db: Session,
    actor: User,
    batch: ImportBatch,
    key: str,
    student_id: int | None,
    class_name: str | None,
    field: ScoreField | None,
    kind: str,
    message: str,
    row: int,
) -> None:
    issue = db.scalar(
        select(ScoreInputIssue).where(
            ScoreInputIssue.year_id == batch.year_id, ScoreInputIssue.identity_key == key
        )
    )
    if issue is None:
        issue = ScoreInputIssue(year_id=batch.year_id, identity_key=key)
        db.add(issue)
    issue.resolved = False
    issue.student_id, issue.class_name, issue.field = student_id, class_name, field
    issue.kind, issue.message, issue.batch_id, issue.source_row = kind, message[:512], batch.id, row
    db.flush()
    audit.record(
        db,
        actor=actor,
        action="score_input.flagged",
        entity_type="score_input_issue",
        entity_id=issue.id,
        after=issue.message,
        reason=f"导入批次 #{batch.id} 第 {row} 行",
    )


def _clear_issue(db: Session, actor: User, issue: ScoreInputIssue, reason: str) -> None:
    if issue.resolved:
        return
    audit.record(
        db,
        actor=actor,
        action="score_input.resolved",
        entity_type="score_input_issue",
        entity_id=issue.id,
        before=f"批次 #{issue.batch_id} 第 {issue.source_row} 行 {issue.message}",
        reason=reason,
    )
    issue.resolved = True
    db.flush()


def resolve_unmatched(db: Session, actor: User, year_id: int, issue_id: int, reason: str) -> None:
    require_not_closed(get_year(db, year_id))
    issue = db.get(ScoreInputIssue, issue_id)
    if issue is None or issue.year_id != year_id or issue.kind != "unmatched":
        raise NotFoundError("未找到待核对的名册行")
    _clear_issue(db, actor, issue, reason)
    db.commit()


def _upsert(
    db: Session,
    actor: User,
    year: AcademicYear,
    student: User,
    field: ScoreField,
    value: Decimal | None,
    ratings: list[str] | None,
    reason: str,
    batch_id: int | None,
) -> bool:
    """写入一项；值有变化时记审计日志并返回 True。"""
    record = db.scalar(
        select(CollegeRecord).where(
            CollegeRecord.year_id == year.id,
            CollegeRecord.student_id == student.id,
            CollegeRecord.field == field,
        )
    )
    issue = db.scalar(
        select(ScoreInputIssue).where(
            ScoreInputIssue.year_id == year.id,
            ScoreInputIssue.identity_key == _known_key(student.id, field),
        )
    )
    if issue is not None:
        _clear_issue(db, actor, issue, reason)
    before = None if record is None else _describe(record.value, record.ratings)
    after = _describe(value, ratings)
    if before == after:
        return False
    if record is None:
        record = CollegeRecord(year_id=year.id, student_id=student.id, field=field)
        db.add(record)
    record.value, record.ratings = value, ratings
    record.batch_id, record.updated_by = batch_id, actor.id
    audit.record(
        db, actor=actor, action="college_record.changed", entity_type="student",
        entity_id=student.id, field=f"{year.name}.{field.value}", before=before, after=after,
        reason=reason,
    )  # fmt: skip
    return True


@dataclass
class _Sheet:
    """一个工作表的列：按学号找学生；没有学号列时按“班级 + 姓名”找。"""

    student: int | None
    class_col: int | None
    name_col: int | None
    check_period: bool = False
    period_end: int | None = None
    columns: dict[int, ScoreField] = dc_field(default_factory=dict)
    ignored: list[str] = dc_field(default_factory=list)


def _sheet_columns(header: list[str], source: str = "", *, document: bool = False) -> _Sheet:
    def find(word: str) -> int | None:
        return next((i for i, h in enumerate(header) if word in h), None)

    sheet = _Sheet(find(STUDENT_COLUMN), find(CLASS_COLUMN), find(NAME_COLUMN))
    if sheet.student is None and (sheet.class_col is None or sheet.name_col is None):
        raise AppError("表头缺少“学号”列（没有学号时，需要“班级”和“姓名”两列）")
    labels = [normalize_label(label) for label in header]
    end_headers = {
        "参与结束时间",
        "参与结束日期",
        "统计结束日期",
        "统计截止日期",
        "结束日期",
        "截止日期",
    }
    end_columns = [i for i, label in enumerate(labels) if label in end_headers]
    sheet.check_period = document and (
        bool(end_columns)
        or "参与开始时间" in labels
        or "积分总和" in labels
        or any(word in source for word in ("到梦空间", "学分汇总"))
    )
    if len(end_columns) == 1:
        sheet.period_end = end_columns[0]
    gpa_cols = [i for i, label in enumerate(labels) if match_field(label) is ScoreField.GPA]
    course_words = ("通选课", "通识选修")
    course_table = any(word in source for word in course_words)
    if document and course_table:
        weighted = [
            i
            for i, label in enumerate(labels)
            if label in {"学分加权平均分", "通选课学分加权平均分"}
        ]
        if len(weighted) != 1:
            raise AppError("通选课表须含唯一的学分加权平均分列，请另行导入学年平均学分绩点")
        sheet.columns[weighted[0]] = ScoreField.ELECTIVE_AVERAGE
        sheet.ignored = [
            label
            for i, label in enumerate(header)
            if label and i not in (weighted[0], sheet.student, sheet.class_col, sheet.name_col)
        ]
        return sheet
    if gpa_cols and course_table:
        raise AppError("通选课成绩仅用于申报通选课能力分，请另行导入学年平均学分绩点")
    ignored_gpa = {i for i in gpa_cols if any(word in labels[i] for word in course_words)}
    gpa_cols = [i for i in gpa_cols if i not in ignored_gpa]
    if len(gpa_cols) > 1:
        annual = [i for i in gpa_cols if labels[i] in {"学年平均学分绩点", "学年GPA"}]
        if len(annual) != 1:
            raise AppError("表内有多个绩点列，请仅保留教务提供的学年平均学分绩点")
        ignored_gpa.update(set(gpa_cols) - set(annual))
    fitness_table = any(word in source for word in ("体测", "体质健康"))
    identity = {sheet.student, sheet.class_col, sheet.name_col}
    for col, label in enumerate(header):
        if col in identity or not label:
            continue
        score_field = None if col in ignored_gpa else match_field(label)
        if document and labels[col] == "通选课学分加权平均分":
            score_field = ScoreField.ELECTIVE_AVERAGE
        if fitness_table and labels[col] == "总成绩":
            score_field = ScoreField.FITNESS_TEST
        if score_field is None or score_field in sheet.columns.values():
            sheet.ignored.append(label)
        else:
            sheet.columns[col] = score_field
    return sheet


def _credit_period_issue(end: str, year: AcademicYear) -> str | None:
    """核对原汇总的截止日期。较早导出的积分同样可用。"""
    raw = end.strip().replace("年", "-").replace("月", "-").replace("日", "")
    raw = re.sub(r"[./]", "-", raw)
    try:
        cutoff = date(int(year.name.split("-")[1]), 9, 1)
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", raw):
            ended = datetime.strptime(raw, "%Y-%m-%d").date()
        else:
            ended = datetime.fromisoformat(raw).date()
    except (IndexError, ValueError):
        return "无法核实到梦空间参与结束日期，请核对学年及原表的参与结束时间"
    if ended >= cutoff:
        return f"到梦空间汇总截止 {ended}，须早于 {cutoff}，请核实该学年的积分"
    return None


class _Students:
    """导入时找学生：按学号，或按“班级 + 姓名”（志愿章汇总等没有学号的表）。"""

    def __init__(self, db: Session, year_id: int) -> None:
        self.db = db
        self.year_id = year_id
        self._by_class_name: dict[tuple[str | None, str], list[User]] | None = None

    def by_username(self, username: str) -> tuple[User | None, str]:
        student = self.db.scalar(select(User).where(User.username == username))
        if student is None or not student.is_active or not student.has_role(Role.STUDENT):
            return None, f"学号 {username or '（空）'} 不存在或不是学生"
        return student, ""

    def by_class_name(self, class_name: str, name: str) -> tuple[User | None, str]:
        if self._by_class_name is None:
            index: dict[tuple[str | None, str], list[User]] = {}
            for user in self.db.scalars(select(User).where(User.is_active.is_(True))):
                if user.has_role(Role.STUDENT):
                    key = (class_key(user.class_for_year(self.year_id)), user.name.replace(" ", ""))
                    index.setdefault(key, []).append(user)
            self._by_class_name = index
        found = self._by_class_name.get((class_key(class_name), name.replace(" ", "")), [])
        if len(found) == 1:
            return found[0], ""
        if found:
            return None, f"{class_name} 有 {len(found)} 名同名学生 {name}，请改用学号"
        return None, f"按班级和姓名找不到学生：{class_name or '（空班级）'} {name or '（空姓名）'}"


@dataclass
class _ImportValue:
    student: User
    value: Decimal | None
    ratings: list[str] | None
    locations: list[tuple[int, str]]
    issue: tuple[str, str] | None = None
    conflicted: bool = False


def import_table(
    db: Session, actor: User, year_id: int, filename: str, data: bytes
) -> CollegeImportResult:
    """导入学院成绩表。Excel 的每个工作表分别识别表头（如按年级分表的志愿章汇总）。"""
    year = get_year(db, year_id)
    require_not_closed(year)
    tables = [(name, rows) for name, rows in read_sheets(filename, data) if rows]
    if not tables:
        raise AppError("表格为空")
    errors: list[dict[str, str | int]] = []
    plans: list[tuple[str, list[list[str]], _Sheet]] = []
    for index, (name, rows) in enumerate(tables):
        try:
            plans.append(
                (
                    name,
                    rows,
                    _sheet_columns(
                        rows[0],
                        f"{filename} {name}",
                        document=year.rule_version.rule_id == DOCUMENT,
                    ),
                )
            )
        except AppError as exc:
            if index == 0:
                raise
            errors.append({"row": 1, "message": f"[{name}] {exc.message}，已跳过该工作表"})
    if not any(plan.columns for _, _, plan in plans):
        raise AppError("没有识别出任何成绩列，请检查表头")

    batch = ImportBatch(
        year_id=year.id, kind="college_data", filename=filename[-255:], created_by=actor.id
    )
    db.add(batch)
    db.flush()
    reason = f"导入 {filename[-100:]}（批次 #{batch.id}）"
    students = _Students(db, year_id)
    file_digest = hashlib.sha256(data).hexdigest()
    previous_unmatched = {
        i.identity_key: i
        for i in db.scalars(
            select(ScoreInputIssue).where(
                ScoreInputIssue.year_id == year.id, ScoreInputIssue.kind == "unmatched"
            )
        )
    }
    several = len(tables) > 1
    changed = unchanged = 0
    mapped: dict[str, str] = {}
    ignored: list[str] = []
    pending: dict[tuple[int, ScoreField], _ImportValue] = {}
    for sheet_name, rows, plan in plans:
        prefix = f"[{sheet_name}] " if several else ""
        header = rows[0]
        mapped.update({header[c]: f.value for c, f in plan.columns.items()})
        ignored += [label for label in plan.ignored if label not in ignored]

        def cell(row: list[str], col: int | None) -> str:
            return row[col].strip() if col is not None and col < len(row) else ""

        for number, row in enumerate(rows[1:], start=2):
            if plan.student is not None:
                student, problem = students.by_username(cell(row, plan.student))
            else:
                student, problem = students.by_class_name(
                    cell(row, plan.class_col), cell(row, plan.name_col)
                )
            source_key = hashlib.sha256(
                json.dumps([file_digest, sheet_name, number, sorted(plan.columns.items())]).encode()
            ).hexdigest()
            if student is None:
                previous_row = previous_unmatched.get(source_key)
                if previous_row is not None and previous_row.resolved:
                    continue
                if plan.columns:
                    _flag(
                        db,
                        actor,
                        batch,
                        source_key,
                        None,
                        cell(row, plan.class_col)[:64] or None,
                        None,
                        "unmatched",
                        prefix + problem,
                        number,
                    )
                errors.append({"row": number, "message": prefix + problem})
                continue
            if source_key in previous_unmatched:
                _clear_issue(db, actor, previous_unmatched[source_key], f"{reason}，已匹配名册")
            for col, score_field in plan.columns.items():
                text = cell(row, col)
                issue: tuple[str, str] | None = None
                numbers = extract_numbers(text)
                value, ratings = None, None
                period_issue = (
                    _credit_period_issue(cell(row, plan.period_end), year)
                    if plan.check_period and score_field is ScoreField.SECOND_CLASSROOM
                    else None
                )
                if period_issue:
                    issue = ("period", period_issue)
                elif not text:
                    if score_field in (ScoreField.QUALITY_DIRECT, ScoreField.MORAL_DEDUCTION):
                        continue
                    issue = ("missing", f"{LABELS[score_field]} 缺失")
                elif score_field is ScoreField.FITNESS_TEST and "免测" in text:
                    issue = ("exempt", "体测免测，需核实计分依据")
                elif (
                    not numbers
                    or any(word in text for word in ("待核", "待复核", "待定"))
                    or (len(numbers) > 1 and score_field not in MORAL_SCORE_FIELDS)
                ):
                    issue = ("review", f"{LABELS[score_field]}待复核")
                elif score_field is ScoreField.ELECTIVE_AVERAGE and (
                    not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text) or not 0 <= Decimal(text) <= 100
                ):
                    issue = ("review", "通选课学分加权平均分须为 0 至 100 的数值")
                elif score_field is ScoreField.MORAL_DEDUCTION and not re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?", text
                ):
                    issue = ("review", "附减分合计须为非负数值")
                elif score_field in MORAL_SCORE_FIELDS and len(numbers) >= 2:
                    ratings = [format(n, "f") for n in numbers]
                else:
                    value = numbers[0]
                if issue:
                    message = (
                        f"“{header[col]}”无法识别数值"
                        if not numbers and text and issue[0] == "review"
                        else issue[1]
                    )
                    errors.append({"row": number, "message": prefix + message})
                key = (student.id, score_field)
                label = f"{prefix}“{header[col]}”"
                previous = pending.get(key)
                if previous is None:
                    pending[key] = _ImportValue(student, value, ratings, [(number, label)], issue)
                else:
                    previous.locations.append((number, label))
                    if (previous.value, previous.ratings, previous.issue) != (
                        value,
                        ratings,
                        issue,
                    ):
                        previous.conflicted = True
    for (_, field), entry in pending.items():
        if entry.conflicted:
            errors.extend(
                {"row": row, "message": f"{label}重复且取值冲突，未写入"}
                for row, label in entry.locations
            )
            entry.issue = ("review", f"{LABELS[field]}来源数据冲突，待复核")
        if entry.issue:
            _flag(
                db,
                actor,
                batch,
                _known_key(entry.student.id, field),
                entry.student.id,
                entry.student.class_for_year(year_id),
                field,
                *entry.issue,
                entry.locations[0][0],
            )
            continue
        unchanged += len(entry.locations) - 1
        if _upsert(
            db, actor, year, entry.student, field, entry.value, entry.ratings, reason, batch.id
        ):
            changed += 1
        else:
            unchanged += 1
    total_rows = sum(len(rows) - 1 for _, rows in tables)
    batch.row_count = total_rows
    db.commit()
    return CollegeImportResult(
        batch_id=batch.id,
        rows=total_rows,
        changed=changed,
        unchanged=unchanged,
        mapped_columns=mapped,
        ignored_columns=ignored,
        errors=errors,
    )


def update_record(
    db: Session, actor: User, year_id: int, username: str, field: ScoreField,
    change: CollegeRecordUpdate,
) -> CollegeRecord:  # fmt: skip
    year = get_year(db, year_id)
    require_not_closed(year)
    student = db.scalar(select(User).where(User.username == username))
    if student is None or not student.is_active or not student.has_role(Role.STUDENT):
        raise NotFoundError("学生不存在")
    if change.ratings is not None and field not in MORAL_SCORE_FIELDS:
        raise AppError("只有思想品德四项可以录入评议名单")
    value = None if change.value is None else Decimal(change.value)
    if field is ScoreField.MORAL_DEDUCTION and value is not None and value < 0:
        raise AppError("附减分合计须为非负数值")
    if field is ScoreField.ELECTIVE_AVERAGE and (
        year.rule_version.rule_id != DOCUMENT or value is None or not 0 <= value <= 100
    ):
        raise AppError("请在 023 号规则学年录入 0 至 100 的通选课学分加权平均分")
    _upsert(db, actor, year, student, field, value, change.ratings, change.reason, None)
    db.commit()
    record = db.scalar(
        select(CollegeRecord).where(
            CollegeRecord.year_id == year.id,
            CollegeRecord.student_id == student.id,
            CollegeRecord.field == field,
        )
    )
    assert record is not None
    return record


def list_records(
    db: Session, user: User, year_id: int, username: str | None
) -> list[tuple[CollegeRecord, str]]:
    get_year(db, year_id)
    query = (
        select(CollegeRecord, User.username)
        .join(User, User.id == CollegeRecord.student_id)
        .where(CollegeRecord.year_id == year_id)
        .order_by(User.username, CollegeRecord.field)
    )
    if not user.has_role(Role.COLLEGE_ADMIN):
        if user.has_role(Role.CLASS_REVIEWER) and (own := user.class_for_year(year_id)) is not None:
            query = query.where(year_class(year_id, User.id) == own)
        else:
            query = query.where(User.id == user.id)
    if username:
        query = query.where(User.username == username)
    return [(row[0], row[1]) for row in db.execute(query).all()]
