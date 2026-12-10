"""Alembic 迁移：从空库升级到最新，结构与 ORM 模型完全一致；可以降级回空库。

设置 ZONGCE_TEST_MYSQL_URL（如 mysql+pymysql://root:pw@127.0.0.1:3306/zongce_test）时，
同样在 MySQL 8 上验证（CI 中启用）。
"""

import json
import os
from configparser import ConfigParser
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import CheckConstraint, insert, inspect, select, update
from sqlalchemy.orm import Session

from backend_helpers import REPO_ROOT, RULES
from zongce_backend.cli import ALEMBIC_INI
from zongce_backend.db import make_engine
from zongce_backend.models import (
    AcademicYear,
    Base,
    CollegeRecord,
    ImportBatch,
    Publication,
    Role,
    ScoreField,
    ScoreInputIssue,
    ScoreResult,
    User,
    UserRole,
    YearClass,
    YearStatus,
)
from zongce_backend.services.rules import create_rule_version


def _urls() -> list[str]:
    urls = ["sqlite"]
    if os.environ.get("ZONGCE_TEST_MYSQL_URL"):
        urls.append(os.environ["ZONGCE_TEST_MYSQL_URL"])
    return urls


def test_migrate_existing_scores_and_protect_deductions(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'existing.sqlite3'}")
    config = Config(str(ALEMBIC_INI))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
    with Session(engine) as db:
        # 构造 0001 的旧记录，新版 ORM 的新建钩子此时尚无对应表。
        db.execute(
            insert(User).values(
                id=1, username="TEST0010", name="甲", class_name="历史班", password_hash="unused"
            )
        )
        db.execute(insert(UserRole).values(user_id=1, role=Role.STUDENT))
        rule = create_rule_version(db, None, RULES, None)
        db.execute(
            insert(AcademicYear).values(
                id=1, name="2000-2001", rule_version_id=rule.id, status=YearStatus.OPEN
            )
        )
        ids = {"student_id": 1, "updated_by": 1, "year_id": 1}
        db.add(CollegeRecord(**ids, field=ScoreField.GPA, value=Decimal("3.6")))
        db.commit()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    with Session(engine) as db:
        assert db.scalar(select(YearClass.class_name)) == "历史班"
        assert db.scalar(select(CollegeRecord.value)) == Decimal("3.6")
        elective = CollegeRecord(**ids, field=ScoreField.ELECTIVE_AVERAGE, value=Decimal("89.9"))
        db.add(elective)
        db.commit()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            with pytest.raises(RuntimeError, match="存在通选课成绩"):
                command.downgrade(config, "0004")
        db.delete(elective)
        db.add(CollegeRecord(**ids, field=ScoreField.MORAL_DEDUCTION, value=Decimal("2.5")))
        db.commit()
    with Session(engine) as db:
        batch = ImportBatch(
            year_id=ids["year_id"],
            kind="college_data",
            filename="测试.csv",
            created_by=ids["updated_by"],
        )
        db.add(batch)
        db.flush()
        db.add(
            ScoreInputIssue(
                year_id=ids["year_id"],
                batch_id=batch.id,
                source_row=2,
                identity_key="test",
                kind="unmatched",
                message="未匹配名册",
            )
        )
        db.commit()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        with pytest.raises(RuntimeError, match="未核实"):
            command.downgrade(config, "0002")
    with Session(engine) as db:
        issue = db.scalar(select(ScoreInputIssue))
        assert issue is not None
        issue.resolved = True
        db.commit()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        with pytest.raises(RuntimeError, match="已有思想品德附减分记录"):
            command.downgrade(config, "0001")
    with Session(engine) as db:
        assert set(db.scalars(select(CollegeRecord.field))) == {
            ScoreField.GPA,
            ScoreField.MORAL_DEDUCTION,
        }
    engine.dispose()


def test_old_publication_class_and_unverified_credit_import(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'school-years.sqlite3'}")
    config = Config(str(ALEMBIC_INI))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0005")
    with Session(engine) as db:
        db.execute(
            insert(User).values(
                id=1, username="TEST001", name="学生甲", class_name="新班", password_hash="unused"
            )
        )
        rule = create_rule_version(
            db, None, json.loads((REPO_ROOT / "rules/ujn-2020-023.json").read_text("utf8")), None
        )
        db.execute(
            insert(AcademicYear).values(
                id=1, name="2025-2026", rule_version_id=rule.id, status=YearStatus.REVIEWING
            )
        )
        db.execute(
            insert(Publication).values(
                year_id=1,
                class_name="原班",
                title="既有公示",
                starts_at=datetime(2026, 1, 1),
                ends_at=datetime(2026, 1, 6),
                created_by=1,
                snapshot=[{"username": "TEST001", "class_name": "原班"}],
            )
        )
        db.execute(
            insert(ImportBatch).values(
                id=1, year_id=1, kind="college_data", filename="学分汇总 2025级.xlsx", created_by=1
            )
        )
        db.execute(
            insert(CollegeRecord).values(
                year_id=1,
                student_id=1,
                field=ScoreField.SECOND_CLASSROOM,
                value=Decimal("7"),
                batch_id=1,
                updated_by=1,
            )
        )
        db.commit()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0006")
        conn.execute(
            update(AcademicYear).where(AcademicYear.id == 1).values(status=YearStatus.CLOSED)
        )
        conn.execute(update(User).where(User.id == 1).values(is_active=False))
        conn.execute(
            insert(ScoreResult).values(
                year_id=1,
                student_id=1,
                rule_version_id=1,
                computed_by=1,
                gpa=Decimal("3"),
                final_score=Decimal("3"),
                quality_total=Decimal("60"),
                ability_total=Decimal("0"),
                detail={},
            )
        )
        # 实际导入因日期被拒，即使库里有更早的积分，也不能把它当作本次原值。
        conn.execute(
            insert(ScoreInputIssue).values(
                year_id=1,
                student_id=1,
                batch_id=1,
                identity_key="test-rejected",
                field="second_classroom",
                kind="period",
                source_row=4,
                message="旧截止日条件",
            )
        )
        command.upgrade(config, "head")
    with Session(engine) as db:
        assert db.scalar(select(YearClass.class_name)) == "原班"
        assert db.scalar(select(YearClass.archived_student)) is True
        rejected = db.scalars(select(ScoreInputIssue).where(ScoreInputIssue.source_row == 4)).one()
        assert (rejected.resolved, rejected.kind) == (False, "missing")
        issue = db.scalars(select(ScoreInputIssue).where(ScoreInputIssue.source_row == 0)).one()
        assert (issue.kind, issue.identity_key, issue.resolved, issue.batch_id) == (
            "period",
            "1.second_classroom",
            True,
            1,
        )
        assert db.scalar(select(CollegeRecord.value)) == Decimal("7")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        # 模拟关账后停用、且关账时尚无成绩的学生。回退会使该生从缺项名单消失。
        sample = conn.begin_nested()
        conn.execute(
            insert(User).values(
                id=2, username="TEST002", name="学生乙", password_hash="unused", is_active=False
            )
        )
        conn.execute(
            insert(YearClass).values(year_id=1, user_id=2, class_name="原班", archived_student=True)
        )
        with pytest.raises(RuntimeError, match="丢失关账时的学生名册"):
            command.downgrade(config, "0006")
        sample.rollback()
        with pytest.raises(RuntimeError, match="丢失历史班级"):
            command.downgrade(config, "0005")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_alembic_ini_is_readable_with_gbk() -> None:
    """在 UTF-8 环境的 CI 中也覆盖简体中文 Windows 的 INI 读取方式。"""
    config = ConfigParser({"here": str(ALEMBIC_INI.parent)})
    config.read(ALEMBIC_INI, encoding="gbk")
    assert Path(config["alembic"]["script_location"]) == ALEMBIC_INI.parent / "migrations"


@pytest.mark.parametrize("url", _urls(), ids=lambda u: u.split(":")[0])
def test_upgrade_matches_models_and_downgrade(url: str, tmp_path: Path) -> None:
    if url == "sqlite":
        url = f"sqlite:///{tmp_path / 'migrate.sqlite3'}"
    engine = make_engine(url)
    config = Config(str(ALEMBIC_INI))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")
        command.upgrade(config, "head")
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []
        # Alembic 的元数据比对不检查 CHECK；逐表核对名称也能发现重复约束。
        inspector = inspect(connection)
        for table in Base.metadata.sorted_tables:
            expected = sorted(
                str(c.name) for c in table.constraints if isinstance(c, CheckConstraint)
            )
            actual = inspector.get_check_constraints(table.name)
            assert sorted(str(c["name"]) for c in actual) == expected, table.name
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()
