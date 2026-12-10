"""按 023 号文件逐行验算学年基础分，只输出汇总数量。"""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from zongce_engine import RuleSet, ScoreInput, calculate


def check(path: Path, sheet: str | None, column: str, field: str, rules: RuleSet) -> Counter[str]:
    counts: Counter[str] = Counter()
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = (book[sheet] if sheet else book.worksheets[0]).values
        index = next(rows).index(column)
        for row in rows:
            if not any(value is not None for value in row):
                continue
            counts["总行数"] += 1
            raw = row[index]
            if raw is None or str(raw).strip() in {"", "免测"}:
                counts["免测" if str(raw).strip() == "免测" else "空缺"] += 1
                continue
            value = Decimal(str(raw))
            if field == "second_classroom":
                data = ScoreInput(second_classroom=value)
                expected = min(20, int(max(Decimal(0), value) * 2)) * Decimal("0.25")
                if 0 < value < 10:
                    counts["零至十积分之间"] += 1
            elif field == "public_service":
                data = ScoreInput(public_service=value)
                expected = min(10, int(max(Decimal(0), value))) * Decimal("0.5")
            else:
                data = ScoreInput(fitness_test=value)
                expected = Decimal(5 if value >= 60 else 0)
            actual = calculate(data, rules).item(f"basic.{field}").score
            counts["可核算"] += 1
            counts["差异"] += int(actual != expected)
    finally:
        book.close()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credits", required=True, type=Path, help="含积分总和的工作簿，读取首表")
    parser.add_argument(
        "--fitness", required=True, type=Path, help="含体测总成绩的工作簿，读取首表"
    )
    parser.add_argument("--service", required=True, type=Path, help="含总章数的志愿章工作簿")
    parser.add_argument("--service-sheet", required=True, help="志愿章工作表名称")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "rules/ujn-2020-023.json"
    rules = RuleSet.from_dict(json.loads(path.read_text(encoding="utf-8")))
    summary = {
        "第二课堂": check(args.credits, None, "积分总和", "second_classroom", rules),
        "体测": check(args.fitness, None, "总成绩", "fitness_test", rules),
        "公益劳动": check(args.service, args.service_sheet, "总章数", "public_service", rules),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if any(counts["差异"] or not counts["可核算"] for counts in summary.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
