# 变更记录

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。单文件计算器的公开版本见 [GitHub Releases](https://github.com/WHHWWHHWWHHWWHHW/zongce-calculator/releases/latest)。

## [未发布]

- 修复活动名单写明班级时仍可能关联另一班同名账号的问题。班级不符的列名保留原班级和姓名，交人工核对。仅有姓名的候选需要人工确认。[按班级核验](./reports/2025-2026-能力分核验.md#按原班级和姓名补核全部列名)

- 修复活动名单 PDF 中姓名下方的同列作品括注在提取后丢失的问题。023 号校园文化活动的多条列名均保留供人工核项。[原件复核](./reports/2025-2026-能力分核验.md#多个奖级或角色的-31-组复核)

- 023 号学年支持导入教务通选课学分加权平均分，审核按学年查档和防重。同一校园文化项目的获奖与未获奖参与按已核定的项目编号检查。名单解析支持原始 PDF 中有排版空格的小数。[原表回放结果](./reports/2025-2026-能力分核验.md)

- 023 号规则学年新增逐项附减分台账、按事项和作品编号取最高分，以及学校附件 3 的原格式导出。单文件计算器注明历史 v1 的适用范围。

- 学年核算显示缺项、免测和来源冲突，管理员可补录并记录依据。班级正式排名、排名导出与公示前会核对名册、待审申报和上次核算使用的输入。[资料检查说明](./按023号文件核算.md#班级排名前的资料检查)

- 平台新增 023 号文件规则，支持按学年核算思想品德附减分及第二课堂阶梯分。学院导入会识别体测表的总成绩，拦截通选课表误作学年 GPA，以及同一批次内取值冲突的重复记录。[计分与验算说明](./按023号文件核算.md)

### 修复

- 按 023 号文件核验公益劳动次数、宿舍学年均分及各项核定分。审核工作台支持有依据的事实更正。学生成绩、班级排名和普通 Excel 统一展示能力分审核合计及实际计入值。[审核与成绩口径](./按023号文件核算.md#能力分审核改分与成绩显示)

- 修复扫描名单中损坏的奖项标题可能把上一奖级分值带给下一组学生的问题。完整奖级中的 `1 ·5 分` 可按 OCR 小数点识别；缺失奖级的条目保留待核对。
- 名单抽样核对按原文行去重统计漏识别人数。空白标注显示为待核对；完整名单的召回率由原件独立标注计算。

- 修复初始迁移在 MySQL 8 上重复创建枚举检查约束的问题。降级按依赖顺序删表，随表移除外键索引。
- 修复中文 Windows 下读取 Alembic 配置时报 GBK 解码错误，恢复 SQLite 建库、迁移和演示库初始化。

### 新增

- 新增[离线扫描名单评测命令](../ai/eval/README.md#离线扫描名单的独立评测)，汇总字符错误率、条目匹配精确率和召回率，以及同一任务的配对审核耗时。

- Windows 离线简体中文 OCR，可从“名单比对”上传 PNG、JPEG 或扫描 PDF；识别到的待审申报需核对原件。见[启用说明](./本机运行.md#9-回溯测试与名单比对)。
- 新增可按学年启用的 [v2 规则](../rules/ujn-v2.json)。第二课堂每学年不足 10 积分记 0 分，达到 10 积分记 5 分，思想品德按四项评议得分汇总。成绩预估可切换学年，并显示本次计算使用的规则版本。
- [后端开发交接](../backend/README.md)，包含平台分支基线、现有业务、Windows 实测和待办事项。
- 平台分支专用根目录 README 与 `AGENTS.md` 编码助手规则：记录代码职责、计分不变量、权限与隐私边界、验证命令及 v2 未决项；本机验证见 `docs/reports/platform-verify-20261030.md`。
- 学院成绩导入支持到梦空间学分汇总（“积分总和”→第二课堂）和志愿章汇总（“总章数”→公益劳动）：Excel 的每个工作表分别识别表头；没有学号列时按“班级 + 姓名”找学生。
- 引擎支持带起算线的阶梯计分 `step_capped` 和可选的思想品德附减分 `moral.deduction`。本次 v2 配置只启用第二课堂阶梯计分。
- 本机一键演示 `scripts/local-demo.sh`：后端可选提供前端构建产物（`ZONGCE_FRONTEND_DIST`），一个端口即可使用；本机验证报告 `docs/reports/local-verify-20261022.md`。
- 回溯测试用于真实数据（M3）：
  - `--official 列名=字段` 指定官方结果列；
  - 新增“最终结果截断到 4 位”口径；
  - 综合素质写“放弃”的按 0 分核算；
  - 报告 `docs/reports/backtest-20261021.md`。
- 引擎可选规则字段 `final.rounding: "truncate"`（R-011），v1 不变。
- 人工抽样核对脚本 `ai/eval/label_sample.py`（抽样表只在本机）。
- 真实表单处理（ADR 0007）：
  - 本机脱敏工具 `ai/eval/desensitize.py`；
  - 活动获奖名单解析，按分值和等级对应申报目录；
  - 按“班级 + 姓名”找学生；
  - 真实表单统计脚本 `ai/eval/real_forms.py`，报告 `docs/reports/real-forms-20261020.md`。
- 名单比对支持带文字的 PDF 和 TXT 活动获奖名单。
- 前端参考智慧济大登录页的配色与版式改版（只借鉴风格）。
- AI 辅助审核基础（M4）：`ai/pipeline`（`zongce_ai`）名单解析、等级规则匹配、与申报匹配和分流；`AI_PROVIDER` 默认 none；名单比对与快速通过批量确认接口和页面；`ai/eval` 评测脚本与合成评测集。
- 回溯测试工具 `zongce backtest`（M3）；引擎可选规则字段 `final.intermediate_decimal_places`（缺省不舍入，v1 结果不变）。
- `zongce seed-demo`：一条命令生成合成演示库。
- 前端（M2，Element Plus）：学生申报、我的成绩、成绩预估、公示与异议、审核工作台（差异标红）、管理后台；Playwright 端到端测试与 375px 检查；演示截图与测试报告草稿。
- 计分明细提供 4 位小数展示值（score_display / raw_display）。
- 后端 `zongce_backend`（M1）：账号导入与强制改密、JWT + 三种角色、能力分申报与审核、证明材料上传、学院成绩表导入、核算与即时预估、班级排名与 Excel 导出、公示与异议、审计日志；Alembic 迁移；命令行 `zongce`。
- 能力分申报目录 `rules/ability-catalog-xxgc-2020.json`（细则附件 2）。
- `docs/本机运行.md`、`deploy/.env.example`、`docs/api/openapi.json`、`scripts/check.sh`；CI 增加 MySQL 8 迁移任务。
- 计分引擎 `zongce_engine`（`engine/`）：纯 Python、Decimal、无 IO，返回分项明细。
- 规则文件 `rules/ujn-v1.json` 及其 JSON Schema `rules/schema.json`。
- legacy 对拍：jsdom 加载 `zongce-calculator.html`，黄金用例 G1–G3 + 随机 2000 组。
- GitHub Actions：ruff、mypy --strict、pytest（分支覆盖率 100%）、对拍。
- 文档：`CLAUDE.md`、`docs/rules-issues.md`、ADR 0001/0002、`docs/PROGRESS.md`。

### 安全

- 登录失败限流：同一账号或同一 IP 在时间窗内失败次数过多时返回 429。
- 排名导出防 Excel 公式注入；下载证明材料加 `X-Content-Type-Options: nosniff`；接口时间统一带 UTC 时区。

### 与 legacy 的已知差异

- 精确值恰在 .5 舍入边界时，引擎按四舍五入进位，legacy 因二进制浮点少 0.0001（约 0.2% 的输入，ADR 0002）。
