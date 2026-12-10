"""按济大信息院字〔2020〕023号独立手算的验收样例。"""

import json
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from zongce_engine import PeerRatings, RuleSet, ScoreInput, calculate


@pytest.fixture
def document(rules_path: Path, schema_data: dict[str, Any]) -> RuleSet:
    data = json.loads(rules_path.with_name("ujn-2020-023.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema_data).validate(data)
    return RuleSet.from_dict(data)


@pytest.mark.parametrize(
    ("credits", "expected"),
    [
        ("0.49", "0"),
        ("0.5", "0.25"),
        ("9.499", "4.5"),
        ("9.5", "4.75"),
        ("9.9999", "4.75"),
        ("10", "5"),
        ("100", "5"),
    ],
)
def test_second_classroom(document: RuleSet, credits: str, expected: str) -> None:
    assert calculate(ScoreInput(second_classroom=D(credits)), document).basic_total == D(expected)


def test_document_total(document: RuleSet) -> None:
    # 政治去两端后为 (7+8+9)/3。思想品德 25−7.5，基础 4.75+5+5+0，能力 12。
    score = calculate(
        ScoreInput(
            gpa=D("3.6"),
            political=PeerRatings(tuple(map(D, ("0", "7", "8", "9", "10")))),
            morality=D("8"),
            discipline=D("5"),
            integrity=D("4"),
            moral_deduction=D("7.5"),
            second_classroom=D("9.5"),
            public_service=D("12"),
            fitness_test=D("60"),
            dorm_check=D("59.99"),
            ability=D("12"),
        ),
        document,
    )
    assert (score.moral_total, score.basic_total, score.quality_total, score.final_score) == (
        D("17.5"),
        D("14.75"),
        D("44.25"),
        D("3.2531"),
    )


def test_deduction_protects_political_and_direct_net(document: RuleSet) -> None:
    score = calculate(
        ScoreInput(
            political=D("10"),
            morality=D("3"),
            discipline=D("2"),
            integrity=D("4"),
            moral_deduction=D("25"),
        ),
        document,
    )
    assert score.moral_total == D("10")
    assert next(i.score for i in score.items if i.rule_id == "moral.deduction") == D("-9")
    direct = calculate(
        ScoreInput(
            quality_mode="direct", quality_direct=D("80"), gpa=D("3"), moral_deduction=D("10")
        ),
        document,
    )
    assert direct.final_score == D("3.2500")


def test_rounding_and_completed_service(document: RuleSet) -> None:
    score = calculate(
        ScoreInput(
            gpa=D("3.12345"), public_service=D("2.5"), fitness_test=D("59.9999"), dorm_check=D("60")
        ),
        document,
    )
    assert (score.gpa, score.basic_total, score.final_score) == (D("3.1235"), D("6"), D("2.4176"))
