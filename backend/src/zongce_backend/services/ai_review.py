"""AI 辅助审核（CLAUDE.md §8 M4）：学院名单与学生申报比对，给出“可快速通过 / 人工复核”的建议。

比对只读、不改分；“可快速通过”的条目必须由审核员批量确认，确认时逐条走正常的审核流程
（写审核记录与审计日志，CLAUDE.md §3 第 4 条）。
"""

import io
from collections import Counter
from threading import Lock

from sqlalchemy import select
from sqlalchemy.orm import Session

from zongce_ai import (
    AiDisabledError,
    AiUnavailableError,
    DeclarationRef,
    ExtractedRecord,
    Route,
    StudentRef,
    extract_award_rows,
    image_extractor,
    match,
)
from zongce_ai.activity_lists import parse_activity_list
from zongce_ai.activity_records import class_key, records_from_entries
from zongce_ai.names import DEFAULT_MAJORS, majors_from, normalize_class
from zongce_ai.providers import AiProvider, image_recognition_available

from ..catalog import CatalogItem, identity_scope
from ..config import Settings
from ..errors import AppError
from ..models import Declaration, DeclarationStatus, ReviewAction, Role, User, UserRole
from ..schemas.ai import (
    AiStatus,
    AwardMatchResult,
    FastTrackConfirm,
    FastTrackItem,
    FastTrackResult,
    MatchSuggestionOut,
)
from ..schemas.declarations import ReviewRequest
from ..tabular import read_table
from . import award_layout
from . import declarations as declaration_service
from .events import DOCUMENT
from .rules import catalog_of
from .years import get_year

_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
_TEXT_SUFFIXES = (".pdf", ".txt")
_PDF_RENDER_LOCK = Lock()  # PDFium 不支持同一进程中多线程同时渲染。


def status(settings: Settings) -> AiStatus:
    return AiStatus(
        provider=settings.ai_provider.value,
        table_matching=True,
        image_recognition=image_recognition_available(settings.ai_provider),
        fast_track_threshold=format(settings.ai_fast_track_threshold, "f"),
    )


def _visible_students(db: Session, user: User) -> list[User]:
    query = select(User).where(
        User.is_active.is_(True), User.role_rows.any(UserRole.role == Role.STUDENT)
    )
    if not user.has_role(Role.COLLEGE_ADMIN):
        if user.class_name is None:
            return []
        query = query.where(User.class_name == user.class_name)
    return list(db.scalars(query))


def _active_students(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User).where(
                User.is_active.is_(True), User.role_rows.any(UserRole.role == Role.STUDENT)
            )
        )
    )


def _ocr(data: bytes, filename: str, provider: AiProvider) -> str:
    try:
        return image_extractor(provider).extract(data, filename)
    except (AiDisabledError, AiUnavailableError) as exc:
        raise AppError(str(exc)) from exc


def read_award_text(
    filename: str,
    data: bytes,
    provider: AiProvider,
    *,
    notes: dict[tuple[int, int], str] | None = None,
    majors: tuple[str, ...] = DEFAULT_MAJORS,
) -> tuple[str, bool]:
    """返回按原页序拼接的名单文字，以及是否使用了 OCR。"""
    if filename.lower().endswith(_IMAGE_SUFFIXES):
        return _ocr(data, filename, provider), True
    if filename.lower().endswith(".txt"):
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                return data.decode(encoding), False
            except UnicodeDecodeError:
                continue
        raise AppError(
            "无法识别文本文件编码，请另存为 UTF-8"
        )  # pragma: no cover - gb18030 几乎都能解码
    import pdfplumber

    pages = []
    scanned = 0
    line_offset = 0
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                if not text.strip() and page.images:
                    if provider is not AiProvider.LOCAL:
                        raise AppError("PDF 有扫描页没有文字层，请启用本机 OCR 或上传文字名单")
                    scanned += 1
                    if scanned > 8:
                        raise AppError("每次最多识别 8 页扫描件，请拆分后上传")
                    x0, y0, x1, y1 = page.mediabox
                    dpi = min(180, 72 * 2600 / max(x1 - x0, y1 - y0, 1))
                    with _PDF_RENDER_LOCK:
                        raster = page.to_image(resolution=dpi, antialias=True).original
                    with io.BytesIO() as png:
                        raster.save(png, format="PNG")
                        text = _ocr(png.getvalue(), "page.png", provider)
                    if not text.strip():
                        raise AppError(f"第 {number} 页扫描件未识别到文字，请检查原页后重试")
                elif text.strip() and notes is not None:
                    for (row, col), caption in award_layout.project_notes(
                        page, text, majors
                    ).items():
                        notes[line_offset + row, col] = caption
                pages.append(text)
                line_offset += text.count("\n") + 1
    except AppError:
        raise
    except Exception as exc:  # pdfplumber 对损坏文件抛出多种异常
        raise AppError("无法读取 PDF 文件") from exc
    combined = "\n".join(pages)
    if not combined.strip():
        raise AppError(f"PDF 没有文字层或未识别到文字（AI_PROVIDER={provider.value}）")
    return combined, scanned > 0


def activity_records_for_text(
    text: str,
    item: CatalogItem,
    students: list[StudentRef],
    context: str,
    *,
    ocr: bool,
    notes: dict[tuple[int, int], str] | None = None,
) -> list[ExtractedRecord]:
    majors = majors_from(s.class_name for s in students if s.class_name)
    entries = parse_activity_list(text, majors, ocr=ocr).entries
    scored = [(o.code, o.name, o.score) for o in item.options]
    records = records_from_entries(
        entries,
        (item.code, scored, item.unit_score),
        students,
        default_level=context.strip() or "院级",
    )
    if notes:
        columns: Counter[int] = Counter()
        for i, record in enumerate(records):
            caption = notes.get((record.row, columns[record.row]))
            if caption:
                records[i] = record.model_copy(update={"project_note": caption})
            columns[record.row] += 1
    return records


def award_match(
    db: Session,
    user: User,
    year_id: int,
    catalog_code: str,
    filename: str,
    data: bytes,
    context: str,
    settings: Settings,
) -> AwardMatchResult:
    """上传学院名单并与待审核申报比对。

    - Excel / CSV：表格名单，按学号匹配（需要有“学号”列）；
    - PDF、TXT 或图片活动名单：按“班级 + 姓名”找学生，按分值定选项（ADR 0007）。
    """
    year = get_year(db, year_id)
    item = catalog_of(year.rule_version).item(catalog_code)
    lower = filename.lower()
    visible = _visible_students(db, user)
    options = [(o.code, o.name) for o in item.options]
    columns: dict[str, str] = {}
    ignored: list[str] = []
    skipped: list[int] = []
    used_ocr = False
    if lower.endswith(_TEXT_SUFFIXES + _IMAGE_SUFFIXES):
        if not item.options and item.unit_score is None:
            raise AppError(f"“{item.name}”需要人工给分，无法按名单比对")
        everyone = _active_students(db)
        refs = [StudentRef(student_id=s.username, name=s.name, class_name=s.class_name)
                for s in everyone]  # fmt: skip
        notes: dict[tuple[int, int], str] = {}
        text, used_ocr = read_award_text(
            filename,
            data,
            settings.ai_provider,
            notes=notes,
            majors=majors_from(s.class_name for s in refs if s.class_name),
        )
        records = activity_records_for_text(text, item, refs, context, ocr=used_ocr, notes=notes)
        if not records:
            raise AppError("没有识别出名单：应包含“活动名称”、等级与分值，以及“班级 姓名”")
        resolvable = everyone
    else:
        if not item.options:
            raise AppError(f"“{item.name}”没有固定的等级选项，无法按名单比对")
        try:
            extraction = extract_award_rows(read_table(filename, data), options, context=context)
        except ValueError as exc:
            raise AppError(str(exc)) from exc
        records = list(extraction.records)
        columns, ignored = extraction.columns, list(extraction.ignored_columns)
        skipped = list(extraction.skipped_rows)
        resolvable = visible

    students = visible
    by_username = {s.username: s for s in students}
    pending = list(
        db.scalars(
            select(Declaration).where(
                Declaration.year_id == year.id,
                Declaration.catalog_code == catalog_code,
                Declaration.status == DeclarationStatus.SUBMITTED,
                Declaration.student_id.in_([s.id for s in students]),
            )
        )
    )
    by_id = {d.id: d for d in pending}
    report = match(
        records,
        [
            DeclarationRef(id=d.id, student_id=d.student.username, option_code=d.option_code)
            for d in pending
        ],
        [StudentRef(student_id=s.username, name=s.name) for s in resolvable],
        threshold=settings.ai_fast_track_threshold,
        verify_projects=(
            year.rule_version.rule_id == DOCUMENT
            and identity_scope(catalog_code) == "campus_activity"
        ),
    )

    hidden: set[str] = set()
    if not user.has_role(Role.COLLEGE_ADMIN):  # 其他班的学生对班级审核员不可见，不逐条显示
        listed = [s.student_id for s in report.suggestions]
        known = set(db.scalars(select(User.username).where(User.username.in_(listed))))
        hidden = known - set(by_username)
        own = class_key(user.class_name)
        for s in report.suggestions:  # 按姓名没找到的：名单写的班级不是本班，也不显示
            code = normalize_class(s.student_id.split(" ")[0]) if " " in s.student_id else None
            if code is not None and class_key(code) != own:
                hidden.add(s.student_id)
    scope = identity_scope(catalog_code) if year.rule_version.rule_id == DOCUMENT else None
    option_names = dict(options)
    rows: list[MatchSuggestionOut] = []
    for s in report.suggestions:
        if s.student_id in hidden:
            continue
        account = by_username.get(s.student_id)
        declaration = by_id.get(s.declaration_id) if s.declaration_id is not None else None
        reasons = list(s.reasons)
        if used_ocr:
            reasons.append("名单经过 OCR，请与原件核对")
        needs_identity = (
            scope
            and declaration
            and (not declaration.event_key or (scope == "competition" and not declaration.work_key))
        )
        if needs_identity:
            reasons.append("请在审核工作台核对并填写事项编号，竞赛还需作品编号")
        route = (
            Route.MANUAL
            if (used_ocr or needs_identity) and s.route is Route.FAST_TRACK
            else s.route
        )
        rows.append(
            MatchSuggestionOut(
                row=s.row,
                student_username=s.student_id,
                student_name=None if account is None else account.name,
                status=s.status,
                route=route,
                confidence=format(s.confidence, "f"),
                declaration_id=s.declaration_id,
                declaration_title=None if declaration is None else declaration.title,
                form_option=s.form_option,
                form_option_name=option_names.get(s.form_option or ""),
                declared_option=s.declared_option,
                declared_option_name=option_names.get(s.declared_option or ""),
                reasons=reasons,
            )
        )
    counts = Counter(r.route.value for r in rows)
    return AwardMatchResult(
        catalog_code=item.code,
        catalog_name=item.name,
        columns=columns,
        ignored_columns=ignored,
        skipped_rows=skipped,
        out_of_scope_rows=len(report.suggestions) - len(rows),
        suggestions=rows,
        unmatched_declaration_ids=list(report.unmatched_declarations),
        counts={route.value: counts[route.value] for route in Route},
    )


def confirm_fast_track(
    db: Session, user: User, year_id: int, body: FastTrackConfirm
) -> FastTrackResult:
    """审核员批量确认“可快速通过”的申报：逐条按“通过”审核，写审核记录与审计日志。"""
    get_year(db, year_id)
    reason = f"与学院名单一致（{body.source}），经 AI 辅助比对后由审核员批量确认"
    items: list[FastTrackItem] = []
    for declaration_id in dict.fromkeys(body.declaration_ids):
        try:
            d = declaration_service.get_declaration(db, declaration_id)
            if d.year_id != year_id:
                raise AppError("申报不属于该学年")
            if d.status != DeclarationStatus.SUBMITTED:
                raise AppError("只能确认待审核的申报")
            declaration_service.review(
                db, user, declaration_id, ReviewRequest(action=ReviewAction.APPROVE, reason=reason)
            )
        except AppError as exc:
            db.rollback()
            items.append(
                FastTrackItem(declaration_id=declaration_id, ok=False, message=exc.message)
            )
        else:
            items.append(FastTrackItem(declaration_id=declaration_id, ok=True, message="已通过"))
    return FastTrackResult(approved=sum(i.ok for i in items), items=items)
