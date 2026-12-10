"""023 号附件二的审核与核算共用相同的档次、同学年来源和年度额度。"""

from collections.abc import Mapping
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog import AbilityCatalog, suggested_score
from ..errors import AppError
from ..models import CollegeRecord, Declaration, DeclarationStatus, ScoreField, ScoreInputIssue
from ..schemas.declarations import AwardFacts

SOURCE_FIELDS = {
    "public_service_extra": ScoreField.PUBLIC_SERVICE,
    "elective_course": ScoreField.ELECTIVE_AVERAGE,
    "dorm_inspection": ScoreField.DORM_CHECK,
}


def prescribed(catalog: AbilityCatalog, code: str, facts: AwardFacts) -> Decimal | None:
    return suggested_score(
        catalog.item(code),
        option_code=facts.option_code,
        team_size=facts.team_size,
        team_position=facts.team_position,
        concurrent_rank=facts.concurrent_rank,
        quantity=facts.quantity,
        coefficients=catalog.concurrent_coefficients,
    )


def check_award(
    catalog: AbilityCatalog,
    code: str,
    facts: AwardFacts,
    score: Decimal,
    sources: Mapping[ScoreField, Decimal | None],
    annual_units: int,
) -> None:
    expected = prescribed(catalog, code, facts)
    if expected is not None and expected != score:
        raise AppError(f"按核定档次、人数、位次和数量应计 {expected} 分，请更正申报事实后重新核定")
    item = catalog.item(code)
    if (item.min_score is not None and score < Decimal(item.min_score)) or (
        item.max_score is not None and score > Decimal(item.max_score)
    ):
        raise AppError(f"“{item.name}”的核定分超出目录范围")
    if code == "national_arts_sports" and 20 < score < 25:
        raise AppError("全国大学生文娱体育竞赛按名次加 10 至 20 分，破纪录加 25 分")
    if code == "public_service_extra":
        count = sources.get(ScoreField.PUBLIC_SERVICE)
        if count is None or count < 0 or count != count.to_integral_value():
            raise AppError("请先核实本学年公益劳动总次数并处理导入待办")
        if annual_units > max(0, int(count) - 10):
            raise AppError("公益劳动附加分累计申报次数超过本学年基础 10 次以外的已完成次数")
    if code == "campus_participation" and facts.quantity != 1:
        raise AppError("校园文化活动按具体项目分别申报，每项参与分只记一次")
    if code == "elective_course":
        average = sources.get(ScoreField.ELECTIVE_AVERAGE)
        if average is None or not 0 <= average <= 100:
            raise AppError("请先核实本学年的通选课学分加权平均分并处理导入待办")
        tier = next((t for t in (90, 80, 70, 60) if average >= t), None)
        if tier is None:
            raise AppError("本学年通选课学分加权平均分不足 60，不能加分")
        if facts.option_code != f"above_{tier}":
            raise AppError(f"请按学年通选课学分加权平均分核定为 {tier} 分起的档次")
        if annual_units > 1:
            raise AppError("同一学生每学年通选课附加分只计一次")
    if code == "dorm_inspection":
        average = sources.get(ScoreField.DORM_CHECK)
        if average is None or average < 90:
            raise AppError("请核实本学年宿舍检查平均分并处理导入待办，达到 90 分方可加分")
        if annual_units > 1:
            raise AppError("同一学生每学年的宿舍均分加分只计一次")


def units(code: str, quantity: int | None) -> int:
    return (quantity or 0) if code == "public_service_extra" else 1


def check_review(
    db: Session, d: Declaration, catalog: AbilityCatalog, facts: AwardFacts, score: Decimal
) -> None:
    field = SOURCE_FIELDS.get(d.catalog_code)
    sources: dict[ScoreField, Decimal | None] = {}
    annual_units = units(d.catalog_code, facts.quantity)
    if field is not None:
        value = db.scalar(
            select(CollegeRecord.value)
            .where(
                CollegeRecord.year_id == d.year_id,
                CollegeRecord.student_id == d.student_id,
                CollegeRecord.field == field,
            )
            .with_for_update()
        )
        issue = db.scalar(
            select(ScoreInputIssue.id)
            .where(
                ScoreInputIssue.year_id == d.year_id,
                ScoreInputIssue.student_id == d.student_id,
                ScoreInputIssue.field == field,
                ScoreInputIssue.resolved.is_(False),
            )
            .with_for_update()
        )
        sources[field] = value if issue is None else None
        quantities = db.scalars(
            select(Declaration.quantity)
            .where(
                Declaration.year_id == d.year_id,
                Declaration.student_id == d.student_id,
                Declaration.catalog_code == d.catalog_code,
                Declaration.id != d.id,
                Declaration.status == DeclarationStatus.APPROVED,
            )
            .with_for_update()
        )
        annual_units += sum(units(d.catalog_code, q) for q in quantities)
    check_award(catalog, d.catalog_code, facts, score, sources, annual_units)
