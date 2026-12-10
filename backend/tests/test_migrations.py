"""Alembic 迁移：从空库升级到最新，结构与 ORM 模型完全一致；可以降级回空库。

设置 ZONGCE_TEST_MYSQL_URL（如 mysql+pymysql://root:pw@127.0.0.1:3306/zongce_test）时，
同样在 MySQL 8 上验证（CI 中启用）。
"""

import os
from configparser import ConfigParser
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import CheckConstraint, inspect, select
from sqlalchemy.orm import Session

from backend_helpers import RULES, make_user
from zongce_backend.cli import ALEMBIC_INI
from zongce_backend.db import make_engine
from zongce_backend.models import (
    Base,
    CollegeRecord,
    ImportBatch,
    Role,
    ScoreField,
    ScoreInputIssue,
)
from zongce_backend.services.rules import create_rule_version
from zongce_backend.services.years import create_year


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
        user = make_user(db, "TEST0010", Role.STUDENT)
        rule = create_rule_version(db, None, RULES, None)
        year = create_year(db, user, "2000-2001", rule.id)
        ids = {"student_id": user.id, "updated_by": user.id, "year_id": year.id}
        db.add(CollegeRecord(**ids, field=ScoreField.GPA, value=Decimal("3.6")))
        db.commit()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    with Session(engine) as db:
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
