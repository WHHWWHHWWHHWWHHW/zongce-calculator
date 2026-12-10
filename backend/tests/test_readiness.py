"""缺项、冲突与补录经过正常接口核算、公示。"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend_helpers import API, World, make_user, upload, xlsx
from zongce_backend.models import Role


def test_class_readiness(client: TestClient, world: World) -> None:
    root = f"{API}/years/{world.year_id}"
    cls = "测试A班"

    def load(rows: list[list[str]]) -> None:
        assert (
            client.post(
                f"{root}/college-data/import",
                headers=world.admin,
                files=upload("合成.xlsx", xlsx(rows)),
            ).status_code
            == 200
        )

    def calculate() -> None:
        assert (
            client.post(
                f"{root}/scores/compute", headers=world.admin, json={"class_name": cls}
            ).status_code
            == 200
        )

    def publish() -> int:
        return client.post(
            f"{root}/publications", headers=world.admin, json={"class_name": cls}
        ).status_code

    def check() -> list[str]:
        rows = client.get(f"{root}/scores/readiness", headers=world.reviewer).json()
        return [s for row in rows for s in row["issues"]]

    load([["学号", "学分绩点", "综合素质总分"], ["TEST0001", "0", "0"], ["TEST0002", "3", "80"]])
    calculate()
    assert "学年 GPA 缺失" in check()
    mine = client.get(f"{root}/scores", headers=world.s2).json()[0]
    assert "学年 GPA 缺失" in mine["issues"]
    assert (
        client.get(
            f"{root}/rankings/export", params={"class_name": ""}, headers=world.admin
        ).status_code
        == 409
    )
    assert publish() == 409
    for path in ("rankings", "rankings/export"):
        assert (
            client.get(
                f"{root}/{path}", params={"class_name": cls}, headers=world.admin
            ).status_code
            == 409
        )
    load(
        [
            [
                "学号",
                "学分绩点",
                "政治素养",
                "品德修养",
                "纪律观念",
                "诚信评价",
                "第二课堂",
                "公益劳动",
                "体测",
                "宿舍",
            ],
            ["TEST0003", "3", "0", "0", "0", "0", "0", "0", "免测", "0"],
        ]
    )
    assert any("免测" in s for s in check())
    load([["学号", "体测"], ["TEST0003", "0"]])
    assert check() == ["资料已变更，请重新核算"]
    calculate()
    assert check() == []
    assert client.get(f"{root}/scores", headers=world.s2).json()[0]["issues"] == []
    assert publish() == 201
    load([["学号", "体测"], ["TEST0003", ""]])
    assert "体测 缺失" in check()
    assert publish() == 409
    response = client.put(
        f"{root}/college-data/TEST0003/fitness_test",
        headers=world.admin,
        json={"value": "0", "reason": "核对原始记录，确认实际为零分"},
    )
    assert response.status_code == 200
    calculate()
    load([["学号", "公益劳动"], ["TEST0003", "6"], ["TEST0003", "8"]])
    assert any("冲突" in s for s in check())
    assert publish() == 409
    load([["学号", "公益劳动"], ["TEST0003", "6"]])
    assert publish() == 409
    calculate()
    assert publish() == 201


def test_unmatched_review_scope_and_reimport(client: TestClient, world: World, db: Session) -> None:
    root = f"{API}/years/{world.year_id}"
    data = xlsx([["学号", "班级", "公益劳动"], ["TEST0990", "测试B班", "2"]])

    def send() -> None:
        result = client.post(
            f"{root}/college-data/import", headers=world.admin, files=upload("合成.xlsx", data)
        )
        assert result.status_code == 200

    def unknown() -> list[int]:
        rows = client.get(f"{root}/scores/readiness", headers=world.admin).json()
        return [int(r["unmatched_id"]) for r in rows if r["unmatched_id"]]

    send()
    (first,) = unknown()
    send()
    assert unknown() == [first]
    assert all(
        r["student_username"]
        for r in client.get(f"{root}/scores/readiness", headers=world.reviewer).json()
    )
    assert client.get(f"{root}/scores/readiness", headers=world.s1).status_code == 403
    url = f"{root}/college-data/unmatched/{first}/resolve"
    assert (
        client.post(url, json={"reason": "核实其他年级"}, headers=world.reviewer).status_code == 403
    )
    assert client.post(url, json={"reason": " "}, headers=world.admin).status_code == 422
    assert (
        client.post(url, json={"reason": "原表该行不属本次名册"}, headers=world.admin).status_code
        == 204
    )
    send()
    assert unknown() == []
    assert client.post(url, json={"reason": "重复确认"}, headers=world.admin).status_code == 204
    data = xlsx([["学号", "班级", "公益劳动"], ["TEST0990", "测试B班", "5"]])
    send()
    assert len(unknown()) == 1
    make_user(db, "TEST0990", Role.STUDENT, class_name="测试B班")
    send()
    assert unknown() == []
    # 无法确定班级的原表行需要学院核实；班级审核员只看到提示。
    data = xlsx([["学号", "体测"], ["TEST0999", "65"]])
    send()
    rows = client.get(f"{root}/scores/readiness", headers=world.reviewer).json()
    assert rows[0]["student_username"] is None
    assert rows[0]["unmatched_id"] is None
    assert "TEST0999" not in str(rows)
