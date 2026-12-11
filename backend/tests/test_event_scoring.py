import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from typing import Any

import openpyxl
import pytest
import xlrd  # type: ignore[import-untyped]
import xlwt  # type: ignore[import-untyped]
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend_helpers import API, CATALOG, REPO_ROOT, World, make_user, upload, xlsx
from zongce_backend.errors import AppError
from zongce_backend.models import AcademicYear, AuditLog, Declaration, Role, ScoreResult, YearClass
from zongce_backend.schemas.events import DeductionEntry
from zongce_backend.services.events import deduction_lines
from zongce_backend.services.rules import create_rule_version
from zongce_backend.services.school_export import HEADERS


def test_sanction_replaces_larger_inspection_only_for_same_incident() -> None:
    def entry(key: str, kind: str, points: str | None = None) -> DeductionEntry:
        return DeductionEntry(incident=key, kind=kind, points=points, source="合成通报")

    rows = deduction_lines(
        [entry("A", "inspection", "8"), entry("A", "warning"), entry("B", "inspection", "3")]
    )
    assert sum(Decimal(row["counted"]) for row in rows) == Decimal("8")
    assert rows[0]["counted"] == "0"


@pytest.fixture
def document_year(db: Session, world: World) -> str:
    content = json.loads((REPO_ROOT / "rules/ujn-2020-023.json").read_text("utf8"))
    version = create_rule_version(db, None, content, CATALOG)
    year = db.get(AcademicYear, world.year_id)
    assert year
    year.rule_version_id = version.id
    db.commit()
    return f"{API}/years/{year.id}"


def test_event_workflow(client: TestClient, world: World, document_year: str) -> None:
    root = document_year
    account = "TEST0101"
    cls = "测试B班"
    ledger = f"{root}/deductions/{account}"
    entries = [
        {"incident": "A", "kind": "inspection", "points": "8", "source": "合成三查通报"},
        {"incident": "A", "kind": "warning", "source": "合成校级通报"},
    ]
    change = {"revision": 0, "reason": "核定原件", "entries": entries}
    assert client.put(ledger, headers=world.reviewer, json=change).status_code == 403
    assert client.put(ledger, headers=world.admin, json=change).status_code == 204
    assert client.put(ledger, headers=world.admin, json=change).status_code == 409
    assert client.get(ledger, headers=world.admin).json()["revision"] == 1
    raw = [
        [
            "学号",
            "学年平均学分绩点",
            "政治素养",
            "品德修养",
            "纪律观念",
            "诚信评价",
            "第二课堂",
            "公益劳动",
            "体测",
            "宿舍检查",
            "思想品德附减分",
        ],
        [account, "3.6", "8", "8", "5", "4", "9.5", "12", "60", "59.99", "5"],
    ]
    assert (
        client.post(
            f"{root}/college-data/import", headers=world.admin, files=upload("合成.xlsx", xlsx(raw))
        ).status_code
        == 200
    )

    def award(code: str, option: str, event: str, work: str | None = None) -> int:
        created = client.post(
            f"{API}/declarations",
            headers=world.s3,
            json={
                "year_id": world.year_id,
                "catalog_code": code,
                "option_code": option,
                "title": "合成项目",
            },
        ).json()
        item = f"{API}/declarations/{created['id']}"
        assert client.post(item + "/submit", headers=world.s3).is_success
        review = {"action": "approve", "reason": "复核合成材料"}
        assert client.post(item + "/review", headers=world.admin, json=review).status_code == 400
        assert client.post(
            item + "/review", headers=world.admin, json=dict(review, event_key=event, work_key=work)
        ).is_success
        return int(created["id"])

    low = award("honor_college", "college", "荣誉A")
    high = award("honor_university", "excellent", "荣誉Ａ")
    race = award("competition", "college_1", "赛事1", "作品A")
    award("competition", "c1_national_1", "赛事2", "作品A")

    def compute() -> None:
        assert client.post(
            f"{root}/scores/compute", headers=world.admin, json={"class_name": cls}
        ).is_success

    def ready() -> list[object]:
        rows: list[object] = client.get(
            f"{root}/scores/readiness", headers=world.admin, params={"class_name": cls}
        ).json()
        return rows

    compute()
    assert ready() == []
    snap = client.get(f"{root}/scores", headers=world.s3).json()[0]
    assert snap["moral_total"] == "20.0000"
    assert snap["ability_total"] == "43.0000"
    rows = {r["id"]: r for r in snap["detail"]["ability"]["declarations"]}
    assert rows[low]["superseded_by"] == [high]
    assert rows[race]["superseded_by"]
    assert [r["counted"] for r in snap["detail"]["deductions"]] == ["0", "5"]
    change["revision"] = 1
    entries[1]["source"] = "合成更正文号"
    assert client.put(ledger, headers=world.admin, json=change).is_success
    assert ready()
    compute()
    assert ready() == []
    entries.pop()
    assert client.put(ledger, headers=world.admin, json={**change, "revision": 2}).is_success
    compute()
    assert "合计不一致" in str(ready())


def test_document_reviews_and_export(
    client: TestClient, world: World, document_year: str, db: Session
) -> None:
    root = document_year
    cls = {"class_name": "测试B班"}
    catalog = client.get(root + "/catalog", headers=world.s3).json()
    service_item = next(i for i in catalog["items"] if i["code"] == "public_service_extra")
    assert "基础 10 次以外" in service_item["notes"]

    def submit(code: str, **kwargs: object) -> str:
        created = client.post(
            f"{API}/declarations",
            headers=world.s3,
            json={"year_id": world.year_id, "catalog_code": code, "title": "合成材料", **kwargs},
        )
        assert created.is_success, created.text
        path = f"{API}/declarations/{created.json()['id']}"
        assert client.post(path + "/submit", headers=world.s3).is_success
        return path + "/review"

    def review(url: str, action: str = "approve", **kwargs: object) -> int:
        return client.post(
            url, headers=world.admin, json={"action": action, "reason": "复核合成原件", **kwargs}
        ).status_code

    def load(rows: list[list[object]]) -> None:
        assert client.post(
            root + "/college-data/import",
            headers=world.admin,
            files=upload("合成.xlsx", xlsx(rows)),
        ).is_success

    def compute() -> dict[str, object]:
        assert client.post(root + "/scores/compute", json=cls, headers=world.admin).is_success
        row: dict[str, object] = client.get(root + "/scores", headers=world.s3).json()[0]
        return row

    dorm = submit("dorm_inspection", option_code="above_90")
    service = submit("public_service_extra", quantity=2)
    assert review(dorm) == 400
    load(
        [
            [
                "学号",
                "学年平均学分绩点",
                "政治素养",
                "品德修养",
                "纪律观念",
                "诚信评价",
                "第二课堂",
                "公益劳动",
                "体测",
                "宿舍检查",
            ],
            ["TEST0101", 3, 8, 8, 5, 4, 9.5, 8, 60, 89],
        ]
    )
    assert review(dorm) == 400
    assert review(service) == 400
    load([["学号", "公益劳动", "宿舍检查"], ["TEST0101", 12, 90]])
    assert review(dorm, "adjust", score="8") == 400
    assert review(dorm) == 200
    # 旧系统已批准的错分，升级后也需重新检查。
    stale = db.get(Declaration, int(dorm.split("/")[-2]))
    assert stale is not None
    stale.approved_score = Decimal(8)
    db.commit()
    provisional = compute()
    assert provisional["ability_total"] == "0.0000"
    assert "应计" in str(provisional["issues"])
    assert review(dorm, "adjust", facts={"option_code": "above_90"}) == 200
    duplicate = submit("dorm_inspection", option_code="above_90")
    assert review(duplicate) == 400
    assert review(duplicate, "reject") == 200
    load([["学号", "公益劳动"], ["TEST0101", 11], ["TEST0101", 12]])
    assert review(service) == 400
    load([["学号", "公益劳动"], ["TEST0101", 12]])
    assert review(service) == 200
    assert review(service) == 200
    extra = submit("public_service_extra", quantity=1)
    assert review(extra) == 400
    assert review(extra, "reject") == 200
    race = submit("competition", option_code="college_1")
    assert review(race, "adjust", score="40", event_key="A", work_key="A") == 400
    assert (
        review(race, "adjust", facts={"option_code": "c1_national_1"}, event_key="A", work_key="A")
        == 200
    )
    assert (
        review(submit("competition", option_code="c2_national_3"), event_key="B", work_key="B")
        == 200
    )
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "declaration.correct_facts"))
    assert entry
    assert entry.before
    assert "college_1" in entry.before
    assert entry.after
    assert "c1_national_1" in entry.after
    snap = compute()
    # 旧库在该列写封顶前的数值。读取历史快照应使用当时实际计入的引擎分项。
    snapshot = db.scalar(select(ScoreResult).where(ScoreResult.year_id == world.year_id))
    assert snapshot
    snapshot.ability_total = Decimal(58)
    db.commit()
    snap = client.get(root + "/scores", headers=world.s3).json()[0]
    assert snap["ability_approved_total"] == "58.0000"
    assert snap["ability_total"] == "50.0000"
    export = client.get(root + "/rankings/export", headers=world.admin, params=cls)
    assert export.is_success, export.text[:400] if not export.is_success else ""
    sheet = openpyxl.load_workbook(io.BytesIO(export.content)).worksheets[0]
    cells = dict(zip((c.value for c in sheet[1]), sheet[2], strict=True))
    assert cells["能力分审核合计"].value == 58
    assert cells["能力分实际计入"].value == 50
    load([["学号", "公益劳动", "宿舍检查"], ["TEST0101", 8, 89]])
    snap = compute()
    assert "公益劳动" in str(snap["issues"])
    assert "宿舍" in str(snap["issues"])
    assert client.get(root + "/rankings/export", headers=world.admin, params=cls).status_code == 409
    load([["学号", "综合素质总分"], ["TEST0101", 80]])
    direct = compute()
    assert direct["ability_total"] == "0.0000"
    assert direct["ability_approved_total"] == "58.0000"


def test_competing_service_reviews(client: TestClient, world: World, document_year: str) -> None:
    load = client.post(
        document_year + "/college-data/import",
        headers=world.admin,
        files=upload("合成.xlsx", xlsx([["学号", "公益劳动"], ["TEST0101", 11]])),
    )
    assert load.is_success
    ids = []
    for title in ("活动甲", "活动乙"):
        created = client.post(
            f"{API}/declarations",
            headers=world.s3,
            json={
                "year_id": world.year_id,
                "catalog_code": "public_service_extra",
                "quantity": 1,
                "title": title,
            },
        )
        url = f"{API}/declarations/{created.json()['id']}"
        assert client.post(url + "/submit", headers=world.s3).is_success
        ids.append(url)
    start = Barrier(2)

    def approve(url: str) -> int:
        start.wait(timeout=8)
        return client.post(
            url + "/review", headers=world.admin, json={"action": "approve", "reason": "核实活动"}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(approve, ids)) == [200, 400]


def test_document_discretionary_bounds(
    client: TestClient, world: World, document_year: str
) -> None:
    data = {"year_id": world.year_id, "catalog_code": "national_arts_sports", "title": "合成比赛"}
    created = client.post(f"{API}/declarations", headers=world.s3, json=data)
    url = f"{API}/declarations/{created.json()['id']}"
    assert client.post(url + "/submit", headers=world.s3).is_success
    for score, status in [("9", 400), ("21", 400), ("26", 400), ("20", 200), ("25", 200)]:
        answer = client.post(
            url + "/review",
            headers=world.admin,
            json={"action": "adjust", "score": score, "reason": "核实赛事名次或破纪录证明"},
        )
        assert answer.status_code == status


def _school_template() -> bytes:
    if path := os.getenv("ZONGCE_TEST_SCHOOL_TEMPLATE"):
        return Path(path).read_bytes()
    book = xlwt.Workbook()
    sheet = book.add_sheet("导入模板")
    for col, header in enumerate(HEADERS):
        sheet.write(0, col, header)
    lookup = book.add_sheet("对应字典表")
    for row, values in enumerate(
        [
            ["学年", "", "体质测试总评等级", ""],
            ["2025-2026", "12", "优秀", "1"],
            ["", "", "良好", "2"],
            ["", "", "及格", "3"],
            ["", "", "不及格", "4"],
            ["", "", "免测", "5"],
        ]
    ):
        for col, v in enumerate(values):
            lookup.write(row, col, v)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_school_report(client: TestClient, world: World, document_year: str, db: Session) -> None:
    root = document_year
    raw = [
        ["学号", "学年平均学分绩点", "综合素质总分", "体测", "公益劳动"],
        ["TEST0101", "3.6", "90", "89", "0"],
    ]
    assert client.post(
        f"{root}/college-data/import", headers=world.admin, files=upload("合成.xlsx", xlsx(raw))
    ).is_success
    assert client.post(
        f"{root}/scores/compute", headers=world.admin, json={"class_name": "测试B班"}
    ).is_success
    # 当期学籍转到 A 班后，旧学年按 B 班重算并导出。
    students = client.get(f"{API}/users", headers=world.admin).json()
    uid = next(s["id"] for s in students if s["username"] == "TEST0101")
    assert client.patch(
        f"{API}/users/{uid}", headers=world.admin, json={"class_name": "测试A班"}
    ).is_success
    assert (
        client.post(
            f"{root}/scores/compute", headers=world.admin, json={"class_name": "测试B班"}
        ).json()["computed"]
        == 1
    )
    prior = client.get(
        f"{root}/scores", headers=world.admin, params={"class_name": "测试B班"}
    ).json()
    assert [(s["student_username"], s["class_name"]) for s in prior] == [("TEST0101", "测试B班")]
    published = client.post(
        f"{root}/publications", headers=world.admin, json={"class_name": "测试B班"}
    )
    assert published.is_success
    snapshot = published.json()
    assert client.patch(
        f"{root}/status", headers=world.admin, json={"status": "reviewing"}
    ).is_success
    held = client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"})
    assert held.status_code == 409
    assert {r["student_username"] for r in held.json()["error"]["details"]} == {
        "TEST0001",
        "TEST0002",
        "TEST0003",
    }
    a_inputs = [
        raw[0],
        *[[name, "3", "80", "78", "0"] for name in ("TEST0001", "TEST0002", "TEST0003")],
    ]
    assert not client.post(
        f"{root}/college-data/import",
        headers=world.admin,
        files=upload("合成甲.xlsx", xlsx(a_inputs)),
    ).json()["errors"]
    assert client.post(
        f"{root}/scores/compute", headers=world.admin, json={"class_name": "测试A班"}
    ).is_success
    assert client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"}).is_success
    assert client.patch(
        f"{API}/users/{uid}",
        headers=world.admin,
        json={"is_active": False, "roles": ["class_reviewer"]},
    ).is_success
    assert client.get(f"{root}/scores", headers=world.s3).status_code == 401
    archived = client.get(f"{root}/scores", headers=world.admin, params={"class_name": "测试B班"})
    assert archived.json() == prior
    assert all(
        row["class_name"] == "测试A班"
        for row in client.get(f"{root}/scores", headers=world.reviewer).json()
    )
    regular = client.get(
        f"{root}/rankings/export", headers=world.admin, params={"class_name": "测试B班"}
    )
    ws = openpyxl.load_workbook(io.BytesIO(regular.content)).worksheets[0]
    assert (ws.max_row, ws["A2"].value, ws["C2"].value) == (2, "测试B班", "TEST0101")
    url = f"{root}/school-export"
    files = {
        "template": ("附件3.xls", _school_template()),
        "grades": ("等级.csv", "学号,体质测试总评等级\nTEST0101,良好".encode()),
    }
    query = {"class_name": "测试B班"}
    assert client.post(url, headers=world.reviewer, params=query, files=files).status_code == 403
    out = client.post(url, headers=world.admin, params=query, files=files)
    assert out.status_code == 200, out.text[:500] if not out.is_success else ""
    assert out.headers["X-School-Range-Warnings"] == "1"
    assert out.headers["X-Unassigned-Students"] == "0"
    book = xlrd.open_workbook(file_contents=out.content)
    sheet = book.sheet_by_name("导入模板")
    assert tuple(sheet.row_values(0)) == HEADERS
    assert sheet.row_values(1) == ["12", "TEST0101", "测试TEST0101", 1.125, 2.7, 3.825, "2", 89, 0]
    assert [c.ctype for c in sheet.row(1)] == [1, 1, 1, 2, 2, 2, 1, 2, 2]
    assert book.sheet_by_name("对应字典表").row_values(1)[2:] == ["优秀", "1"]
    files["grades"] = (
        "等级.csv",
        "学号,体质测试总评等级,体质测试总评分数\nTEST0101,良好,88".encode(),
    )
    assert client.post(url, headers=world.admin, params=query, files=files).status_code == 409
    files["grades"] = ("等级.csv", "学号,体质测试总评等级".encode())
    assert client.post(url, headers=world.admin, params=query, files=files).status_code == 409

    correction = {"class_name": "历史核定班", "reason": "学院留存的该学年纸质名册第六行"}
    path = f"{root}/classes/TEST0101"
    assert client.put(path, headers=world.reviewer, json=correction).status_code == 403
    assert (
        client.put(path, headers=world.admin, json={**correction, "reason": " "}).status_code == 422
    )
    assert client.put(path, headers=world.admin, json=correction).is_success
    assert client.get(f"{root}/scores", headers=world.admin, params=query).json() == []
    new_query = {"class_name": correction["class_name"]}
    corrected = client.get(f"{root}/scores", headers=world.admin, params=new_query).json()
    assert corrected == [{**prior[0], **new_query}]
    publication = client.get(f"{API}/publications/{snapshot['id']}", headers=world.admin)
    assert publication.json()["rows"] == snapshot["rows"]
    assert publication.json()["class_name"] == "测试B班"
    assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).status_code == 400
    files["grades"] = ("等级.csv", "学号,体质测试总评等级\nTEST0101,良好".encode())
    moved = client.post(url, headers=world.admin, params=new_query, files=files)
    assert moved.is_success, moved.text[:200] if not moved.is_success else ""
    assert xlrd.open_workbook(file_contents=moved.content).sheets()[0].row_values(
        1
    ) == sheet.row_values(1)

    # 模拟旧版允许关账但未保存该学生成绩的历史档案。
    other = next(s["id"] for s in students if s["username"] == "TEST0002")
    missing = db.scalars(
        select(ScoreResult).where(
            ScoreResult.year_id == world.year_id, ScoreResult.student_id == other
        )
    ).one()
    db.delete(missing)
    db.commit()
    assert client.patch(
        f"{API}/users/{other}", headers=world.admin, json={"is_active": False}
    ).is_success
    checks = client.get(
        f"{root}/scores/readiness", headers=world.admin, params={"class_name": "测试A班"}
    )
    assert any(
        r["student_username"] == "TEST0002" and "尚未核算" in r["issues"] for r in checks.json()
    )


def test_unassigned_students_and_school_export(
    client: TestClient, world: World, document_year: str, db: Session
) -> None:
    root = document_year
    student = make_user(db, "TESTX01", Role.STUDENT)
    make_user(db, "TADMIN2", Role.COLLEGE_ADMIN)
    endpoint = f"{root}/unassigned-students"
    assert client.get(endpoint, headers=world.reviewer).status_code == 403
    assert client.get(endpoint, headers=world.s1).status_code == 403
    assert client.get(endpoint, headers=world.admin).json() == [
        {"username": student.username, "name": student.name}
    ]
    raw: list[list[object]] = [
        ["学号", "学年平均学分绩点", "综合素质总分", "体测", "公益劳动"],
        ["TEST0101", 3, 80, 72, 0],
        ["TESTX01", 3, 80, 72, 0],
    ]
    assert not client.post(
        f"{root}/college-data/import", headers=world.admin, files=upload("表.xlsx", xlsx(raw))
    ).json()["errors"]
    assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).is_success
    files = {
        "template": ("附件3.xls", _school_template()),
        "grades": ("等级.csv", "学号,体质测试总评等级\nTEST0101,及格\nTESTX01,及格".encode()),
    }

    def exported(count: int) -> list[str]:
        response = client.post(
            f"{root}/school-export",
            headers=world.admin,
            params={"class_name": "测试B班"},
            files=files,
        )
        assert response.status_code == 200
        assert response.headers["X-Unassigned-Students"] == str(count)
        return list(
            xlrd.open_workbook(file_contents=response.content).sheets()[0].col_values(1)[1:]
        )

    assert exported(1) == ["TEST0101"]
    assert client.patch(
        f"{root}/status", headers=world.admin, json={"status": "reviewing"}
    ).is_success
    assert client.patch(
        f"{API}/users/{student.id}", headers=world.admin, json={"is_active": False}
    ).is_success
    # 已停用但有当年成绩的学生也会被归档，导出提示和关账都应包含此人。
    assert exported(1) == ["TEST0101"]
    held = client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"})
    assert held.status_code == 409
    assert any(
        row["student_username"] == "TESTX01" and "学年综测归属班级待核定" in row["issues"]
        for row in held.json()["error"]["details"]
    )
    assert not db.scalars(select(YearClass).where(YearClass.archived_student.is_(True))).all()
    assert client.patch(
        f"{API}/users/{student.id}", headers=world.admin, json={"is_active": True}
    ).is_success
    assert client.put(
        f"{root}/classes/TESTX01",
        headers=world.admin,
        json={"class_name": "测试B班", "reason": "学年名册核定"},
    ).is_success
    assert client.get(endpoint, headers=world.admin).json() == []
    assert exported(0) == ["TEST0101", "TESTX01"]


def test_close_lists_unmatched_rows_stale_scores_and_invalid_report_counts(
    client: TestClient, world: World, document_year: str
) -> None:
    root = document_year
    header = ["学号", "学年平均学分绩点", "综合素质总分", "体测", "公益劳动"]
    students = ["TEST0001", "TEST0002", "TEST0003", "TEST0101"]

    def load(rows: list[list[object]]) -> None:
        assert client.post(
            f"{root}/college-data/import",
            headers=world.admin,
            files=upload("来源.xlsx", xlsx([header, *rows])),
        ).is_success

    load([[name, 3, 80, 71, 0] for name in students])
    assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).is_success
    load([["TEST0002", 4, 80, 71, 0], ["TEST0101", 3, 80, 71, 1.5], ["UNKNOWN", 3, 80, 71, 0]])
    assert client.patch(
        f"{root}/status", headers=world.admin, json={"status": "reviewing"}
    ).is_success
    result = client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"})
    assert result.status_code == 409
    rows = {r["student_username"]: r for r in result.json()["error"]["details"]}
    assert set(rows) == {None, "TEST0002", "TEST0101"}
    assert "批次 #" in rows[None]["issues"][0]
    assert "资料已变更，请重新核算" in rows["TEST0002"]["issues"]
    assert "报送的公益劳动次数须为非负整数" in rows["TEST0101"]["issues"]
    unmatched = rows[None]["unmatched_id"]
    assert client.post(
        f"{root}/college-data/unmatched/{unmatched}/resolve",
        headers=world.admin,
        json={"reason": "原件确认属于其他学年"},
    ).is_success
    load([["TEST0101", 3, 80, 71, 1]])
    assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).is_success
    assert client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"}).is_success


@pytest.mark.parametrize("already_computed", [True, False], ids=["saved-score", "first-compute"])
def test_disabled_year_student_can_be_corrected_and_reported(
    client: TestClient, world: World, document_year: str, db: Session, already_computed: bool
) -> None:
    root = document_year
    accounts = ["TEST0001", "TEST0002", "TEST0003", "TEST0101"]
    target = accounts[-1]
    query = {"class_name": "测试B班"}

    def imported(rows: list[list[object]]) -> dict[str, Any]:
        response = client.post(
            f"{root}/college-data/import",
            headers=world.admin,
            files=upload("学年合成.xlsx", xlsx(rows)),
        )
        assert response.is_success
        return dict(response.json())

    def compute(body: dict[str, str]) -> int:
        response = client.post(f"{root}/scores/compute", headers=world.admin, json=body)
        assert response.is_success
        return int(response.json()["computed"])

    def report() -> list[object]:
        response = client.post(
            f"{root}/school-export",
            headers=world.admin,
            params=query,
            files={
                "template": ("附件3.xls", _school_template()),
                "grades": ("等级.csv", f"学号,体质测试总评等级\n{target},及格".encode()),
            },
        )
        assert response.is_success
        sheet = xlrd.open_workbook(file_contents=response.content).sheets()[0]
        assert sheet.nrows == 2
        return list(sheet.row_values(1))

    inputs: list[list[object]] = [
        ["学号", "学年平均学分绩点", "综合素质总分", "体测", "公益劳动"],
        *[[name, 3, 80, 75, 0] for name in accounts],
    ]
    assert not imported(inputs)["errors"]
    assert compute({"class_name": "测试A班"}) == 3
    if already_computed:
        assert compute(query) == 1
    users = client.get(f"{API}/users", headers=world.admin).json()
    uid = next(u["id"] for u in users if u["username"] == target)
    other = next(u["id"] for u in users if u["username"] == accounts[1])
    assert client.patch(
        f"{API}/users/{other}", headers=world.admin, json={"name": f"测试{target}"}
    ).is_success
    outsider = make_user(db, "NOYEAR01", Role.STUDENT, class_name="测试B班")
    for user_id in (uid, outsider.id):
        assert client.patch(
            f"{API}/users/{user_id}",
            headers=world.admin,
            json={"is_active": False, "roles": ["class_reviewer"]},
        ).is_success
    assert client.patch(
        f"{root}/status", headers=world.admin, json={"status": "reviewing"}
    ).is_success
    assert client.get(f"{root}/scores", headers=world.s3).status_code == 401
    if already_computed:
        assert report()[1] == target
    fix = {"value": "4", "reason": "核对学年原件"}
    assert client.put(f"{root}/college-data/{target}/gpa", headers=world.admin, json=fix).is_success
    assert (
        client.put(f"{root}/college-data/NOYEAR01/gpa", headers=world.admin, json=fix).status_code
        == 404
    )
    assert not imported([["学号", "体测"], [target, 76]])["errors"]
    assert not imported([["班级", "姓名", "公益劳动"], ["测试B班", f"测试{target}", 2]])["errors"]
    held = client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"})
    assert held.status_code == 409
    assert [row["student_username"] for row in held.json()["error"]["details"]] == [target]
    assert compute(query) == 1
    assert client.get(f"{root}/deductions/{target}", headers=world.admin).is_success
    published = client.post(f"{root}/publications", headers=world.admin, json=query)
    assert published.is_success
    assert [row["username"] for row in published.json()["rows"]] == [target]
    before = report()
    assert (before[1], before[4], before[7], before[8]) == (target, 3, 76, 2)
    assert client.patch(f"{root}/status", headers=world.admin, json={"status": "closed"}).is_success
    assert report() == before
    next_year = client.post(
        f"{API}/years",
        headers=world.admin,
        json={"name": "2026-2027", "rule_version_id": world.rule_version_id},
    )
    other_root = f"{API}/years/{next_year.json()['id']}"
    assert (
        client.put(
            f"{other_root}/college-data/{target}/gpa", headers=world.admin, json=fix
        ).status_code
        == 404
    )
    assert (
        client.put(f"{root}/college-data/{target}/gpa", headers=world.admin, json=fix).status_code
        == 400
    )
    assert client.get(f"{root}/scores", headers=world.s3).status_code == 401


def test_deduction_invalid_or_duplicate() -> None:
    cases: list[list[tuple[str, str, str | None]]] = [
        [("A", "warning", "7")],
        [("A", "online", "4.99")],
        [("A", "inspection", None)],
        [("A", "absence", None), ("Ａ", "absence", None)],
        [("A", "inspection", "3"), ("A", "college_notice", None)],
        [("A", "warning", None), ("A", "demerit", None)],
    ]
    for entries in cases:
        with pytest.raises(AppError):
            deduction_lines(
                [DeductionEntry(incident=i, kind=k, points=p, source="合成") for i, k, p in entries]
            )


def test_elective_annual_review(client: TestClient, world: World, document_year: str) -> None:
    root = document_year

    def course(rows: list[list[object]]) -> dict[str, Any]:
        result = client.post(
            root + "/college-data/import",
            headers=world.admin,
            files=upload(
                "学年通选课成绩.xlsx",
                xlsx(
                    [
                        [
                            "学号",
                            "算术平均分",
                            "学分加权平均分",
                            "学分加权平均分排名",
                            "平均学分绩点",
                        ],
                        *rows,
                    ]
                ),
            ),
        )
        assert result.is_success, result.text
        body: dict[str, Any] = result.json()
        return body

    def submit(tier: str) -> str:
        item = client.post(
            f"{API}/declarations",
            headers=world.s3,
            json={
                "year_id": world.year_id,
                "catalog_code": "elective_course",
                "option_code": tier,
                "title": "学年通选课",
            },
        ).json()
        path = f"{API}/declarations/{item['id']}"
        assert client.post(path + "/submit", headers=world.s3).is_success
        return path + "/review"

    first = submit("above_90")

    def review(path: str, **extra: object) -> int:
        body = {"action": "approve", "reason": "按教务学年加权平均分核对", **extra}
        return client.post(path, headers=world.admin, json=body).status_code

    assert review(first) == 400
    result = course([["TEST0101", 91, 89.9999, 1, 3]])
    assert result["mapped_columns"] == {"学分加权平均分": "elective_average"}
    assert review(first) == 400
    assert review(first, action="adjust", facts={"option_code": "above_80"}) == 200
    assert review(first) == 200
    assert review(submit("above_80")) == 400
    course([["TEST0101", 91, 58, 1, 3]])
    assert client.post(
        root + "/scores/compute", headers=world.admin, json={"class_name": "测试B班"}
    ).is_success
    snapshot = client.get(root + "/scores", headers=world.s3).json()[0]
    assert snapshot["ability_approved_total"] == "2.0000"
    assert snapshot["ability_total"] == "0.0000"
    assert "不足 60" in str(snapshot["issues"])
    for bad in ("未修", "暂定90", -1, 101):
        assert course([["TEST0101", 90, bad, 1, 4]])["errors"]
        assert review(first) == 400
    assert course([["TEST0101", 90, 80, 1, 3], ["TEST0101", 90, 90, 1, 3]])["errors"]
    assert review(first) == 400
    for average, tier in (
        (59.9999, None),
        (60, "above_60"),
        (70, "above_70"),
        (80, "above_80"),
        (90, "above_90"),
        (100, "above_90"),
    ):
        course([["TEST0101", 99, average, 1, 3]])
        assert review(first, action="adjust", facts={"option_code": tier or "above_60"}) == (
            400 if tier is None else 200
        )


def test_campus_activity_repeats(
    client: TestClient, world: World, document_year: str, db: Session
) -> None:
    def item(code: str, **facts: object) -> str:
        path = f"{API}/declarations"
        body = {"year_id": world.year_id, "title": "测试活动", "catalog_code": code, **facts}
        created = client.post(path, json=body, headers=world.s3)
        assert created.is_success
        path += f"/{created.json()['id']}"
        assert client.post(path + "/submit", headers=world.s3).is_success
        return path

    def approve(path: str, event: str | None) -> int:
        return client.post(
            path + "/review",
            headers=world.admin,
            json={"action": "approve", "reason": "按活动名单核对", "event_key": event},
        ).status_code

    def compute() -> dict[str, Any]:
        assert client.post(
            document_year + "/scores/compute", headers=world.admin, json={"class_name": "测试B班"}
        ).is_success
        row: dict[str, Any] = client.get(document_year + "/scores", headers=world.s3).json()[0]
        return row

    first = item("campus_culture_award", option_code="college_1")
    assert approve(first, None) == 400
    assert approve(first, "项目甲") == 200
    assert approve(item("campus_culture_award", option_code="college_1"), "项目甲") == 200
    assert approve(item("campus_participation", quantity=1), "项目甲") == 200
    assert approve(item("campus_participation", quantity=1), "项目乙") == 200
    assert approve(item("campus_participation", quantity=2), "项目丙") == 400
    row = compute()
    assert row["ability_approved_total"] == "4.4000"
    assert row["ability_total"] == "2.2000"
    historic = db.get(Declaration, int(first.rsplit("/", 1)[1]))
    assert historic is not None
    historic.event_key = None
    db.commit()
    row = compute()
    assert row["ability_total"] == "2.2000"
    assert "缺少经审核" in str(row["issues"])
