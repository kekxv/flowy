# 项目排期甘特图实施计划

> **供执行人员参考：** 按任务逐项实施，并使用复选框跟踪进度。可采用当前会话逐项实现，或为每项任务安排独立实现与审查。

**目标：** 将现有里程碑甘特图扩展为可用的项目排期视图，支持问题和需求、队列调整、计划日期、工时预估、实际工时及逾期提示。

**架构：** 以里程碑作为甘特图排期范围，以问题/需求作为任务行。在问题与里程碑的关联记录中保存排序；通过现有问题和里程碑 API 提供预估工时、汇总实际工时，并分别计算日历逾期与工时超支。扩展现有 React 甘特图和问题表单，不引入图表库。

**技术栈：** FastAPI、SQLAlchemy、Alembic、Pydantic、React 19、TypeScript、Tailwind CSS、react-i18next、现有 pytest/Vitest 环境。

**规格：** `docs/superpowers/specs/2026-12-15-project-scheduling-gantt.md`

## 全局约束

- 甘特图以里程碑作为排期范围，保留现有任务关联方式。
- 队列调整按里程碑分别保存，不自动改写任务计划日期。
- 预估工时按毫秒保存，界面按小时输入和展示。
- 内置报告模板以当前里程碑任务和所选日期范围即时生成 Markdown，不持久化报告快照。
- 报告范围内没有完整计划日期的任务单独列为未排期；工时汇总使用这些任务当前累计的实际工时。
- 进行中任务的截止日期早于今天才算逾期；终态任务不显示当前逾期。
- 只有非零预估工时被实际工时超过时，才标记工时超支。
- 日期统一使用 `YYYY-MM-DD`；截止日期不得早于开始日期。
- 沿用现有轻量 React/CSS 实现，不增加图表依赖。
- 保留现有问题、里程碑和权限行为，支持中英文界面。

## 重点审查场景

- 同一任务属于多个里程碑时，在一个里程碑调整顺序不能改变它在其他里程碑的顺序；加入队列 API 测试。
- 预估工时为零、缺失或恰好等于实际工时时不能误报超支；加入工时汇总测试。
- 截止日期是今天或任务已进入终态时不能误报当前逾期；加入排期状态测试。
- 无效日期或截止日期早于开始日期时应拒绝保存；加入问题 API 测试。
- 空里程碑和没有排期日期的任务不能画出 NaN 或误导性时间条；加入甘特图组件测试。
- 报告日期范围边界、未排期任务和空里程碑不能遗漏或重复统计；加入报告生成 API 测试。

---

### Task 1：任务一：提供排期顺序、预估工时和实际工时

**文件：**
- 修改：`backend/app/models/issue.py`
- 修改：`backend/app/services/issue_service.py`
- 修改：`backend/app/schemas/issue.py`
- 修改：`backend/app/api/v1/issues.py`
- 修改：`backend/app/api/v1/milestones.py`
- 新建：`backend/alembic/versions/e023_issue_schedule_order.py`
- 测试：`backend/tests/test_api_issues.py`
- 新建测试：`backend/tests/test_api_milestones.py`（仓库目前没有里程碑 API 测试文件）

**接口约定：**
- 问题新建/更新接受 `time_estimate_ms: int`，默认值为 `0`。
- 里程碑任务列表返回关联记录上的 `schedule_order`、问题的 `time_estimate_ms`，以及该问题所有 `TimeEntry.duration_ms` 之和 `actual_time_ms`。问题新建、详情和更新接口返回 `time_estimate_ms`。
- 新增 `POST /milestones/{milestone_id}/issues/{issue_id}/reorder`，接受 `{ "direction": "up" | "down" | "top" }`，并返回重新排序后的里程碑任务列表。只能调整该里程碑内的活动任务；终态任务排在活动任务之后；最终顺序从 0 开始连续编号。
- 无权限或无效的顺序调整按现有 API 错误格式返回，且不修改数据。

- [x] **步骤 1：编写失败的 API 测试。** 覆盖预估工时新建/更新/序列化、实际工时汇总、上移/下移/置顶并在重新读取后保持顺序、多里程碑间顺序互不影响、终态任务稳定性及编辑权限。
- [x] **步骤 2：运行针对性测试。** 执行 `cd backend && uv run pytest tests/test_api_issues.py tests/test_api_milestones.py -q`，确认目前缺少工时/顺序响应字段和重排接口。
- [x] **步骤 3：添加预估工时和里程碑顺序存储。** 在问题新建/更新模式中加入 `time_estimate_ms`；在 `issue_milestones_table` 保存 `schedule_order`。通过 Alembic 将已有关联按问题 `created_at, id` 确定初始顺序；新关联追加到末尾。增加日期校验，要求格式为 `YYYY-MM-DD` 且截止日期不早于开始日期。
- [x] **步骤 4：实现重排接口和工时汇总。** 在指定方向调整里程碑内活动任务，保存连续的关联顺序值，检查问题编辑权限，按排期顺序返回任务，并用批量查询汇总实际工时，避免 N+1 查询。
- [x] **步骤 5：重跑后端针对性测试。** 再次执行 `cd backend && uv run pytest tests/test_api_issues.py tests/test_api_milestones.py -q`，确认相关测试通过。

### Task 2：任务二：在问题新建和编辑流程中设置计划日期与预估工时

**文件：**
- 修改：`frontend/src/api/issues.ts`
- 修改：`frontend/src/pages/IssueCreatePage.tsx`
- 修改：`frontend/src/pages/IssueEditPage.tsx`
- 修改：`frontend/src/locales/zh.json`
- 修改：`frontend/src/locales/en.json`
- 测试：`frontend/src/pages/IssueCreatePage.test.tsx`
- 新建测试：`frontend/src/pages/IssueEditPage.test.tsx`（验证存储毫秒回填为小时并正确换算保存）

**接口约定：**
- 前端问题类型和请求参数加入 `time_estimate_ms`；里程碑甘特任务类型加入 `schedule_order` 与 `actual_time_ms`。
- 新建/编辑表单以小时作为输入状态，在 API 边界换算为毫秒。
- 预估工时标签和提示文字使用国际化键；空值或 0 提交为 0。

- [x] **步骤 1：添加失败的表单测试。** 检查预估工时输入、小时到毫秒的提交换算、编辑时回填换算，以及非法日期范围会显示本地化错误并阻止提交。
- [x] **步骤 2：运行 `cd frontend && npm test -- IssueCreatePage.test.tsx`**，确认预估工时输入或日期校验尚未实现。
- [x] **步骤 3：添加类型和预估工时输入。** 在新建/编辑页面增加字段，提交时将小时换算为毫秒，并保留现有权限和日期行为。
- [x] **步骤 4：补充中英文文案。** 增加预估工时、日期范围无效和保存结果相关文案。
- [x] **步骤 5：重跑 `cd frontend && npm test -- IssueCreatePage.test.tsx`**，确认表单用例通过。

### Task 3：任务三：支持在甘特图调整顺序并查看交付风险

**文件：**
- 修改：`frontend/src/components/GanttChart.tsx`
- 修改：`frontend/src/pages/MilestonesPage.tsx`
- 修改：`frontend/src/locales/zh.json`
- 修改：`frontend/src/locales/en.json`
- 新建：`frontend/src/components/GanttChart.test.tsx`

**接口约定：**
- `GanttItem` 包含 `issue_type`、`priority`、关联顺序 `schedule_order`、`time_estimate_ms`、`actual_time_ms` 及现有日期/状态字段。
- `GanttChart` 接收 `onReorder(milestoneId, issueId, direction)` 回调；只有有编辑权限的任务行才显示顺序控制。
- `GanttChart` 接收 `onUpdate(issueId, patch)` 回调，供行内编辑开始日期、截止日期和 `time_estimate_ms`；保存时调用现有问题更新 API。
- 导出 `getScheduleRisk(item, today)`，返回 `{ overdueDays: number; overEstimateMs: number }`；按规格规则不逾期/未超支时对应值为 0。

- [x] **步骤 1：编写失败的组件测试。** 覆盖顺序按钮和回调、行内日期/工时编辑、问题/需求类型、预估/实际工时展示、日历逾期与工时超支的独立提示、终态、今天截止、缺失预估、空排期，以及无日期任务不显示计划时间条。
- [x] **步骤 2：运行 `cd frontend && npm test -- GanttChart.test.tsx`**，确认新增交互尚未实现。
- [x] **步骤 3：在每个里程碑分组中显示顺序控制、行内编辑和排期信息。** 调整顺序或保存编辑后调用 API、刷新排期，并显示本地化成功/错误反馈。
- [x] **步骤 4：实现交付风险提示。** 分开计算日历逾期与工时超支；以无障碍方式展示日期、工时和问题类型。
- [x] **步骤 5：修正时间范围和甘特条计算。** 覆盖无日期、单日排期、日期在可视范围外及空里程碑；没有开始和截止日期的任务标记为未排期且不画计划时间条；其他时间条限制在时间轴范围内，不产生 NaN 几何值。
- [x] **步骤 6：重跑 `cd frontend && npm test -- GanttChart.test.tsx`**，确认组件用例通过。

### Task 4：任务四：联通里程碑甘特图并完成集成检查

**文件：**
- 修改：`frontend/src/pages/MilestonesPage.tsx`
- 修改：`frontend/src/pages/MilestoneDetailPage.tsx`
- 修改：`frontend/src/api/issues.ts`
- 修改：`frontend/src/locales/zh.json`
- 修改：`frontend/src/locales/en.json`
- 测试：`frontend/src/pages/MilestonesPage.test.tsx`
- 验证：`backend/tests/test_api_issues.py`、`backend/tests/test_api_milestones.py`、`frontend/src/components/GanttChart.test.tsx`

**接口约定：**
- 在 `frontend/src/api/issues.ts` 增加 `reorderMilestoneIssue(milestoneId: string, issueId: string, direction: "up" | "down" | "top")`。
- 里程碑页按排期顺序载入任务并将重排回调传入 `GanttChart`；里程碑详情的任务行展示预估和实际工时。

- [x] **步骤 1：添加失败的里程碑页面测试。** 检查问题和需求按排期顺序展示；点击移动后调用接口并刷新甘特图。
- [x] **步骤 2：运行 `cd frontend && npm test -- MilestonesPage.test.tsx`**，确认重排交互尚未实现。
- [x] **步骤 3：接入重排 API、刷新逻辑和本地化反馈。** 在里程碑详情任务列表显示预估和实际工时。
- [x] **步骤 4：运行针对性后端与前端检查。** 执行 `cd backend && uv run pytest tests/test_api_issues.py tests/test_api_milestones.py -q` 和 `cd frontend && npm test -- GanttChart.test.tsx MilestonesPage.test.tsx IssueCreatePage.test.tsx && npm run build`，确认命令通过。

### Task 5：任务五：通过内置模板自动生成排期报告

**文件：**
- 新建：`backend/app/services/schedule_report_service.py`
- 新建：`backend/tests/test_api_milestone_reports.py`
- 修改：`backend/app/api/v1/milestones.py`
- 新建：`frontend/src/components/schedule/ScheduleReportDialog.tsx`
- 新建：`frontend/src/components/schedule/ScheduleReportDialog.test.tsx`
- 修改：`frontend/src/pages/MilestonesPage.tsx`
- 修改：`frontend/src/locales/zh.json`
- 修改：`frontend/src/locales/en.json`

**接口约定：**
- 新增 `POST /milestones/{milestone_id}/reports/generate`，接受 `{ "template_key": "weekly_schedule" | "milestone_delivery" | "risk_register", "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD", "language": "zh" | "en" }`。
- 接口返回 `{ "title": string, "content": string, "generated_at": string, "start_date": string, "end_date": string, "milestone_name": string }`；`content` 为已填入实时里程碑/问题/需求/工时数据的 Markdown。
- 日期范围必须有效，且结束日期不早于开始日期。只统计计划日期与范围有交集的任务；没有完整计划日期的任务放在未排期部分。逾期只统计当前非终态任务；实际工时使用当前累计记录。
- 三种内置模板分别生成周排期汇报、里程碑交付进度报告、逾期与工时超支风险清单。报告生成时间和统计日期范围写入报告正文。
- 前端弹窗支持选择里程碑、模板、日期范围和报告语言；报告从实时数据自动生成并只读展示，条件变化后自动刷新，也可以手动刷新、复制和下载 `.md` 文件。

- [x] **步骤 1：编写失败的报告 API 测试。** 覆盖三种模板、问题和需求统计、日期范围边界、未排期任务单列、完成度、预估/实际工时、逾期/超支风险、无数据里程碑、无效日期范围及中英文输出。
- [x] **步骤 2：运行 `cd backend && uv run pytest tests/test_api_milestone_reports.py -q`**，确认报告生成路由和服务尚不存在。
- [x] **步骤 3：实现报告数据汇总和 Markdown 模板。** 在 `schedule_report_service.py` 中按指定里程碑和日期范围读取任务与实际工时，确定性地生成三类中文/英文报告；在里程碑 API 中加入经过认证的生成路由。
- [x] **步骤 4：实现报告生成弹窗。** 从甘特图入口打开弹窗，加载选择项，调用生成接口，只读展示返回正文，并实现自动刷新、手动刷新、复制和下载 Markdown。
- [x] **步骤 5：编写并运行报告弹窗测试。** 验证模板/日期提交、报告只读展示、自动更新、复制/下载行为和 API 错误提示；执行 `cd frontend && npm test -- ScheduleReportDialog.test.tsx` 并确认通过。
- [x] **步骤 6：验证整合后的排期与报告功能。** 执行 `cd backend && uv run pytest tests/test_api_issues.py tests/test_api_milestones.py tests/test_api_milestone_reports.py -q` 和 `cd frontend && npm test -- GanttChart.test.tsx MilestonesPage.test.tsx IssueCreatePage.test.tsx ScheduleReportDialog.test.tsx && npm run build`，确认命令通过。
