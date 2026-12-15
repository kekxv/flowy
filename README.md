# Flowy

轻量级问题追踪和需求管理平台，支持企业微信机器人集成

## 功能特性

- **问题与需求追踪** — 支持 Bug 和 Feature 类型，完整 CRUD 操作
- **测试管理** — 公开测试申请表单、审核与测试人员分配、多轮测试结果、可打印测试报告及仪表盘统计
- **企业微信机器人** — 通过机器人创建/更新/关闭/解决问题，自动分配给关联用户
- **项目角色管理** — project_lead, backend_dev, frontend_dev, tester, ui_designer, devops, clerk, member
- **里程碑** — 进度追踪，发布/关闭/重新打开工作流
- **甘特图排期** — 里程碑内排列问题与需求，设置计划日期和预估工时，查看累计实际工时、逾期和工时超支
- **排期报告** — 从里程碑甘特图生成周排期、交付进度或风险清单，可编辑、预览、复制和下载 Markdown
- **时间追踪** — 按用户按问题的计时器，记录工作时长
- **评论系统** — 支持 Markdown，嵌套回复，状态审核
- **外部链接** — 通过 OAuth 或 PAT 连接 Gitea/GitHub，关联问题和 PR，自动同步
- **通知系统** — Webhook 和企业微信通道，多事件规则
- **权限管理** — admin, project_lead, feature owner, reporter 细粒度访问控制
- **国际化** — 中文和英文支持

### 里程碑排期与报告

进入「里程碑」并切换到「甘特图」，可以按月、季度或全范围查看问题和需求的计划日期。任务行支持提前一位、延一位和置顶来调整队列；点击「插队并开始」会将任务设为进行中并排到队首。每位成员最多同时处理 3 项；超过时需选择要退回待处理的任务，多人任务会逐位成员检查。调整顺序不会自动修改任务日期。具备问题编辑权限的用户可以直接编辑计划起止日期和预估工时。实际工时取时间追踪中已保存的记录；逾期和超出预估工时分别提示。

点击「生成报告」可选择里程碑、周排期汇报/里程碑交付报告/逾期与超支风险清单模板、日期范围及中英文。报告按计划日期与范围的交集统计，没有完整日期的任务单列为未排期。报告自动按模板生成，只读展示，不保存历史快照；可预览、复制或下载 `.md` 文件。手机上甘特图改为任务卡片，插队、延期和负责人入口适配触控操作。

界面示例：[甘特图排期](docs/screenshots/project-scheduling-gantt.png)、[手机版排期](docs/screenshots/project-scheduling-gantt-mobile.jpg)、[模板报告](docs/screenshots/project-scheduling-report.png)。[实施验证记录](docs/superpowers/validation/2026-12-15-project-scheduling-gantt.md)包含测试结果和已知完善项。

## 注册策略

系统采用**首次开放注册**策略：
- 当系统没有任何用户时，允许注册，第一个注册用户自动成为管理员
- 一旦有用户后，注册功能自动关闭
- 后续用户只能由管理员通过管理面板手动创建
- 管理员可以重置用户密码

## 企业微信机器人

### 支持命令

#### 测试管理
- `/test [编号或标题]`（中文 `/测试`）— 查询测试状态、测试人员、最近一次版本和结果，并返回测试报告链接；不带参数时列出最近测试申请
- `/test report <编号或标题>` — 查看对应测试报告链接

网页测试管理支持生成一次性测试申请收集链接；测试人员须由管理员授予 `tester` 项目角色。同一测试申请在测试中、测试成功或测试失败时，可由有权限的人员连续提交多份 Markdown 报告；历史报告保留，最新报告结论更新申请状态。申请附件和每份报告附件分别限制 10 个，文件大小受系统上传限制约束。详情页按报告、申请详情、流转记录分区，全部历史报告以卡片展示，点击弹窗查看完整 Markdown 内容、附件并切换前后报告；详情页顶部固定预览全部报告，单份报告可从报告弹窗进入预览；预览支持 A4/A5 分页、25%–300% 缩放和适合宽度，确认后才调用系统打印。测试报告与结果还支持柱状图、折线图、饼图、Mermaid 流程图，编辑器可插入示例；详见[报告图表格式](docs/test-report-format.md)。

测试流程为：申请待审核 → 分配并等待测试 → 开始测试 → 结束测试并提交结果与报告 → 成功或失败。申请管理者和被分配的测试人员拥有一致的开始、结束权限；结束前必须填写版本、测试方式、步骤、实际结果和完整报告。测试目标、预期效果、当前现象、方式、步骤、结果、报告及流转说明支持 Markdown，公开采集表单也支持插入附件。重新测试保留历史报告。

#### 问题管理
- `/create [类型] <标题> [描述...]` — 创建问题（bug/问题/缺陷 或 feature/需求/功能/特性）
- `/collect [有效期分钟]`（中文 `/采集`）— 生成问题或需求采集页面，默认有效 24 小时，范围 5 分钟～7 天；需要 helper/admin 角色并绑定账号，提交一次后失效
- `/update <id> <字段> <值>` — 更新问题字段
- `/close <id> [原因]` — 关闭问题（状态→closed）
- `/resolve <id> [说明]` — 解决问题（状态→resolved）
- `/assign <id> <用户>` — 分配问题给用户
- `/priority <id> <级别>` — 设置优先级（critical/high/medium/low/trivial）
- `/comment <id> <内容>` — 添加评论
- `/comment <id> 追加 <内容>` — 将内容追加到问题描述（不创建评论；可引用消息后发送）

#### 查询命令
- `/list [all]` — 列出问题（默认显示我的，all 显示全部）
- `/stats` — 问题统计（按状态/优先级分组，显示进度条）
- `/soft [组件标识] [/all]` — 软件版本说明与下载信息（无参数列出全部组件最新版本，指定组件显示最新 5 个版本；`/all` 或 `--all` 查看全部历史版本，上传文件先显示确认下载页面，链接有效期为 1 小时）

#### 里程碑管理
- `/milestone create <名称>` — 创建里程碑
- `/milestone list` — 列出所有里程碑
- `/milestone close <id>` — 关闭里程碑
- `/milestone stats <id>` — 查看里程碑统计

#### 用户管理（管理员）
- `/add_user <wechat_id> [角色]` — 添加机器人用户
- `/remove_user <wechat_id>` — 移除机器人用户
- `/set_role <wechat_id> <角色>` — 设置用户角色（admin/helper/viewer）
- `/list_users` — 列出机器人用户

#### 账号绑定
- `/bind <token>` — 绑定 Flowy 账号（管理员生成绑定令牌）

### 自动分配

当用户通过企业微信机器人创建问题时，如果该用户已绑定 Flowy 账号，问题会**自动分配给该用户**。

### 指令格式

创建问题支持完整格式：
```
/create [类型] <标题> [描述内容...]
```

- **类型**：可选，支持中英文（bug/feature/问题/需求/功能/缺陷/特性），默认 bug
- **标题**：必填，第一个非类型参数
- **描述**：标题后的所有文本，引用消息内容也会追加到描述

示例：
```
/create bug 登录页面崩溃 用户点击登录按钮后页面白屏
/create 需求 用户导出功能 支持导出 CSV 和 Excel 格式
/创建 问题 接口超时 查询用户列表接口响应时间超过 5 秒
/comment #12345678 追加 补充复现步骤：切换到英文后重试
```

引用消息后执行 `/create` 会将引用内容一并写入描述；执行
`/comment <id> 追加` 则会把命令文本和引用内容都追加到该问题的描述详情中，而不是新增评论。

## 技术栈

| 层级 | 技术 |
|------|------|
| 后端 | Python 3.11, FastAPI, SQLAlchemy (async), SQLite |
| 前端 | React 19, Vite, Tailwind CSS 4, react-i18next |
| 包管理 | uv (Python), npm (Node) |
| 认证 | JWT (bcrypt) |
| OAuth | Gitea, GitHub |

## 快速开始

### 开发环境

```bash
# 后端
cd backend
cp .env.example .env    # 编辑密钥
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 0.0.0.0

# 前端
cd frontend
npm install
npm run dev
```

访问 `http://localhost:5173` — 第一个注册的用户自动成为管理员。

### Docker 部署

```bash
cp .env.example .env
docker compose up -d
```

单镜像打包后端（FastAPI + Uvicorn）和前端（Nginx 静态文件），监听 80 端口。

#### 数据持久化

`.env.example` 中已配置：
- `DATABASE_URL=sqlite+aiosqlite:////data/flowy.db` — 数据库文件
- `UPLOAD_DIR=/data/uploads` — 机器人附件存储

确保 `flowy_data` 卷正确挂载到 `/data` 目录，数据会在容器重启后保留。

## 项目结构

```
flowy/
├── backend/
│   ├── app/
│   │   ├── api/v1/       # REST API 端点
│   │   ├── core/         # 加密、事件分发
│   │   ├── models/       # SQLAlchemy 模型
│   │   ├── schemas/      # Pydantic 验证模式
│   │   └── services/     # 业务逻辑、外部集成、通知、同步、企业微信机器人
│   ├── alembic/          # 数据库迁移
│   └── pyproject.toml
├── frontend/
│   └── src/
│       ├── api/          # API 客户端
│       ├── pages/        # 页面组件
│       ├── components/   # 布局、UI 组件
│       ├── locales/      # 国际化（zh.json, en.json）
│       └── store/        # Zustand 状态管理
├── .env.example          # 环境变量模板
├── docker-compose.yml
└── README.md
```

## 配置说明

### 环境变量

| 变量 | 描述 |
|------|------|
| `DATABASE_URL` | SQLite 数据库路径（默认：`sqlite+aiosqlite:////data/flowy.db`） |
| `UPLOAD_DIR` | 机器人附件存储目录（默认：`/data/uploads`） |
| `FRONTEND_URL` | 前端 URL，用于通知链接和 OAuth 回调 |
| `JWT_SECRET` | JWT 签名密钥 |
| `ENCRYPTION_KEY` | 敏感数据加密密钥（Fernet） |
| `SYNC_INTERVAL_MINUTES` | 外部问题同步间隔（分钟） |

### OAuth 配置

1. 在 GitHub/Gitea 开发者控制台注册 OAuth 应用
2. 设置回调 URL：`{frontend_url}/api/v1/external/connections/oauth/callback`
3. 在管理面板填写 Client ID 和 Client Secret

### 管理面板

管理员可以通过管理面板（`/#/admin`）：
- 查看系统统计（用户数、问题数、开放/关闭问题数）
- 创建新用户（用户名、邮箱、密码、显示名称、角色）
- 编辑用户信息（显示名称、昵称、项目角色）
- 切换用户管理员/成员身份
- 激活/停用用户账号
- 重置用户密码
- 配置 OAuth 连接
- 配置企业微信机器人

## 许可证

MIT
