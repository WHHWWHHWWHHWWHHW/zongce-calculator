# 综测平台后端开发交接

截至 2026-12-01，平台已有可在本机运行的 FastAPI 后端。学生申报、人工审核、核分、排名、公示和异议处理已经连通。继续开发请从 **`codex/platform-readme-rules`** 建分支。本次核对的代码基线为 [`2223d48`](https://github.com/WHHWWHHWWHHWWHHW/zongce-calculator/commit/2223d4809803ba2eab68f9862e85784c35fb9402)。

## 分支怎么选

| 分支 | 主要内容 |
| --- | --- |
| `main`、`fix/logo-free-calculator` | 独立离线 HTML 计算器及其去标识修复。公开下载版本为 v1.0.2。 |
| `m0/rule-engine` → `m1/backend` | v1 计分引擎、黄金用例和旧版对拍，随后加入数据库、迁移和后端主要业务。 |
| `m2/frontend` → `m3/backtest` | 三角色 Vue 页面、登录限流、合成演示库，随后加入历史成绩回溯。 |
| `m4/ai-basics` → `m4/real-forms` → `m4/ui-style` → `m4/labeling` | 名单比对、真实表单的脱敏与解析、PDF/TXT 活动名单接入、人工抽样标注工具。 |
| **`codex/platform-readme-rules`** | 包含以上八个里程碑分支，还包含到梦空间与志愿章导入、真实班级回溯适配、本机一键演示和 v2 引擎扩展。 |

截至盘点日，里程碑 PR #1–#8 仍处于打开状态，平台尚未合入 `main`。旧进度中的 `m3/backtest-real`、`m4/local-demo`、`m5/rules-v2-engine` 是历史开发分支名，当前远端没有这三个独立分支，其工作已收入上表最后一行。

## 已实现的后端业务

| 工作流 | 现在能做什么 | 代码入口 |
| --- | --- | --- |
| 账号与学年 | 管理员批量导入账号，首次登录改密，区分学生、班级审核员、学院管理员，按学年绑定规则版本并管理开放状态。 | [路由](src/zongce_backend/routers/)、[数据模型](src/zongce_backend/models/entities.py)、[迁移](migrations/versions/) |
| 申报与审核 | 学生可保存草稿、上传材料、提交或撤回。班级审核员处理本班申报，可通过、驳回或改分。审核写入记录和审计日志。班级审核通过即可进入核算，学院管理员可调整已通过的得分。 | [申报服务](src/zongce_backend/services/declarations.py)、[审核测试](tests/test_declarations.py) |
| 学院成绩与核算 | 可导入到梦空间的“积分总和”和志愿章的“总章数”。无学号时按班级和姓名唯一匹配，有歧义的行报错。正式核算将学院成绩和审核通过的能力分交给 Decimal 引擎，保存结果与分项明细。 | [学院导入](src/zongce_backend/services/college.py)、[核算](src/zongce_backend/services/scoring.py)、[v1 规则](../rules/ujn-v1.json) |
| 排名、公示与异议 | 按班级排名，同分并列，支持 Excel 导出、班级公示快照、学生在公示期提出异议、管理员处理。 | [排名](src/zongce_backend/services/ranking.py)、[公示与异议](src/zongce_backend/services/publications.py) |
| 名单辅助比对 | 可读取 Excel/CSV，以及带文字层的 PDF 或 TXT 活动名单，生成匹配建议。审核人确认后，符合条件的申报逐条走正常审核流程。 | [名单服务](src/zongce_backend/services/ai_review.py)、[解析与匹配](../ai/pipeline/src/zongce_ai/) |

FastAPI 应用在 [main.py](src/zongce_backend/main.py) 装配。当前 [OpenAPI 契约](../docs/api/openapi.json) 有 40 个路径、45 个 HTTP 操作，含健康检查。数据库使用 SQLAlchemy 2 和 Alembic。本机从[运行说明](../docs/本机运行.md)启动，用合成演示库体验三种角色，API 文档在 `/api/v1/docs`。

## 本次验证与 Windows 启动问题

2026-12-01 用 Windows、Python 3.13.5、`uv.lock` 锁定的依赖和临时 SQLite 数据库复测。所有测试均使用合成数据。

| 验证范围 | 本次结果 |
| --- | --- |
| `pytest backend/tests -q --cov=zongce_backend --cov-branch --cov-fail-under=80` | 原始代码 **83 通过、3 失败**，覆盖率 97.57%。失败集中在数据库迁移、命令行建库和演示数据初始化。OpenAPI 契约一致性用例通过。 |
| `pytest engine/tests tests/golden ai/pipeline/tests -q` | **246 通过**，覆盖计分引擎、黄金用例和名单处理。 |
| 失败用例对照复测 | 在独立副本中，仅将 [alembic.ini](alembic.ini) 开头两行中文注释改为 ASCII，保留所有配置值。复跑 `test_cli_seed_demo`、`test_cli` 和 SQLite 迁移升降级，**3 项全部通过**。 |

**在中文 Windows 上接手时，建议先修迁移配置。** 锁定的 Alembic 按系统区域编码读取 INI。本机按 CP936（GBK）解码 UTF-8 注释时抛出 `UnicodeDecodeError`，设置 `PYTHONUTF8=1` 后仍可复现。最小修复是把这两行说明改为 ASCII，再复跑整个后端套件。此次提交只更新文档，平台基线仍有这个问题。

前端端到端、随机对拍和 MySQL 8 本次未在本机重跑。10 月 30 日的 macOS 报告记录了 86 项后端测试、6 项端到端业务用例通过，以及 2,000 组随机对拍中零处未解释差异。MySQL 迁移有独立的 CI 配置。[历史验证报告](../docs/reports/platform-verify-20261030.md) · [CI 配置](../.github/workflows/ci.yml)

## 接下来做什么

| 优先级 | 待完成工作 | 完成条件 |
| --- | --- | --- |
| 1 · 确认 v2 口径 | R-001 思想品德附减分上限取固定 20 分还是相关三项实际得分之和、R-004 第二课堂的起算分数线、R-010 谁能标记“放弃综合素质”、何时生效。已定口径是过线后全部积分计分、总分四舍五入。 | 负责人将三项决定及适用学年写入[规则疑点清单](../docs/rules-issues.md)，据此形成正式规则文件 `rules/ujn-v2.json`。 |
| 2 · 补齐数据到核算的路径 | 引擎已有阶梯计分和附减分参数。后端尚缺减分事由、次数、分值的记录与核分接入。宿舍不及格的扣分也依赖这条路径。“放弃”目前仅在回溯工具按 0 处理。 | 增加迁移、权限和审计，在预估与正式核算中验证口径。用同一组合成数据验证 v1 成绩稳定、v2 明细可追溯。参见[计分输入](../engine/src/zongce_engine/models.py)和[后端核算](src/zongce_backend/services/scoring.py)。 |
| 3 · 完成班级试运行与核对 | 已有一个班 36 人的历史总分回溯。v1 四舍五入与学院表一致 26 人，按截断比较一致 34 人，仍有 1 处差异需查原表。该表缺分项小计。 | 补做分项核对，记录一个班实际使用申报、审核、公示的结果。保留正式舍入口径。见[回溯报告](../docs/reports/backtest-20261021.md)。 |
| 4 · 接入并评测 OCR / 模型 | 当前用确定性解析处理名单。扫描件、图片和本地或远程模型仍缺实际实现。已有人工抽样工具，尚缺独立标注及人工审核耗时对照。 | 在脱敏样本上分别测识别与匹配准确率、快速通过建议的精确率与召回率，以及同一任务的审核耗时。目前缺少验证“准确率 ≥95%、耗时减少 ≥50%”的实测结果。见[提供方接口](../ai/pipeline/src/zongce_ai/providers.py)和[评测说明](../ai/eval/README.md)。 |
| 5 · 部署与结题 | 当前交付方式为本机演示。仓库有环境变量示例和 MySQL 迁移 CI 配置，正式部署、HTTPS、数据库及材料备份恢复演练仍待完成。 | 在选定环境验证部署和恢复，整理用户与部署手册。项目结题另需试运行记录、研究报告、软著与论文成果。仓库中尚无这些成果的完成凭据。 |
