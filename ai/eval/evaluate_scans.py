"""按独立转录及逐人标注评测扫描名单；标准输出仅含汇总统计。"""

import argparse
import json
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from zongce_ai import AiProvider, StudentRef
from zongce_ai.providers import image_recognition_available
from zongce_backend.catalog import AbilityCatalog
from zongce_backend.errors import AppError
from zongce_backend.services.ai_review import activity_records_for_text, read_award_text

CATALOG = Path(__file__).resolve().parents[2] / "rules" / "ability-catalog-xxgc-2020.json"
Nonempty = Annotated[str, Field(min_length=1)]


class LabelModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Entry(LabelModel):
    activity: Nonempty
    student_id: Nonempty
    option_code: Nonempty | None


class Timing(LabelModel):
    manual_seconds: float = Field(gt=0, allow_inf_nan=False)
    assisted_seconds: float = Field(gt=0, allow_inf_nan=False)


class Scan(LabelModel):
    file: Nonempty
    reference_text: Nonempty
    catalog_item: Nonempty
    context: str = "院级"
    truth: list[Entry]
    timing: Timing | None = None


class Dataset(LabelModel):
    source: Literal["synthetic", "deidentified"]
    students: list[StudentRef]
    cases: list[Scan] = Field(min_length=1)


def normalized_text(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def edit_distance(left: str, right: str) -> int:
    """按字符计算替换、插入、删除的最少次数，仅保留上一行。"""
    start = 0
    end = min(len(left), len(right))
    while start < end and left[start] == right[start]:
        start += 1
    left, right = left[start:], right[start:]
    end = 0
    while end < min(len(left), len(right)) and left[-1 - end] == right[-1 - end]:
        end += 1
    if end:
        left, right = left[:-end], right[:-end]
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for row, char in enumerate(left, 1):
        current = [row]
        for col, other in enumerate(right, 1):
            current.append(
                min(current[-1] + 1, previous[col] + 1, previous[col - 1] + (char != other))
            )
        previous = current
    return previous[-1]


def ratio(numerator: int | float, denominator: int | float) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def evaluate(dataset: Dataset, folder: Path, catalog: AbilityCatalog) -> dict[str, Any]:
    student_ids = {s.student_id for s in dataset.students}
    if len(student_ids) != len(dataset.students):
        raise ValueError("名册中的学生编号重复")
    seen: set[Path] = set()
    documents_failed = edits = chars = expected = predicted = matched = timed = 0
    manual = assisted = 0.0
    for i, case in enumerate(dataset.cases, 1):
        path = (folder / case.file).resolve()
        if (
            Path(case.file).is_absolute()
            or not path.is_relative_to(folder.resolve())
            or path in seen
            or not path.is_file()
        ):
            raise ValueError(f"样本 {i} 文件缺失、重复或位于评测目录之外")
        if path.suffix.lower() not in {".pdf", ".png", ".jpeg", ".jpg"}:
            raise ValueError(f"样本 {i} 应为 PNG、JPEG 或扫描 PDF")
        seen.add(path)
        try:
            item = catalog.item(case.catalog_item)
        except AppError as exc:
            raise ValueError(f"样本 {i} 的项目未在指定目录中找到") from exc
        options = {o.code for o in item.options}
        if item.scoring == "manual":
            raise ValueError(f"样本 {i} 的项目需要人工给分")
        valid_options = options if options else {None}
        if any(
            t.student_id not in student_ids or t.option_code not in valid_options
            for t in case.truth
        ):
            raise ValueError(f"样本 {i} 的人工标注未对应名册或目录选项")
        reference = normalized_text(case.reference_text)
        if not reference:
            raise ValueError(f"样本 {i} 缺少有效的人工转录")
        try:
            text, used_ocr = read_award_text(path.name, path.read_bytes(), AiProvider.LOCAL)
        except AppError:
            text, used_ocr = "", True
        if not used_ocr:
            raise ValueError(f"样本 {i} 是纯文字 PDF，请只纳入含扫描页的样本")
        if not text.strip():
            documents_failed += 1
        edits += edit_distance(reference, normalized_text(text))
        chars += len(reference)
        gold = Counter((t.activity, t.student_id, t.option_code) for t in case.truth)
        records = activity_records_for_text(
            text, item, dataset.students, case.context, ocr=used_ocr
        )
        found = Counter(
            (r.group, r.student_id, r.option_code)
            for r in records
            if r.student_id in student_ids and (r.option_code is not None or r.unit_item)
        )
        matched += (gold & found).total()
        expected += gold.total()
        predicted += len(records)
        if case.timing:
            timed += 1
            manual += case.timing.manual_seconds
            assisted += case.timing.assisted_seconds
    return {
        "source": dataset.source,
        "documents": len(seen),
        "documents_without_text": documents_failed,
        "reference_characters": chars,
        "character_edits": edits,
        "character_error_rate": ratio(edits, chars),
        "expected_entries": expected,
        "predicted_entries": predicted,
        "matched_entries": matched,
        "missed_entries": expected - matched,
        "extra_or_incorrect_entries": predicted - matched,
        "entry_precision": ratio(matched, predicted),
        "entry_recall": ratio(matched, expected),
        "timed_documents": timed,
        "manual_seconds": manual if timed else None,
        "assisted_seconds": assisted if timed else None,
        "time_saved_ratio": ratio(manual - assisted, manual),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--catalog", type=Path, default=CATALOG, help="该学年使用的能力分申报目录")
    args = parser.parse_args()
    try:
        data = Dataset.model_validate_json(args.dataset.read_bytes())
        catalog = AbilityCatalog.model_validate_json(args.catalog.read_bytes())
        if not image_recognition_available(AiProvider.LOCAL):
            parser.exit(2, "本机简体中文 OCR 不可用，未生成评测结果。\n")
        result = evaluate(data, args.dataset.parent, catalog)
    except ValidationError as exc:
        parser.exit(2, f"数据格式错误，请检查字段 {exc.errors()[0]['loc']}。\n")
    except OSError:
        parser.exit(2, "无法读取评测文件。\n")
    except (ValueError, AppError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
