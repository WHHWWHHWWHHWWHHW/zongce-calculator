# AI 辅助审核评测

表格名单用 `evaluate.py` 评测，扫描活动名单用 `evaluate_scans.py` 评测。报告引用脚本输出的指标和样本数。评测集使用合成数据或已脱敏数据。

```bash
uv run python scripts/gen_fake_data.py --ai-eval ai/eval/datasets/award-lists-synthetic.json   # 生成合成评测集
uv run python ai/eval/evaluate.py ai/eval/datasets/award-lists-synthetic.json                   # 输出指标（JSON）
uv run python ai/eval/evaluate.py <评测集> --report docs/reports/ai-eval-YYYYMMDD.md              # 另写一份报告
```

## 指标

| 指标 | 含义 |
|---|---|
| 学号识别准确率 | 名单每一行解析出的学号与标注一致的比例 |
| 等级识别准确率 | 解析出的申报选项与标注一致的比例（标注为“无法确定”时，不猜即为正确） |
| 可快速通过·精确率 | 建议快速通过的条目中，确实应当快速通过的比例；越低越容易误放行 |
| 可快速通过·召回率 | 应当快速通过的条目中，被建议快速通过的比例；反映节省的审核量 |

## 评测集格式

`datasets/*.json`：`cases` 中每一项是一份名单，包括 `catalog_item`（申报项目）、`context`（整表说明，如“一类赛事”）、`rows`（含表头的二维表）、`students`、`declarations`（已提交的申报），以及逐行标注 `truth`（`row`、`student_id`、`option_code`、`fast_track`）。

## 注意

合成评测集由 `zongce_backend.fake_data.award_eval_dataset` 生成，用到的写法（“省一”“金奖”、全角学号等）与匹配规则同源，**在它上面的结果只能说明流水线在已知写法上工作正常，不能作为申报书中“识别与匹配准确率 ≥ 95%”的依据**。这一指标要用负责人提供的脱敏真实名单来测（CLAUDE.md §13 第 2 项）。

## 离线扫描名单的独立评测

1. 从本次试运行的原件中选取样本，记录清晰印刷、歪斜、模糊和表格排版的数量。同一原件的多个格式只算一个真实样本。按 [ADR 0007](../../docs/adr/0007-真实表单脱敏与解析.md) 完成脱敏和泄漏检查，确认图像、PDF 文字层、名册和转录使用同一组代号。
2. 标注员先直接阅读脱敏原件，逐页转录文字，再为每个应匹配的人登记活动、学生编号和目录选项。整行漏读、重名、重复出现的条目都要能从原件核对。完成标注后再查看系统输出。
3. 如需测量节时，两种方式完成同一份名单的同一任务，从打开原件到完成逐条核对，均计入纠错耗时。使用不同审核员并轮换分工以减少记忆和熟练度影响。将实际秒数成对写入 `timing`；未计时的样本省略此字段。

将扫描文件与清单放在本机同一个评测目录。以下是一个合成样本的 `manifest.json`。真实脱敏样本的 `source` 填 `deidentified`；按次计分项目的 `option_code` 填 `null`。没有符合条件的条目时，显式填写 `"truth": []`。

```json
{
  "source": "synthetic",
  "students": [{"student_id": "TEST01", "name": "张三", "class_name": "计科2501"}],
  "cases": [{
    "file": "sample.png",
    "catalog_item": "campus_culture_award",
    "reference_text": "活动名称：新生辩论赛\n一等奖：2 分\n计科2501 张三",
    "truth": [{"activity": "新生辩论赛", "student_id": "TEST01", "option_code": "college_1"}]
  }]
}
```

在装有简体中文 OCR 的 Windows 电脑上，从仓库根目录运行。清单、扫描文件和名册留在本机，命令输出汇总 JSON。

```bash
uv run --frozen python ai/eval/evaluate_scans.py real_data/试运行/扫描评测/manifest.json
```

默认使用仓库内的 2020 版能力分申报目录。学年使用其他目录时，可加 `--catalog <目录文件.json>`。学院比赛级别用每份名单的 `context` 指定，默认“院级”。

| 输出 | 计算口径 |
| --- | --- |
| `character_error_rate` | 所有文件的字符编辑次数除以人工转录总字符数。按 NFKC 统一字符宽度等兼容写法并忽略空白。插入、删除、替换各计一次；插入较多时结果可超过 1。混合 PDF 按页面实际处理结果计入。 |
| `entry_precision`、`entry_recall` | 同一份文件内，活动、学生编号和目录选项均一致才算命中；重复项按双方各自出现的次数配对。精确率分母是系统输出条数，召回率分母是原件独立标注条数。两项衡量名单识别与名册、目录匹配的结果。 |
| `documents_without_text` | 未能取得文字的文件数。这些文件的标注和转录仍计入分母。系统 OCR 整体不可用时命令报错退出。 |
| `timed_documents`、`time_saved_ratio` | 只汇总有成对人工计时的样本。`timing` 含正数 `manual_seconds` 和 `assisted_seconds`。节时比例为两种方式总秒数之差除以纯人工总秒数；负值表示辅助方式更慢。无计时或其他指标分母为零时，相应比率输出 `null`。 |

原有 `label_sample.py` 用于抽查系统已识别条目的字段。漏识别人数按已核对的原文行去重统计；整份扫描名单的召回率以独立评测为准。
