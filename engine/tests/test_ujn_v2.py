"""核对负责人确认的学年规则文件，包括门槛边界及不扣分。"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from zongce_engine import RuleSet, ScoreInput, calculate


@pytest.fixture
def ujn_v2(rules_path: Path, schema_data: dict[str, Any]) -> RuleSet:
    data = json.loads(rules_path.with_name("ujn-v2.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema_data).validate(data)
    return RuleSet.from_dict(data)


@pytest.mark.parametrize(
    ("credits", "points"), [(None, "0"), ("0", "0"), ("9.9999", "0"), ("10", "5"), ("11.5", "5")]
)
def test_second_classroom_per_year(ujn_v2: RuleSet, credits: str | None, points: str) -> None:
    result = calculate(
        ScoreInput(second_classroom=Decimal(credits) if credits is not None else None), ujn_v2
    )
    item = next(i for i in result.items if i.rule_id == "basic.second_classroom")
    assert item.score == Decimal(points)


def test_no_moral_deduction_or_automatic_waiver(ujn_v2: RuleSet) -> None:
    result = calculate(
        ScoreInput(
            political=Decimal("8"),
            morality=Decimal("6"),
            discipline=Decimal("3"),
            integrity=Decimal("4"),
            dorm_check=Decimal("59"),
            moral_deduction=Decimal("20"),
        ),
        ujn_v2,
    )
    assert ujn_v2.moral.deduction is None
    assert result.moral_total == result.quality_total == Decimal("21")
    assert all(i.rule_id != "moral.deduction" for i in result.items)
