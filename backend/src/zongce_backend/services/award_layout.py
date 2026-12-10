"""按文字层坐标读取紧贴名单下一行的括注。材料中的括注仅供审核人核对。"""

import re
import unicodedata
from collections import Counter
from itertools import pairwise

from pdfplumber.page import Page

from zongce_ai.names import find_class_names

_PAREN = re.compile(r"\(([^()]{1,60})\)")


def _normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _compact(text: str) -> str:
    return "".join(_normal(text).split())


def project_notes(page: Page, text: str, majors: tuple[str, ...]) -> dict[tuple[int, int], str]:
    """返回（本页文字行号、从零开始的人员列序号）到原件括注的对应关系。"""
    lines = text.splitlines()
    if not any(_compact(line).startswith("(") for line in lines):
        return {}
    layout = page.extract_text_lines()
    if [_compact(row["text"]) for row in layout] != [_compact(line) for line in lines]:
        return {}
    notes = {}
    for number, (people, caption) in enumerate(pairwise(layout), 1):
        labels = _compact(caption["text"])
        if not labels or _PAREN.sub("", labels):
            continue
        height = people["bottom"] - people["top"]
        if not 0 <= caption["top"] - people["bottom"] <= 2 * height:
            continue
        line = _normal(people["text"])
        pairs = find_class_names(line, majors)
        if not pairs or "".join(_compact(line[p.start : p.end]) for p in pairs) != _compact(line):
            continue
        axes = []
        for row in (people, caption):
            glyphs = [(c, ch["x0"]) for ch in row["chars"] for c in _compact(ch["text"])]
            if "".join(c for c, _ in glyphs) != _compact(row["text"]):
                break
            axes.append([x for _, x in glyphs])
        if len(axes) != 2:
            continue
        starts = [axes[0][len(_compact(line[: p.start]))] for p in pairs]
        candidates = []
        for match in _PAREN.finditer(labels):
            left = axes[1][match.start()]
            cols = [i for i, start in enumerate(starts) if abs(start - left) <= 3]
            if len(cols) == 1:
                col = cols[0]
                if col + 1 == len(starts) or axes[1][match.end() - 1] < starts[col + 1] - 3:
                    candidates.append((col, match[1]))
        frequencies = Counter(col for col, _ in candidates)
        for col, label in candidates:
            if frequencies[col] == 1:
                notes[number, col] = f"第 {page.page_number} 页同列括注：{label}"
    return notes
