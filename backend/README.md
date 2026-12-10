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
| 名单辅助比对 | 可读取 Excel/CSV、文字活动名单，也可用 Windows 简体中文 OCR 识别 PNG、JPEG、扫描 PDF，生成匹配建议。使用 OCR 的名单交人工核对原件。 | [名单服务](src/zongce_backend/services/ai_review.py)、[解析与匹配](../ai/pipeline/src/zongce_ai/) |

FastAPI 应用在 [main.py](src/zongce_backend/main.py) 装配。当前 [OpenAPI 契约](../docs/api/openapi.json) 有 40 个路径、45 个 HTTP 操作，含健康检查。数据库使用 SQLAlchemy 2 和 Alembic。本机从[运行说明](../docs/本机运行.md)启动，用合成演示库体验三种角色，API 文档在 `/api/v1/docs`。

## 中文 Windows 建库与验证

Alembic 按系统区域编码读取 [alembic.ini](alembic.ini)。旧配置中的 UTF-8 中文注释会导致 CP936（GBK）环境在建库时抛出 `UnicodeDecodeError`。配置注释现使用 ASCII，开发者可以直接运行原有的建库和演示命令。

2026-12-01 在 Windows、Python 3.13.5 和临时 SQLite 数据库上，按 `uv.lock` 复测。后端用例在 CP936 环境运行，测试使用合成数据。

| 验证范围 | 本次结果 |
| --- | --- |
| 后端 `pytest backend/tests` | **87 项通过，覆盖率 99.11%**。包含原先失败的 SQLite 迁移升降级、命令行建库、演示库初始化，以及新增的 [GBK 读取回归用例](tests/test_migrations.py)。 |
| 计分引擎与旧版对拍 `pytest engine/tests tests` | **166 项通过**。2,000 组随机对拍中有 20 组已知浮点边界差异，未解释差异为 0。 |
| 名单处理 `pytest ai/pipeline/tests` | **83 项通过**。引擎与 AI 流水线均达到各自 100% 的覆盖率门槛。 |

2026-12-10 补测了 MySQL 8.4.13。修复初始迁移重复创建枚举约束的问题后，SQLite 和 MySQL 均完成从空库升级、与 ORM 模型比对、降级回空库。前端 7 个端到端业务用例通过。运行入口见 [CI 配置](../.github/workflows/ci.yml)。

## 学年规则 v2

2026-12-01 项目负责人确认，思想品德不作附减分。第二课堂每学年累计满 10 积分才计分，达到后按全部积分折算，最高 5 分。“放弃综合素质”待学院确认，继续使用现有明细或直接输入流程。管理员导入 [v2 配置](../rules/ujn-v2.json)后可在新建学年时选用，已有学年继续使用各自绑定的版本。详见[口径记录](../docs/rules-issues.md)。

## 接下来做什么

| 优先级 | 待完成工作 | 完成条件 |
| --- | --- | --- |
| 1 · 完成班级试运行与核对 | 已有一个班 36 人的历史总分回溯。v1 四舍五入与学院表一致 26 人，按截断比较一致 34 人，仍有 1 处差异需查原表。该表缺分项小计。 | 补做分项核对，记录一个班实际使用申报、审核、公示的结果。保留正式舍入口径。见[回溯报告](../docs/reports/backtest-20261021.md)。 |
| 2 · 在独立标注样本上评测 OCR 与匹配 | Windows 本机中文 OCR 已接入，已使用合成的印刷名单验证三种文件格式。本机独立评测命令已支持原件转录、完整条目标注和配对计时。仍需脱敏实样、独立标注及两种方式的审核耗时。 | 在脱敏样本上分别测识别与匹配准确率、快速通过建议的精确率与召回率，以及同一任务的审核耗时。目前缺少验证“准确率 ≥95%、耗时减少 ≥50%”的实测结果。见[提供方接口](../ai/pipeline/src/zongce_ai/providers.py)和[评测说明](../ai/eval/README.md)。 |
| 3 · 部署与结题 | 当前交付方式为本机演示。仓库有环境变量示例和 MySQL 迁移 CI 配置，正式部署、HTTPS、数据库及材料备份恢复演练仍待完成。 | 在选定环境验证部署和恢复，整理用户与部署手册。项目结题另需试运行记录、研究报告、软著与论文成果。仓库中尚无这些成果的完成凭据。 |
