"""学年归属和到梦空间学年截止日期的接口回归。"""

import json
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend_helpers import API, CATALOG, REPO_ROOT, World, upload, xlsx
from zongce_backend.models import AcademicYear, AuditLog
from zongce_backend.services.rules import create_rule_version


def test_credit_cutoff_accepts_early_end_and_holds_late_total(
    client: TestClient, world: World, db: Session
) -> None:
    rule = json.loads((REPO_ROOT / "rules/ujn-2020-023.json").read_text("utf8"))
    version = create_rule_version(db, None, rule, CATALOG)
    year = db.get(AcademicYear, world.year_id)
    assert year
    year.rule_version_id = version.id
    db.commit()
    root = f"{API}/years/{year.id}"
    header: list[object] = ["学号", "参与结束时间", "积分总和", "公益劳动"]

    def submit(rows: list[list[object]]) -> dict:  # type: ignore[type-arg]
        resp = client.post(
            f"{root}/college-data/import",
            files=upload("原表.xlsx", xlsx(rows)),
            headers=world.admin,
        )
        assert resp.is_success, resp.text
        return resp.json()  # type: ignore[no-any-return]

    result = submit(
        [
            header,
            ["TEST0002", "2026-06-30", 5, 3],
            ["TEST0003", datetime(2026, 8, 31, 23, 59), 6, 1],
        ]
    )
    assert not result["errors"]
    assert result["changed"] == 4
    for day in ("2026-09-01", "2026-09-09", "", "2026-02-30"):
        result = submit([header, ["TEST0002", day, 9, 4]])
        assert len(result["errors"]) == 1
        assert (
            "参与结束日期" in result["errors"][0]["message"]
            or "早于 2026-09-01" in result["errors"][0]["message"]
        )
        assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).is_success
        score = client.get(f"{root}/scores", headers=world.s1).json()[0]
        assert score["detail"]["inputs"].get("second_classroom") is None
    assert submit([["学号", "积分总和"], ["TEST0002", 9]])["errors"]
    assert not submit([header, ["TEST0002", "2026/8/30", 8, 4]])["errors"]
    assert client.post(f"{root}/scores/compute", headers=world.admin, json={}).is_success
    score = client.get(f"{root}/scores", headers=world.s1).json()[0]
    assert score["detail"]["inputs"]["second_classroom"] == "8"


def test_transfer_keeps_review_scope_and_new_year_uses_new_class(
    client: TestClient, world: World, db: Session
) -> None:
    old = f"{API}/years/{world.year_id}"
    decl = client.post(
        f"{API}/declarations",
        headers=world.s1,
        json={
            "year_id": world.year_id,
            "catalog_code": "campus_culture_award",
            "option_code": "college_1",
            "title": "测试奖项",
        },
    ).json()["id"]
    users = client.get(f"{API}/users", headers=world.admin).json()
    uid = next(s["id"] for s in users if s["username"] == "TEST0002")
    assert client.patch(
        f"{API}/users/{uid}", headers=world.admin, json={"class_name": "测试B班"}
    ).is_success
    own = f"{old}/classes/TEST0002"
    assert client.get(own, headers=world.admin).json() == {"class_name": "测试A班"}
    assert client.get(own, headers=world.reviewer).status_code == 403
    decl_url = f"{API}/declarations/{decl}"
    assert client.get(decl_url, headers=world.reviewer).json()["class_name"] == "测试A班"
    new_id = client.post(
        f"{API}/years",
        headers=world.admin,
        json={"name": "2026-2027", "rule_version_id": world.rule_version_id},
    ).json()["id"]
    new = f"{API}/years/{new_id}/classes/TEST0002"
    assert client.get(new, headers=world.admin).json() == {"class_name": "测试B班"}
    body = {"class_name": "核定甲班", "reason": "学年班级名册第 4 行"}
    assert client.put(own, headers=world.reviewer, json=body).status_code == 403
    assert client.put(own, headers=world.admin, json=body).json() == {"class_name": "核定甲班"}
    assert client.put(own, headers=world.admin, json=body).is_success
    assert client.get(decl_url, headers=world.reviewer).status_code == 404
    assert client.get(new, headers=world.admin).json() == {"class_name": "测试B班"}
    logs = list(db.scalars(select(AuditLog).where(AuditLog.action == "year.class_updated")))
    assert [(log.before, log.after, log.reason) for log in logs] == [
        ("测试A班", "核定甲班", body["reason"])
    ]
