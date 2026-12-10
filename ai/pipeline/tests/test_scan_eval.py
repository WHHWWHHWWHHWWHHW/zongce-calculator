"""扫描件评测的分母、重复条目、漏识别和配对计时。"""

from importlib import import_module
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError

from ai_helpers import REPO_ROOT
from zongce_backend.catalog import AbilityCatalog
from zongce_backend.errors import AppError


@pytest.fixture
def evaluator(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "ai/eval"))
    return import_module("evaluate_scans")


def test_metrics_include_missed_and_spurious_entries(
    evaluator: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "活动名称：新生辩论赛\n一等奖：2 分\n计科2501 张三"
    gold = {"activity": "新生辩论赛", "student_id": "TEST01", "option_code": "college_1"}
    case = {
        "file": "one.png",
        "reference_text": text,
        "catalog_item": "campus_culture_award",
        "truth": [gold],
        "timing": {"manual_seconds": 60, "assisted_seconds": 72},
    }
    data = evaluator.Dataset.model_validate(
        {
            "source": "synthetic",
            "students": [{"student_id": "TEST01", "name": "张三", "class_name": "计科2501"}],
            "cases": [case, {**case, "file": "two.jpg", "truth": [gold, gold], "timing": None}],
        }
    )
    for name in ("one.png", "two.jpg"):
        (tmp_path / name).touch()

    def read(name: str, *_args: object) -> tuple[str, bool]:
        if name == "two.jpg":
            raise AppError("读取失败")
        return text + "\n计科2501 张三", True

    monkeypatch.setattr(evaluator, "read_award_text", read)
    catalog = AbilityCatalog.model_validate_json(evaluator.CATALOG.read_bytes())
    summary = evaluator.evaluate(data, tmp_path, catalog)
    assert summary["expected_entries"] == 3
    assert summary["predicted_entries"] == 2
    assert summary["matched_entries"] == summary["extra_or_incorrect_entries"] == 1
    assert summary["missed_entries"] == 2
    assert summary["entry_precision"] == 0.5
    assert summary["entry_recall"] == 0.333333
    assert summary["documents_without_text"] == 1
    assert summary["character_edits"] == len(evaluator.normalized_text(text + "计科2501 张三"))
    assert summary["time_saved_ratio"] == -0.2
    assert summary["timed_documents"] == 1
    data.cases[0].timing = None
    assert evaluator.evaluate(data, tmp_path, catalog)["time_saved_ratio"] is None
    data.cases[1].file = "one.png"
    with pytest.raises(ValueError, match="重复"):
        evaluator.evaluate(data, tmp_path, catalog)


def test_transcription_and_timing_validation(evaluator: ModuleType) -> None:
    assert evaluator.normalized_text("Ａ 班\n２") == "A班2"
    for left, right, expected in [
        ("甲乙丙", "甲丁丙", 1),
        ("a", "abba", 3),
        ("abc", "", 3),
        ("", "", 0),
        ("活动名单", "获奖名单", 2),
    ]:
        assert (
            evaluator.edit_distance(left, right) == evaluator.edit_distance(right, left) == expected
        )
    assert evaluator.ratio(0, 0) is None
    for times in [{"manual_seconds": 20}, {"manual_seconds": 0, "assisted_seconds": 8}]:
        with pytest.raises(ValidationError):
            evaluator.Timing.model_validate(times)
