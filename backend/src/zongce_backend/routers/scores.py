"""学院成绩数据、核算、预估、排名与导出。"""

from urllib.parse import quote

from fastapi import APIRouter, Response, UploadFile
from sqlalchemy import func

from ..db import begin_score_snapshot
from ..deps import AdminUser, AppSettings, CurrentUser, DbSession, ReviewerUser
from ..models import Role, ScoreField
from ..schemas.events import DeductionEntry, DeductionRegister, DeductionUpdate
from ..schemas.scores import (
    CollegeImportResult,
    CollegeRecordOut,
    CollegeRecordUpdate,
    ComputeRequest,
    ComputeResult,
    PreviewRequest,
    RankRow,
    ReadinessRow,
    ResolveImportIssue,
    ScoreOut,
    StoredScoreOut,
)
from ..services import college, events, ranking, readiness, school_export, scoring
from ..services.years import get_year, unassigned_students
from .users import read_upload

router = APIRouter(tags=["成绩与核算"])
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.post(
    "/score/preview",
    response_model=ScoreOut,
    summary="即时预估（不保存）",
    description="前端的即时预估一律调用本接口，前端不实现计分逻辑（CLAUDE.md §6）。"
    "分数均为十进制字符串。",
)
def preview(body: PreviewRequest, _: CurrentUser, db: DbSession) -> ScoreOut:
    return ScoreOut.of(scoring.preview(db, body))


@router.post(
    "/years/{year_id}/college-data/import",
    response_model=CollegeImportResult,
    summary="导入学院成绩表",
    description="表头需含“学号”；其余列按关键词识别（与 legacy 表格导入相同），"
    "如“学分绩点”“第二课堂”“体测”“政治素养”等。"
    "思想品德四项的单元格有多个数字时视为评议名单。“能力分”列会被忽略（能力分来自审核通过的申报）。",
)
def import_college_data(
    year_id: int, file: UploadFile, admin: AdminUser, db: DbSession, settings: AppSettings
) -> CollegeImportResult:
    data = read_upload(file, settings.max_upload_bytes)
    return college.import_table(db, admin, year_id, file.filename or "data.xlsx", data)


@router.get(
    "/years/{year_id}/college-data", response_model=list[CollegeRecordOut], summary="学院成绩数据"
)
def list_college_data(
    year_id: int, user: CurrentUser, db: DbSession, username: str | None = None
) -> list[CollegeRecordOut]:
    return [
        CollegeRecordOut.of(r, name)
        for r, name in college.list_records(db, user, year_id, username)
    ]


@router.put(
    "/years/{year_id}/college-data/{username}/{field}",
    response_model=CollegeRecordOut,
    summary="修改单项成绩数据（理由必填）",
)
def update_college_data(
    year_id: int,
    username: str,
    field: ScoreField,
    body: CollegeRecordUpdate,
    admin: AdminUser,
    db: DbSession,
) -> CollegeRecordOut:
    record = college.update_record(db, admin, year_id, username, field, body)
    return CollegeRecordOut.of(record, username)


@router.post("/years/{year_id}/scores/compute", response_model=ComputeResult, summary="核算")
def compute(year_id: int, body: ComputeRequest, admin: AdminUser, db: DbSession) -> ComputeResult:
    computed, changed = scoring.compute_year(db, admin, year_id, body.class_name, body.reason)
    return ComputeResult(computed=computed, changed=changed)


@router.get("/years/{year_id}/scores", response_model=list[StoredScoreOut], summary="核算结果")
def scores(
    year_id: int, user: CurrentUser, db: DbSession, class_name: str | None = None
) -> list[StoredScoreOut]:
    begin_score_snapshot(db)
    results = scoring.stored_scores(db, user, year_id, class_name)
    admin = user.has_role(Role.COLLEGE_ADMIN)
    reviewer = user.has_role(Role.CLASS_REVIEWER) and user.class_for_year(year_id) is not None
    year = get_year(db, year_id)
    checks = readiness.check(
        db,
        year,
        class_name if admin else user.class_for_year(year_id),
        student_id=None if admin or reviewer else user.id,
    )
    issues = {c.student_username: c.issues for c in checks if c.student_username is not None}
    rows = {r.username: r for r in ranking.rank(results, year)}
    return [
        StoredScoreOut(
            issues=issues.get(r.student.username, []),
            student_username=r.student.username,
            student_name=r.student.name,
            class_name=r.student.class_for_year(year_id),
            final_score=rows[r.student.username].final_score,
            gpa=rows[r.student.username].gpa,
            quality_total=rows[r.student.username].quality_total,
            moral_total=rows[r.student.username].moral_total,
            competence_total=rows[r.student.username].competence_total,
            ability_total=rows[r.student.username].ability_total,
            ability_approved_total=rows[r.student.username].ability_approved_total,
            rule_version_id=r.rule_version_id,
            computed_at=r.computed_at,
            detail=r.detail,
        )
        for r in results
    ]


@router.get(
    "/years/{year_id}/scores/readiness",
    response_model=list[ReadinessRow],
    summary="核算缺项与导入待办",
)
def score_readiness(
    year_id: int, user: ReviewerUser, db: DbSession, class_name: str | None = None
) -> list[ReadinessRow]:
    scoring.require_class_access(user, year_id, class_name)
    admin = user.has_role(Role.COLLEGE_ADMIN)
    return readiness.check(
        db,
        get_year(db, year_id),
        class_name if admin else user.class_for_year(year_id),
        show_unmatched=admin,
    )


@router.post(
    "/years/{year_id}/college-data/unmatched/{issue_id}/resolve",
    status_code=204,
    summary="记录未匹配行的复核结论",
)
def resolve_unmatched(
    year_id: int, issue_id: int, body: ResolveImportIssue, admin: AdminUser, db: DbSession
) -> None:
    college.resolve_unmatched(db, admin, year_id, issue_id, body.reason)


@router.get("/scores/deduction-kinds")
def deduction_kinds(_: AdminUser) -> dict[str, tuple[str, str | None]]:
    return events.DEDUCTIONS


@router.get("/years/{year_id}/deductions/{username}")
def get_deductions(year_id: int, username: str, _: AdminUser, db: DbSession) -> DeductionRegister:
    _, register = events.student_register(db, year_id, username)
    return DeductionRegister(
        revision=register.revision if register else 0,
        entries=[DeductionEntry.model_validate(e) for e in register.entries] if register else [],
    )


@router.put("/years/{year_id}/deductions/{username}", status_code=204)
def save_deductions(
    year_id: int, username: str, body: DeductionUpdate, admin: AdminUser, db: DbSession
) -> None:
    events.save_register(db, admin, year_id, username, body)


@router.post(
    "/years/{year_id}/school-export",
    summary="按学校附件 3 导出班级报送表",
    response_class=Response,
    responses={
        200: {
            "content": {"application/vnd.ms-excel": {}},
            "headers": {
                "X-Unassigned-Students": {
                    "description": "该次导出时全学年未归班学生人数",
                    "schema": {"type": "integer"},
                }
            },
        }
    },
)
def export_school(
    year_id: int,
    class_name: str,
    template: UploadFile,
    grades: UploadFile,
    admin: AdminUser,
    db: DbSession,
    settings: AppSettings,
) -> Response:
    begin_score_snapshot(db)
    year = get_year(db, year_id)
    data, warnings = school_export.export(
        db,
        admin,
        year,
        class_name,
        read_upload(template, settings.max_upload_bytes),
        grades.filename or "",
        read_upload(grades, settings.max_upload_bytes),
    )
    filename = quote(f"{year.name}-{class_name}-附件3.xls", safe="")
    return Response(
        data,
        media_type="application/vnd.ms-excel",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-School-Range-Warnings": str(warnings),
            "X-Unassigned-Students": str(
                db.scalar(unassigned_students(year).with_only_columns(func.count()))
            ),
            "Cache-Control": "no-store",
        },
    )


def _ranking(
    year_id: int, user: CurrentUser, db: DbSession, class_name: str | None
) -> list[RankRow]:
    scoring.require_class_access(user, year_id, class_name)
    year = get_year(db, year_id)
    readiness.require_ready(
        db,
        year,
        class_name if user.has_role(Role.COLLEGE_ADMIN) else user.class_for_year(year_id),
    )
    results = scoring.stored_scores(db, user, year_id, class_name)
    return ranking.rank(results, year)


@router.get("/years/{year_id}/rankings", response_model=list[RankRow], summary="班级排名")
def rankings(
    year_id: int, user: ReviewerUser, db: DbSession, class_name: str | None = None
) -> list[RankRow]:
    return _ranking(year_id, user, db, class_name)


@router.get(
    "/years/{year_id}/rankings/export",
    summary="导出排名 Excel",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
)
def export_rankings(
    year_id: int, user: ReviewerUser, db: DbSession, class_name: str | None = None
) -> Response:
    year = get_year(db, year_id)
    data = ranking.export_xlsx(year, _ranking(year_id, user, db, class_name))
    filename = quote(f"{year.name}-综测排名{'-' + class_name if class_name else ''}.xlsx")
    return Response(
        data,
        media_type=_XLSX,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
