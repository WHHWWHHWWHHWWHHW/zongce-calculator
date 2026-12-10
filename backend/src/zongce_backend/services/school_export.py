"""按学校附件 3 的空白 .xls 和字典导出一班的已核算成绩。"""

import io
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import xlrd  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session
from xlutils.copy import copy as copy_template  # type: ignore[import-untyped]

from zongce_engine.numbers import round_js

from ..errors import AppError, ConflictError
from ..models import AcademicYear, CollegeRecord, ScoreField, ScoreInputIssue, User
from ..tabular import read_table
from . import events, readiness, scoring

HEADERS = tuple(
    s + "_(必填)"
    for s in (
        "学年",
        "学号",
        "姓名",
        "综合素质评价成绩",
        "学业水平评价成绩",
        "班级测评总分",
        "体质测试总评等级",
        "体质测试总评分数",
        "公益劳动次数",
    )
)


def _template(data: bytes, year: str) -> tuple[Any, str, dict[str, str]]:
    try:
        book = xlrd.open_workbook(file_contents=data, formatting_info=True)
        if book.sheet_names() != ["导入模板", "对应字典表"]:
            raise ValueError
        sheet, lookup = book.sheets()
        if tuple(sheet.row_values(0)) != HEADERS or any(
            cell.ctype not in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
            for i in range(1, sheet.nrows)
            for cell in sheet.row(i)
        ):
            raise ValueError
        if lookup.row_values(0) != ["学年", "", "体质测试总评等级", ""]:
            raise ValueError
        years: dict[str, str] = {}
        grades: dict[str, str] = {}
        for i in range(1, lookup.nrows):
            label, code, grade, level = [
                str(v).strip().removesuffix(".0") for v in lookup.row_values(i)
            ]
            if label or code:
                if (
                    not re.fullmatch(r"\d{4}-\d{4}", label)
                    or not code.isdecimal()
                    or label in years
                    or code in years.values()
                ):
                    raise ValueError
                years[label] = code
            if grade or level:
                if (
                    grade not in ("优秀", "良好", "及格", "不及格", "免测")
                    or not level.isdecimal()
                    or grade in grades
                    or level in grades.values()
                ):
                    raise ValueError
                grades[grade] = level
        if len(grades) != 5:
            raise ValueError
    except Exception as exc:
        raise AppError("请提供学校原始空白附件 3（.xls，含导入模板和对应字典表）") from exc
    if year not in years:
        raise AppError("附件 3 字典中没有所选学年，请使用对应学年的模板")
    return copy_template(book), years[year], grades


def _confirmed_grades(
    filename: str, data: bytes, codes: dict[str, str], roster: set[str]
) -> dict[str, tuple[str, Decimal | None]]:
    rows = read_table(filename, data)
    if not rows or "学号" not in rows[0] or "体质测试总评等级" not in rows[0]:
        raise AppError("等级表须有“学号”和“体质测试总评等级”两列表头")
    header = rows[0]
    if any(header.count(column) > 1 for column in ("学号", "体质测试总评等级", "体质测试总评分数")):
        raise AppError("等级表中有重复的报送字段，请核对表头")
    result: dict[str, tuple[str, Decimal | None]] = {}
    for i, row in enumerate(rows[1:], start=2):
        values = dict(zip(header, row, strict=False))
        username = values.get("学号", "")
        if username not in roster:
            continue
        grade = values.get("体质测试总评等级", "")
        grade = codes.get(grade, grade)
        if grade not in codes.values():
            raise AppError(f"等级表第 {i} 行等级无效")
        raw = values.get("体质测试总评分数", "")
        try:
            if raw and (len(raw) > 40 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw)):
                raise InvalidOperation
            score = Decimal(raw) if raw else None
            if score is not None and (not score.is_finite() or score < 0):
                raise InvalidOperation
        except InvalidOperation as exc:
            raise AppError(f"等级表第 {i} 行体测总分无效") from exc
        if username in result and result[username] != (grade, score):
            raise ConflictError(f"等级表第 {i} 行同一学号的体测记录冲突")
        result[username] = grade, score
    return result


def export(
    db: Session,
    actor: User,
    year: AcademicYear,
    class_name: str,
    template: bytes,
    grades_name: str,
    grades_data: bytes,
) -> tuple[bytes, int]:
    if year.rule_version.rule_id != events.DOCUMENT:
        raise AppError("附件 3 报送须选择按 023 号文件核算的学年")
    class_name = class_name.strip()
    if not class_name:
        raise AppError("请选择要报送的班级")
    readiness.require_ready(db, year, class_name)
    scores = scoring.stored_scores(db, actor, year.id, class_name)
    if not scores:
        raise AppError("所选学年和班级没有可报送的学生成绩")
    book, year_code, codes = _template(template, year.name)
    confirmed = _confirmed_grades(
        grades_name, grades_data, codes, {s.student.username for s in scores}
    )
    ids = [s.student_id for s in scores]
    values = {
        (r.student_id, r.field): r.value
        for r in db.scalars(
            select(CollegeRecord).where(
                CollegeRecord.year_id == year.id,
                CollegeRecord.student_id.in_(ids),
                CollegeRecord.field.in_((ScoreField.FITNESS_TEST, ScoreField.PUBLIC_SERVICE)),
            )
        )
    }
    flags = {
        (f.student_id, f.field): f
        for f in db.scalars(
            select(ScoreInputIssue).where(
                ScoreInputIssue.year_id == year.id,
                ScoreInputIssue.student_id.in_(ids),
                ScoreInputIssue.resolved.is_(False),
            )
        )
    }
    sheet = book.get_sheet(0)
    warnings = 0
    for i, s in enumerate(scores, start=1):
        name = s.student.username
        if name not in confirmed:
            raise ConflictError(f"{name} 缺少核定体测等级")
        grade, reported = confirmed[name]
        fitness = values.get((s.student_id, ScoreField.FITNESS_TEST))
        issue = flags.get((s.student_id, ScoreField.FITNESS_TEST))
        if issue:
            if issue.kind != "exempt" or grade != codes["免测"]:
                raise ConflictError(f"{name} 的体测记录尚待复核")
            fitness = None
        if reported is not None and fitness is not None and reported != fitness:
            raise ConflictError(f"{name} 的两份体测总分不一致")
        fitness = fitness if fitness is not None else reported
        if fitness is None or fitness < 0:
            raise ConflictError(f"{name} 缺少可报送的核定体测总分")
        count = values.get((s.student_id, ScoreField.PUBLIC_SERVICE))
        if (
            (s.student_id, ScoreField.PUBLIC_SERVICE) in flags
            or count is None
            or count < 0
            or count != count.to_integral_value()
        ):
            raise ConflictError(f"{name} 的公益劳动次数缺失、冲突或不是非负整数")
        quality = round_js(s.quality_total / 20 * Decimal("0.25"), 4)
        academic = round_js(s.gpa * Decimal("0.75"), 4)
        warnings += quality > 1 or academic > 4
        for col, value in enumerate(
            (
                year_code,
                name,
                s.student.name,
                quality,
                academic,
                s.final_score,
                grade,
                fitness,
                int(count),
            )
        ):
            sheet.write(i, col, float(value) if isinstance(value, Decimal) else value)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue(), warnings
