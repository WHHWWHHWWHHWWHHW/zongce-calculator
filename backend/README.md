# 综测平台后端开发交接

截至 2026-12-10，按学院 023 号文件核算的后端在 `feat/document-2020-023`，提交与审阅集中在[草稿 PR #14](https://github.com/WHHWWHHWWHHWWHHW/zongce-calculator/pull/14)。学生申报、班级审核、学院成绩导入、核算、排名、公示、异议和学校附件 3 导出已接通。公开单文件计算器采用历史 v1 规则。[公开下载 v1.0.3](https://github.com/WHHWWHHWWHHWWHHW/zongce-calculator/releases/tag/v1.0.3)

## 分支沿革

| 分支 | 已完成的工作 |
| --- | --- |
| `main`、`fix/logo-free-calculator` | 单文件离线计算器与去标识修复。 |
| `m0/rule-engine` → `m1/backend` | v1 引擎、旧版对拍、数据库迁移、申报与审核服务。 |
| `m2/frontend` → `m3/backtest` | 三角色页面、合成演示库及历史成绩回溯。 |
| `m4/ai-basics` → `m4/real-forms` → `m4/ui-style` → `m4/labeling` | 名单解析与比对、真实表单适配与人工标注工具。 |
| `codex/platform-readme-rules`、`feat/offline-scan-evaluation` | 学院成绩导入、v2 扩展、本机演示与离线 OCR 评测。 |
| `feat/document-2020-023` | 红头文件核算、能力分审核更正、明细复核与学校报送。 |

## 接手与建库

从平台分支启动，本机环境配置、管理员创建和演示账号见[本机运行说明](../docs/本机运行.md)。

```bash
git clone --branch feat/document-2020-023 https://github.com/WHHWWHHWWHHWWHHW/zongce-calculator.git
cd zongce-calculator
uv sync --frozen
# 按本机运行说明配置数据库和 JWT 密钥后执行
uv run zongce init-db
uv run zongce load-rules rules/ujn-2020-023.json --catalog rules/ability-catalog-xxgc-2020.json
```

数据库迁移当前为 `0007`。已有数据库也使用 `init-db` 升级。管理员新建学年时选择 `ujn-2020-023 1.0.0`。学年绑定决定计分口径，历史 v1 和 v2 按各自规则复算。[规则与例题](../docs/按023号文件核算.md)

旧库优先从公示恢复学年班级，缺少证据时用账号班级初始化。学院管理员可在“学年与规则”按学年、账号和核定依据纠错，关账后也可办理。已关闭学年的成绩和附件 3 按归档名单查询。第二课堂按学校下发的学年汇总导入。已被旧日期规则拒收的行须重导，迁移会释放已保存积分上的日期待办。[学年班级与学校积分文件](../docs/按023号文件核算.md#学年综测归属班级)

关账前，`services.years.year_students` 按学年取在籍学生，以及有当年学院录入项、已提交或已通过申报、附减分台账、已关联本人的未结导入待办或核算成绩的学生。补录、名单比对、重算、公示、导出和关账共用这一范围。管理员可以继续处理已停用学生的当年业务，账号登录仍受停用状态限制。

关闭学年会在同一事务检查整份归档名单。学年状态接口遇到缺项返回 HTTP 409，`error.details` 提供学号、姓名、班级和原因，未匹配行另带来源批次及行号。管理员可以用 `GET /api/v1/years/{year_id}/unassigned-students` 核对全学年未归班学生。附件 3 下载响应的 `X-Unassigned-Students` 为导出时的人数。[关账和报送操作](../docs/按023号文件核算.md#学年综测归属班级)

## 业务与代码入口

| 业务 | 维护入口 |
| --- | --- |
| 权限、账号、学年与规则绑定 | [接口](src/zongce_backend/routers/)、[数据模型](src/zongce_backend/models/entities.py)、[数据库迁移](migrations/versions/) |
| 申报、材料及人工审核 | [申报与审核](src/zongce_backend/services/declarations.py)、[能力分核验](src/zongce_backend/services/ability_review.py)、[计分目录](../rules/ability-catalog-xxgc-2020.json) |
| 学院成绩、逐项扣分与重复申报 | [成绩导入](src/zongce_backend/services/college.py)、[扣分台账与能力分去重](src/zongce_backend/services/events.py) |
| 计分、核算前检查与导出 | [核算快照](src/zongce_backend/services/scoring.py)、[资料检查](src/zongce_backend/services/readiness.py)、[班级排名与普通 Excel](src/zongce_backend/services/ranking.py)、[公示与异议](src/zongce_backend/services/publications.py) |
| 名单辅助比对 | [比对服务](src/zongce_backend/services/ai_review.py)、[解析与本机 OCR](../ai/pipeline/src/zongce_ai/) |

## 023 号能力分审核与更正

班级审核员处理本班已提交的申报，学院管理员可复核已通过的申报，所有更正均须填写理由。班级审核员和学院管理员均不能自审。学校文件要求核对的事实和边界样例见[审核操作说明](../docs/按023号文件核算.md#能力分审核改分与成绩显示)。

- `POST /api/v1/declarations/{declaration_id}/review` 处理审核工作台请求。人工确认后的批量审核调用同一审核服务。固定档次、按次数项目按目录重算。更正时发送 `action: "adjust"` 和 `facts` 中有变化的字段。字段省略表示沿用原值，显式传 `null` 表示清空。以材料确定奖级、次数、团队人数和位次后，后台保存事实、建议分、核准分及审计记录。酌情项目按目录范围提交 `score` 和理由。[接口契约](../docs/api/openapi.json)
- 公益劳动按该生该学年的学院总次数核对，只能使用基础 10 次以外的次数。宿舍检查均分须满 90 分，学年只可核准一次。缺来源或存在未解决的来源冲突时，请先在“成绩表导入”补录或处理待办。审核事务对同一学生的申报串行检查，重审同一笔时排除其原占用额度。
- 学院导入本学年通选课成绩或在“单项补录”核定加权平均分。接口字段为 `elective_average`，存放在学院成绩表中。通选课按人、学年核准一次。未申报者无需补通选课成绩。原表中同时出现的算术平均分和绩点不参与此项。
- 活动名单写明班级时，用该班级和姓名匹配账号。其他班同名、同班存在重复账号时均留待核实名册。原件只写姓名时，唯一候选仍需人工确认。若带学号的来源表记载了不同班级，请核实活动当时的班级，再处理个人申报。[原表核对结果](../docs/reports/2025-2026-能力分核验.md#按原班级和姓名补核全部列名)
- 校园文化活动获奖与未获奖参与按同一具体项目的事项编号核对。名单有重复时保留审核记录，计分取最高项。遇到多奖级、多角色或多人同名时先核对项目与人员。缺少必要编号的名单比对建议会转入人工审核。
- **升级已有学年**时，打开“核算与排名”检查待办。旧错分、重复占用年度次数或后续来源变动均按当前事实复核。先核实来源，再由学院管理员在“审核工作台 → 已通过”定位原申报，更正或驳回，并重新核算。明细预估会提示有问题的申报及原因。问题清除并重算后，才可生成该班正式排名、排名 Excel 或新公示。

## 成绩字段与 Excel

| 字段 | 来源与含义 |
| --- | --- |
| `ability_approved_total`（能力分审核合计） | 核算时所有已通过申报的原始分值之和，包括后来因重复、来源或封顶而未计入的部分。历史快照缺少申报明细时返回空值。 |
| `ability_total`（能力分实际计入） | 读取计分引擎的能力分分项。明细核算执行核验、去重、各组封顶及 50 分总上限。直接录入综合素质净分时额外计入 0。 |

学生成绩页、班级排名及普通 `.xlsx` 共用上述字段。Excel 将两项写成数值，显示四位小数。旧核算快照从已保存的引擎分项读取实际值，历史公示继续展示发布时的快照。学校报送 `.xls` 按附件 3 原九列输出。[报送说明](../docs/按023号文件核算.md#按学校附件-3-报送)

2025–2026 学年原表已用于核对审核结果、学生页面和实际下载的两种 Excel。样本口径、核对数量与待人工认定的记录见[学年原表核验报告](../docs/reports/2025-2026-能力分核验.md)。

## 验证与后续工作

本机回归入口为 `bash scripts/check.sh`，前端运行 `pnpm lint`、`pnpm typecheck`、`pnpm test` 和 `pnpm test:e2e`。能力分回归覆盖拆单及并发审核、来源冲突、历史错分、酌情分值边界、旧快照和实际下载的 Excel。浏览器用例从学生提交申报开始，经过管理员更正奖级，最终检查学生看到的 55 分审核合计与 50 分实际计入。[后端回归](tests/test_event_scoring.py) · [浏览器回归](../frontend/e2e/scored-awards.spec.ts) · [本次验证记录](../docs/PROGRESS.md)

历史回溯曾核对一个班的 36 人，原表缺少分项小计。历史总分对拍和舍入差异见[回溯报告](../docs/reports/backtest-20261021.md)。本机开发可以继续使用合成数据。独立脱敏扫描件的 OCR 准确率和人工审核耗时仍需实测。本机已用合成数据验证 SQLite 与上传附件一同恢复，在隔离目录重新登录后核对了归档成绩、证明材料和报送行。正式部署还需在选定的目标环境验证 HTTPS、备份和恢复。学校报送系统的实际接收需由有权限的报送人核验。[OCR 评测说明](../ai/eval/README.md)
