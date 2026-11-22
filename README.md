# FutureLens

FutureLens **V1.3** 支持海外 AI 资讯、可追溯的结构化事件分析、影响关系、假设推演和可验证预测。预测支持历史基准频率、版本快照、人工结果核验和留出回测。

V1.3 的 Windows 本机 Demo 使用真实官方资讯、自编业务演示和官方档案回测。Google Gen AI Python SDK 与 Hugging Face Transformers 的正式发布可逐条追溯，历史验证可切换 vLLM 和 Transformers 两个独立数据集。模型调用上限为 0，真实资讯的自动事件分析待单独授权验收。启动、完整演示、数据条款、测试和风险见 [V1 Demo 交付指南](docs/V1_DEMO_DELIVERY.md)。

技术栈：Next.js 16 / React / TypeScript / Tailwind CSS 4；Python 3.12+ / FastAPI / Pydantic / SQLAlchemy；PostgreSQL / Alembic；pytest / Vitest。依赖由 `backend/uv.lock` 和 `frontend/package-lock.json` 锁定。

## 已实现范围

- 11 类领域对象及 Event–Entity 关联表，跨领域可扩展，V1 API 仅开放 AI。
- OpenAI News、GOV.UK / DSIT 和两家官方 GitHub 发布机构的真实元数据。保留来源、发布时间、获取时间、原文和逐源健康状态。Hugging Face 博客连接超时由同机构的正式版本发布源补足，GDELT 作为可选的第三方索引。
- 可替换数据源与模型适配层：官方 Qoder Agent SDK（需显式独立授权）及 OpenAI-compatible HTTP。
- 严格结构验证、引用出处校验、认知类别校验、事务存储、输入快照/哈希/提示词版本、重复请求复用。
- 事件变化、受影响主体、直接和间接影响、证据及不确定性的关系列表。历史已存事件可离线整理，未来可从变化或影响 UUID 继续推演。
- 资讯列表、事件详情、结构化分析三个页面；加载/空态/错误、来源与数据类型筛选、分页。
- 自编演示资料必须主动加载，始终显示“非实时、非模型”；真实来源失败不会自动切换演示。
- 迁移、OpenAPI、统一错误响应、请求编号与无密钥日志、后端及前端测试。

2026-11-22 Codex 接管及 M1–M4 验收见 [接管状态](docs/CODEX_HANDOFF_STATUS.md)。

实际执行结果和未验证事项见 [验收记录](docs/verification.md)，设计见 [架构](docs/architecture.md)，过程见 [开发记录](docs/development-log.md)。

## 演示访问保护

Windows 本机开发通过 `scripts/dev.ps1 backend` 和 `scripts/dev.ps1 frontend` 进入免登录模式。打开 [本机工作台](http://127.0.0.1:3000) 即可使用。此模式要求回环地址，仍校验写入请求的来源。以下 Basic 用户名和密码用于共享演示、Compose 和常规服务启动。

前端全部路由（含静态资源、RSC 与 API 重写）和后端业务接口、`/docs`、`/openapi.json` 均要求 HTTP Basic 凭证。匿名或错误凭证返回 401；未配置口令则拒绝访问，不回退成公开模式。后端只有精确 `/health` 的 GET/HEAD 豁免认证；实际健康路由为 GET，未实现的 HEAD 仍可返回 405。

在项目根目录运行（需要 uv / Python）：

```powershell
uv run --project backend python scripts/init_access.py
```

脚本仅在不存在时生成独立 `.env.access`，不修改已有 `.env`、不重置已有口令。浏览器原生登录框输入其中的 `DEMO_ACCESS_USERNAME` 和 `DEMO_ACCESS_PASSWORD`；请在本机编辑器查看，不要发到聊天、截图或提交源码。凭证只由服务端加载，不进入前端 bundle。修改口令后重启后端；Compose 环境重启两端。

新公网域名必须精确加入允许列表，禁止通配域名：

```powershell
uv run --project backend python scripts/init_access.py --public-origin https://你的实际域名
# 然后重启后端；此命令本身不会创建隧道或发布网站。
```

只通过 HTTPS 分享，保持 8000/数据库端口回环监听。共享口令不是多用户账户系统，没有单用户撤销、生产限流或多用户配额；知晓口令者可使用读写接口。本轮已有经定向测试验证的本地尝试次数上限（见“调用保护与审计”），但不保证模型账单上限。2026-11-21 本机选择为 `qoder-sdk` / `qfmodel`，交付模板仍 disabled；登录不授予模型权限，用户重新批准前禁止真实推理。`.env.access` 已被现有 `.env.*` 忽略规则覆盖。

### 本机公网辅助脚本

`scripts/status_public.ps1` 只检查进程归属与匿名 GET；401 仅证明门禁，不证明登录或模型健康。`scripts/start_public.ps1` 会新建公网隧道，只有在明确决定分享后才运行：要求有效访问配置、新鲜生产构建、空闲端口，本机匿名 401 / 认证 200 / 未知 Host 拒绝后才发布；不自动构建、不杀占用端口的旧进程。新域名只精确加入 `.env.access`，不修改原 `.env`。

`scripts/stop_public.ps1` 仅停止路径、命令行和创建时间核验通过的本项目进程；默认保留 PostgreSQL，显式 `-StopDatabase` 才停数据库。历史纯 PID 或旧 URL 不作为服务在线证据。

此前仅静态解析并只读验证这些脚本，没有执行新版启动/停止完整生命周期，也没有重建隧道。已有公网曾通过访问限制测试，但当时收尾检查时隧道已不在运行，历史地址不是当前可用链接。本机 `next start` 曾实测可访问，仍有 `output: standalone` 建议使用独立服务器的警告；容器启动与该部署模式仍需单独验收。本次文档交接未复测部署状态。

## 安装与启动：Docker Compose（主方案）

需要 Docker Engine/Desktop + Compose v2。首次创建配置，不要覆盖已有 `.env`：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv run --project backend python scripts/init_access.py
# 编辑 POSTGRES_PASSWORD；仅使用 URL 安全的随机密码，或对 DATABASE_URL 密码进行 URL 编码。
docker compose up --build -d
docker compose logs -f backend frontend
```

- 前端：http://localhost:3000
- 后端健康：http://127.0.0.1:8000/health
- 接口文档：http://127.0.0.1:8000/docs
- OpenAPI：http://127.0.0.1:8000/openapi.json

后端启动会执行 Alembic upgrade 与幂等来源初始化，不自动抓资讯或加载演示。打开首页后点击“抓取最新资讯”。修改环境变量后重建/重启对应服务。

```powershell
docker compose down
```

这会停止容器而保留数据库卷；交接与升级不要附加 `-v`，应备份并迁移现有数据库，而不是删除卷。新增 Alembic `0002` 仅增建 `model_calls`，不重建旧业务表；2026-11-21 已在本机测试库和应用库验证迁移与 Alembic check，原有数据逐行哈希不变。此前验收机器无 Docker，不能将本机启动结果当作 Docker 构建通过。

## 本地开发：已有 PostgreSQL

需要 Node.js 22.9+、Python 3.12+、uv 和 PostgreSQL 16+。数据库名示例 `futurelens`，测试另建 `futurelens_test`；不要在正式库上跑集成测试。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv run --project backend python scripts/init_access.py
# 修改 DATABASE_URL 指向已有 PostgreSQL；密钥仅放服务端进程环境或根目录 .env。
Set-Location backend
uv sync --frozen --extra qoder
uv run --extra qoder alembic upgrade head
uv run --extra qoder python -m app.seed
uv run --extra qoder uvicorn app.main:app --host 127.0.0.1 --port 8000
```

另开终端：

```powershell
Set-Location frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

前端默认代理至 `http://127.0.0.1:8000`。如需改目标，在启动/构建前设置 `$env:BACKEND_URL`；这是服务端地址，不是模型密钥。前端不会读取根目录 `.env`；Next 重写在构建阶段解析，生产改目标后需重新构建。

Windows 也可从根目录使用：

```powershell
.\scripts\dev.ps1 migrate
.\scripts\dev.ps1 backend
# 另开终端
.\scripts\dev.ps1 frontend
```

## 本机无 Docker/PostgreSQL：Windows 验证辅助方案

这只是开发辅助，不替换 Compose，也不创建系统服务。必须在尚未创建 `.env` 的新项目中初始化，脚本拒绝覆盖已有配置：

```powershell
npm install --prefix .local --no-audit --no-fund @embedded-postgres/windows-x64@18.7.0-beta.19
uv sync --project backend --frozen --extra qoder
uv run --project backend --extra qoder python scripts/local_db.py start
.\scripts\dev.ps1 migrate
```

项目当前位于 `F:/work/qoder-fight/future`，代码、隐藏配置、依赖、验收产物和 PostgreSQL 数据均在该目录内。脚本生成随机本地数据库密码、根目录 `.env`，监听 `127.0.0.1:55432`，创建开发库和测试库；已初始化的项目会复用现有数据，不重置密码。

Windows PostgreSQL 在中文路径下初始化会遇到编码错误，因此辅助方案要求项目放在英文路径。二进制与数据库存放于 `.local/postgres-runtime`，实际位置记在 `.local/postgres-runtime-path`，不再使用系统临时目录。迁移前的项目与数据库暂保留为停用备份；后续仅从当前目录启动。请定期备份数据库，正式部署优先 Docker/正式 PostgreSQL。

```powershell
uv run --project backend --extra qoder python scripts/local_db.py status
uv run --project backend --extra qoder python scripts/local_db.py stop
```

停止只针对本项目记录的数据库进程，不删除数据。`.local/`、`.env`、`.env.access`、`.artifacts/`、依赖目录不应提交或共享；现有数据库通过受控备份迁移，见“安全交接与数据库迁移”。

## 模型接入

### 状态与选择（2026-11-21）

- **当前本机选择**：保留 `LLM_PROVIDER=qoder-sdk`、`LLM_MODEL=qfmodel`，不切换 Sonus；优先普通 Credits，不依赖 SOTA 专属额度，不自动轮试多个模型或供应商。`qfmodel` 不保证对其他账户可用，也不代表免费。
- **交付默认值**：`.env.example` 的密钥和模型为空、provider 为 `disabled`，已新增 `LLM_MAX_CALLS=0`；这是新接收者的安全默认值，不是本机仍无 PAT/模型配置的声明。界面“已配置”只表示必要变量齐全，不证明权限、余额或分析成功。
- **历史实测**：2026-11-21 授权、模型目录与用量查询成功；仅进行 **1 次获授权的真实分析**，返回 **502 `LLM_SDK_ERROR`**，原始异常已丢失，未新增 Event，31 条资讯保留。随后本地复现并修复了流清理缺陷，此前阶段 41 项定向测试通过；**不能据此认定它就是原 502 的根因**。真实分析成功全链路仍为 **0 条**，未知历史账单不能视为 0。
- **本轮边界**：离线故障定位、最小修复、本机增量迁移及定向回归，不发起真实模型请求；再次推理前必须获得用户新批准。当前不切换模型、不自动提高调用上限，不把离线替身结果计为真实成功。

Qoder SDK 与 OpenAI-compatible HTTP 两个适配器均保留，统一提供 `analyze(source_snapshot) -> AnalysisOutput` JSON 合约；服务层继续执行结构、引用、认知类别校验及事务存储。在此合约与供应商兼容性约束内，通过环境变量换模型/供应商无需重写业务逻辑；不硬编码密钥，不绑定作者个人账户。

### Qoder 官方 SDK

新接收者须使用自己合法取得的独立 PAT，并查询**自己账户**的实际模型目录和权限（SDK 提供 `get_available_models()`），将可用模型的 `value` 填入 `LLM_MODEL`，不能照搬作者的 `qfmodel`。确认账户费用及比赛对外部模型/数据传输的许可；不读取或复用编辑器内部令牌，不套用 Service Account 示例权限到 PAT。

```dotenv
LLM_PROVIDER=qoder-sdk
QODER_ACCESS_TOKEN=<接收者自己的合法独立PAT>
LLM_MODEL=<本账户目录中实际可用且获准使用的模型标识>
LLM_TIMEOUT_SECONDS=60
LLM_MAX_CALLS=0
```

执行 `uv sync --extra qoder` 并在运行命令中保留 `--extra qoder`；Docker 已安装此 extra。实现依据官方 SDK 1.0.17 的已检查接口，无工具、无 MCP/插件、不加载项目/用户指令文件、单轮、临时工作目录。SDK 启动本地 CLI，不是系统沙箱或免费公共模型 API；`max_turns=1` 不是金额上限，一次后端尝试仍可能包含 SDK 内部多次请求。

安装的 1.0.17 没有新版文档中的 Result `error_code` 字段：适配器仅使用实际存在的认证回调、`AuthNotConfiguredError` 和 `ProcessError.exit_code=41` 区分认证失败；未知错误不猜测原因，不解析错误文本。

适配器完整消费 SDK 流后才释放临时目录；前置配置/SDK 的 `ValueError` 不再冒充模型 JSON 错误，异常字段返回 `LLM_PROTOCOL_ERROR`，显式因果链及全超时异常组归为 `LLM_TIMEOUT`。审计只记录阶段、是否看到最终结果/流结束、白名单异常类型与数字退出码，不保存异常原文、stderr、模型原始输出或令牌；SDK 原始日志不向应用日志传播。已知 SDK 内部可能丢失原始错误类型，因此脱敏记录仍不保证还原所有上游错误。

### 独立备选：OpenAI-compatible HTTP

仅在用户另行批准选用时配置，不作为自动回退：

```dotenv
LLM_PROVIDER=openai-compatible
LLM_BASE_URL=<服务商提供的API根地址，包含其要求的/v1，不含/chat/completions>
LLM_API_KEY=<接收者自己的合法已授权密钥>
LLM_MODEL=<本账户实际有权限使用的模型>
LLM_MAX_CALLS=0
```

适配器向 `LLM_BASE_URL/chat/completions` 发送 JSON，要求支持 `response_format=json_object`、`max_tokens`、非流式返回和 `finish_reason=stop`。不兼容时明确报错，不静默删减约束或更换模型。外部必须 HTTPS；仅本机接口允许 HTTP。LLM 输出仍须经过 Pydantic 与引用校验，HTTP 200 不等于分析成功。

### 环境变量

后端配置优先级为 **进程环境变量 > `.env.access` > `.env`**。模型配置/密钥仅放服务端进程环境或根目录 `.env`，不得放进 `.env.access`、前端代码或 bundle；访问文件仅承载门禁及精确域名配置。高优先级旧值可能覆盖文件修改，变更后检查启动环境并重启相应服务。

| 变量 | 用途/默认 |
|---|---|
| DATABASE_URL | `postgresql+psycopg://...`；仅后端 |
| POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB | Compose 初始化数据库；生产勿使用示例密码 |
| LLM_PROVIDER | disabled / qoder-sdk / openai-compatible；模板默认 disabled，本机保留 qoder-sdk |
| QODER_ACCESS_TOKEN | 接收者自己的合法独立 PAT；模板为空，永不返回前端 |
| LLM_BASE_URL / LLM_API_KEY | 仅 OpenAI-compatible 使用；使用自己的合法 API key，模板密钥为空 |
| LLM_MODEL | 模板为空；须查询本账户目录/权限，本机 qfmodel 不保证对他人可用或免费 |
| LLM_MAX_CALLS | 非负整数，默认 0 禁止新调用；每个数据库自审计迁移以来的终身累计尝试总上限，详见调用保护 |
| LLM_TIMEOUT_SECONDS | 60，允许 1–180 |
| LLM_MAX_TOKENS | 4000，仅 HTTP 适配器使用，不是 Credits/费用上限 |
| FEED_TIMEOUT_SECONDS / FEED_MAX_ITEMS / FEED_MAX_BYTES | 20 秒 / 每源 30 条 / 4MB |
| ALLOW_DEMO | true；可关闭显式演示入口 |
| ALLOWED_ORIGINS | JSON 数组；`.env.access` 允许覆盖此项以登记精确演示域名 |
| DEMO_ACCESS_USERNAME / DEMO_ACCESS_PASSWORD | 独立 `.env.access`；口令至少 32 字符，无默认公开凭证 |
| DEMO_ALLOWED_HOSTS | 精确主机名 JSON 数组；辅助脚本含 localhost、127.0.0.1、[::1]、Compose 内部 backend |
| BACKEND_URL | Next 服务端代理目标；Compose 构建目标为 backend:8000 |
| OUTBOUND_PROXY | 可选显式 HTTP(S) 出站代理，仅 RSS 与 HTTP 模型适配器使用；默认直连，不隐式读取系统代理/NO_PROXY |
| LOG_LEVEL | INFO |
| TEST_DATABASE_URL | 仅测试；使用已有独立且以 `_test` 结尾的库 |

## 调用保护与审计

本轮加入本地尝试次数上限，并通过专用 PostgreSQL 数据库上的定向测试和本机增量迁移校验；这不是供应商账单保证或多用户配额系统。当前有效上限为 `0`，真实推理仍被禁止。

- **仅手动单条分析**：只有手动 `POST /api/v1/news/{id}/analyze` 可触发新推理，不由抓取、GET、启动、定时任务或自动多模型试跑触发。成功 Event 持久化并优先复用，即使 `LLM_MAX_CALLS=0` 也能返回已有成功结果，不新增尝试。
- **并发与准入**：每条资讯的锁与持久化 `running` 审计行共同阻止同一资讯并发调用；跨资讯以原子全局准入检查并预留名额，统计 `model_calls` 中**所有供应商、所有模型的全部尝试**，包括成功、失败、运行中及中断尝试。重启、更换凭证、模型或供应商均不重置累计值。
- **累计总上限**：`LLM_MAX_CALLS` 是非负整数，按**每个数据库自审计迁移以来的终身累计尝试数**执行，默认 0 阻止新调用；不是每月额度、滚动窗口、定时重置或计费硬上限。设为 1 只允许总计 1 次已审计尝试，不是“再调用 1 次”。以后须先查询累计数，再按用户新批准的次数相应增加总上限（如已累计 N 次、新批准 1 次，则总上限为 N+1）；**不得自动提高**。
- **事务与中断**：调用适配器**之前提交** `running` 预留行；验证通过的 Event/关系图结果与成功审计在同一事务中原子存储；失败审计在业务图事务回滚后仍保留。进程崩溃留下的 `running` 行继续占用累计名额并阻止同条资讯再次调用，必须由操作人员手工复核；没有自动重跑或超时租约，不能靠删审计记录恢复额度。
- **统计边界**：旧的未审计历史调用不回填、不伪造（包括上述历史真实失败）；审计计数为 0 不表示历史调用或未知账单为 0。`usage` 仅保留白名单中的 SDK result Credits/tokens 或 HTTP 响应提供的 token usage；未提供 Credits 时 `credits=null`（未知），不能写成 0 或免费，不按 tokens 猜算 Credits，不自动查询余额。一次后端尝试可能仍有 SDK 内部多次请求，本地次数上限不保证最大账单。

新增 **Alembic `0002` 仅增建 `model_calls`**，不重建旧业务表。列为 `id`、`news_item_id`、`request_id`、`provider`、`model_name`、`status`、`started_at`、`finished_at`、`duration_ms`、`stage`、`error_code`、`diagnostic`、`usage`；诊断须脱敏，用量仅保留白名单字段。本机迁移已完成；迁移前保存原有业务数据，并在测试库独立临时 schema 内验证恢复后回滚，迁移后 31 条资讯及其他原有业务行的哈希保持不变。迁移完成当时审计表为 0 行，不回填迁移前的历史失败调用。

### 只读审计检查

由操作人员在已完成迁移的目标数据库中执行；不触发模型、不修改数据。总计查询不能按供应商、模型或成功状态过滤：

```sql
BEGIN TRANSACTION READ ONLY;
SELECT COUNT(*) AS lifetime_audited_attempts FROM model_calls;
SELECT status, COUNT(*) AS attempts FROM model_calls GROUP BY status;
SELECT id, news_item_id, request_id, provider, model_name, status,
       started_at, finished_at, duration_ms, stage, error_code, diagnostic, usage
FROM model_calls
ORDER BY started_at DESC, id DESC
LIMIT 100;
COMMIT;
```

达到本地累计上限返回 **429 `LLM_CALL_LIMIT_REACHED`**，不调用适配器；这与供应商真实额度/限流错误不同，不应据此推断账户余额或供应商配额耗尽。

## 安全交接与数据库迁移

1. 交付源码、锁文件和空白配置模板，排除 `.env`、`.env.access`、`.local/`、`.artifacts/` 及依赖目录（如 `.venv/`、`node_modules/`）；不交付作者个人令牌、共享口令或运行时数据。需要保留的数据库以单独受控备份迁移，不直接打包上述目录。
2. 接收者从 `.env.example` 新建自己的 `.env`，保留空密钥/模型、`disabled` 与 `LLM_MAX_CALLS=0`，再按自己的授权填写；不得硬编码密钥或绑定作者账户。查询本账户模型目录/权限并确认普通 Credits 与实际费用，不假定拥有 `qfmodel`、免费用量或 SOTA 专属额度；不自动试跑模型。真实推理仍须用户新批准。
3. 在未携带旧 `.env.access` 的交付目录运行 `scripts/init_access.py`，生成**新的独立访问口令**和精确域名配置；该脚本不重置已有口令。模型配置/秘密不得放入访问文件或前端。曾暴露的 PAT/API key、访问口令等应由持有人另行撤销/轮换，文档脱敏或排除文件不等于凭证已失效。
4. 现有数据库先备份并确认可恢复，再按安装步骤执行 `alembic upgrade head` 或受控迁移；`0002` 仅增加审计表，不删除或重建原有表。保留原资讯/Event 及已有审计数据，不能删除数据库卷、清空审计或新建空库来重置额度。Compose 停止使用 `docker compose down`，不要用 `down -v` 代替迁移。迁移后核查版本、原数据与审计表；此处是操作要求，不是迁移已通过的声明。

## API 合约

所有时间为 ISO 8601；ID 为 UUID；错误为：

```json
{"error":{"code":"LLM_NOT_CONFIGURED","message":"未配置已授权的模型 API。","request_id":"服务器生成的请求编号"}}
```

| 方法与路径 | 输入 | 输出 |
|---|---|---|
| GET /health | 无 | status、database；数据库失联为 503 |
| GET /api/v1/status | 无 | phase、domains、llm、demo_enabled、引擎禁用标志 |
| GET /api/v1/sources | 无 | SourceOut 数组，含最近抓取状态 |
| POST /api/v1/ingestions | `{}` 或 `{"source_ids":["UUID"]}` | 各源 status/inserted/skipped/error 和总 inserted |
| GET /api/v1/news | limit(1–100)、offset、source_id、data_mode(all/live/demo) | items、total、limit、offset |
| GET /api/v1/news/{id} | 路径 UUID | NewsOut，含 event_id 或 null |
| POST /api/v1/news/{id}/analyze | 手动单条，路径 UUID，无需 body | EventOut；已有成功结果即使 cap=0 仍复用；新调用本地累计上限 429 LLM_CALL_LIMIT_REACHED、模型未配置 503、无效输出 502、进行中/遗留 running 409 |
| GET /api/v1/events/{id} | 路径 UUID | EventOut、原始资讯 |
| GET /api/v1/events/{id}/impacts | 路径 UUID | 变化、实体、原始证据与影响路径的稳定 ID 和关系 |
| POST /api/v1/events/{id}/impacts | 路径 UUID，无需正文 | 从保存分析离线整理关系，重复整理回读已有结果 |
| GET /api/v1/events/{id}/scenarios | 路径 UUID | 事件的有效假设分支列表 |
| POST /api/v1/events/{id}/scenarios | `name`、`change_id`、`condition` | 201，保存冻结基线和规则差异 |
| GET /api/v1/events/{id}/scenarios/{branch} | 两个路径 UUID | 冻结基线、原条件、假设条件和差异 |
| PATCH /api/v1/events/{id}/scenarios/{branch} | `name`、`condition`、`revision` | 用原冻结基线重新计算 |
| DELETE /api/v1/events/{id}/scenarios/{branch} | 查询参数 `revision` | 归档分支 |
| GET /api/v1/events/{id}/forecasts | 事件 UUID | 事件下的预测列表 |
| POST /api/v1/events/{id}/forecasts | 影响 UUID、来源 UUID、指标规则，可选数据集和分支 UUID | 二元问题及首版快照 |
| GET /api/v1/events/{id}/forecasts/{forecast} | 事件及预测 UUID | 预测版本、来源、结果及审核历史 |
| POST /api/v1/events/{id}/forecasts/{forecast}/versions | 预期版本、可选数据集、更新说明 | 追加预测快照 |
| POST /api/v1/events/{id}/forecasts/{forecast}/reviews | 预期审核序号、证据及人工说明 | 按完整窗口规则核验，保留审核记录 |
| GET / POST /api/v1/forecast-datasets | 查询演示类型或提交历史资料 | 数据集列表或新增不可变数据集 |
| GET /api/v1/forecast-datasets/{dataset} | 数据集 UUID | 参考及留出案例清单 |
| GET / POST /api/v1/forecast-datasets/{dataset}/backtests | 数据集 UUID、运行时提交公开资料截止时间 | 已保存回测或执行新回测 |
| GET /api/v1/events/{id}/analysis | 路径 UUID | analysis、带核实状态的 evidence、模型信息、limitations |
| POST /api/v1/demo | 无需 body | news_id、event_id、明确演示说明 |

抓取批次 HTTP 200 只表示批次已执行，**必须读取每个 `results[].status`**；失败不代表数据更新成功。不存在的来源 404、无启用来源 409。分析采用已保存单资讯结果复用，当前没有重新分析/多版本 API。

`analysis` 字段：summary、summary_kind、entities、changes、evidence、impacts、uncertainties。changes/impacts 包含 description、kind、evidence_indices，impacts 另含 target/direction。Schema 完整约束见 `/docs`。

单一 RSS 摘要不能独立核实事实，所以本阶段拒绝 fact 输出；official_statement 只在官方来源允许，核实状态依然 unverified。引用必须匹配标题或摘要，潜在影响只能为 inference 或 assumption。来源匹配不是事实查证，更不是预测概率。

可验证预测的使用流程、案例与数据导入格式见 [M4 预测生命周期](docs/forecast-workflow.md)。

## 测试与验收

无数据库可运行纯单测，但不能据此声称数据库功能通过：

```powershell
Set-Location backend
uv run --extra qoder pytest -q tests/test_sources.py tests/test_analysis.py tests/test_qoder.py
uv run --extra qoder ruff check app tests migrations
```

完整集成测试：先创建专用 `futurelens_test` 库，设置变量后从根目录运行：

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg://futurelens:<密码>@127.0.0.1:5432/futurelens_test"
uv run --project backend --extra qoder python scripts/test_backend.py
```

脚本拒绝主库和非 `_test` 库，先迁移测试库，再运行 pytest；常规集成用例用外层事务回滚，并发/持久审计测试在专用测试库内提交自己生成的 UUID 测试记录，结束后只清理这些记录。测试中所有模型响应为明确的 mock，不证明真实供应商可用。未配置 TEST_DATABASE_URL 时直接 pytest 会明确跳过依赖数据库的用例。

只验收模型改动时，在已迁移的专用测试库上运行定向命令，不必运行上述全量脚本：

```powershell
Set-Location backend
uv run --extra qoder pytest -q tests/test_qoder.py tests/test_analysis.py tests/test_model_calls.py tests/test_api.py -k "analysis or analyze or model or qoder or llm or status"
```

```powershell
Set-Location frontend
npm test
npm run typecheck
npm run build
```

启动受保护 API 后，在根目录执行 `uv run --project backend --extra qoder python scripts/smoke.py --report .artifacts/hardening-smoke.json`。脚本从后端配置加载 Basic 凭证而不打印口令，真实请求两个 RSS 两次、检查三条真实资讯的缺模型错误、幂等加载演示并读取详情/分析。它会写入开发库，且拒绝在模型已配置时运行；不是成功模型验收脚本。省略 `--report` 时写入历史默认 `.artifacts/smoke.json`，建议指定新路径保留旧证据。

2026-11-20 历史增量验收：后端 265 passed（0 skipped，覆盖率 97%），前端 189 passed；类型检查、生产构建、Ruff 和 Alembic check 通过。详细历史 HTTP 结果、数据校验和修改清单见 [验收记录](docs/verification.md#增量加固验收2026-11-20)。2026-11-21 的 1 次真实分析失败及流清理修复阶段 41 项定向测试见“模型接入”；真实成功仍为 0。

2026-11-21 本轮离线验收：**298 passed、23 deselected、0 skipped**，仅运行模型适配器、分析、调用审计/限额及相关 API 测试；Ruff、测试库与应用库的 Alembic check 通过。覆盖失败也计数、成功缓存、进程中断、跨 Session 累计、真实 PostgreSQL 并发限额、同资讯防重、完整业务图回滚、提交后读取失败不误改成功状态、提交失败不提前记录成功、用量脱敏与异常分类。仍有原有 Starlette/httpx 弃用警告，本轮未更换依赖。

本轮新增真实模型请求 **0 次**，没有模型端重试、切换模型或购买额度；没有改页面、运行无关全量测试或启动公网隧道。定向测试及迁移证据保存在本机 `.artifacts/model-protection-tests.log`、`.artifacts/model-protection-migration.json`，属于本机验收产物，不应随源码交接。

## 故障排查

- **ACCESS_UNAUTHORIZED（401）**：使用本机 `.env.access` 中的正确共享口令；不会因登录 Qoder 自动获得访问权。
- **ACCESS_NOT_CONFIGURED（503）**：运行初始化脚本并确认后端及 Next 服务端能加载配置；不要通过取消门禁解决。
- **HOST_FORBIDDEN（400）**：登记精确域名，忽略伪造的 X-Forwarded-Host，不使用通配允许列表。
- **LLM_AUTH_FAILED（502）**：SDK 提供了明确认证失败信号；由用户确认自己的独立 PAT 是否有效，不读取编辑器凭证。HTTP 服务商的 401/403 归为 `LLM_HTTP_ERROR`，不得把它与本地调用上限混淆。
- **LLM_CALL_LIMIT_REACHED（429）**：本地数据库累计已审计尝试达到 `LLM_MAX_CALLS`，不是供应商真实配额错误；先只读检查审计，只有用户新批准后才调整累计总上限，不自动提高或重试。
- **分析进行中（409）**：同条资讯被锁定或存在 `running` 审计行；进程中断遗留的行需操作人员手工复核，无自动重跑/超时租约，不能删除审计来释放名额。
- **DATABASE_ERROR / 连接被拒绝**：确认端口、库名、密码、数据库进程及 `alembic upgrade head`；本机辅助数据库是 55432，不是 5432。配置变更后重启 API。
- **FEED_HTTP_ERROR / FEED_TIMEOUT**：界面展示来源的真实失败，超时消息区分连接/TLS、读取、发送和连接池阶段；每次请求不自动重试。2026-11-20 Hugging Face 预检曾 HTTP 200、无重定向；随后 DNS 从 `198.18.0.10` 变为 `199.59.149.136`，独立 HTTP、RSS 适配器和运行中后端均 ConnectTimeout，没有取得上游 HTTP 响应。确定存在解析/网络状态变化，尚不能区分具体 TCP/TLS 或外部设施原因；未改系统 DNS/代理、未增加重试、未用演示替代。OpenAI 源正常，不受该源失败阻塞。后续只在用户确认的合规网络或显式 OUTBOUND_PROXY 下复核。
- **LLM_NOT_CONFIGURED**：配置授权渠道、模型名与专用密钥，确认比赛允许；Qoder 登录本身不代表本应用已获 API 授权。
- **LLM_HTTP_ERROR / LLM_SDK_ERROR**：按脱敏诊断核对独立权限、模型标识、SDK 及接口兼容性；供应商实际配额/限流错误与本地 `LLM_CALL_LIMIT_REACHED` 分开判断，未知错误不猜成欠费。2026-11-21 的 502 原始异常丢失，流清理修复不证明其根因；不公开凭证，不自动重试或切换模型。
- **LLM_INVALID_OUTPUT / ANALYSIS_* **：模型 JSON、证据或信任分类不合格，结果未存储；不要绕过校验。保留请求编号与失败审计；再次尝试须用户新批准并符合累计上限，失败也计数。
- **前端请求失败 / 代理 502**：先访问 API `/health`；核对 BACKEND_URL，改动后重启开发服务器或重建生产前端。
- **ORIGIN_FORBIDDEN**：浏览器实际 origin 必须在 ALLOWED_ORIGINS 中；不要将其改成任意来源以掩盖部署问题。
- **Windows 数据库编码错误**：把项目放在英文路径，辅助脚本会使用项目内 `.local/postgres-runtime`；或使用 Docker/已安装 PostgreSQL，不修改系统区域设置。
- **端口占用**：不要结束未知进程；先确认使用者，再选新端口并同步代理、Origin 与启动参数。

## 使用权、比赛记录与部署边界

默认源提供公开 RSS，但可访问不等于已获全文转载/商业分发许可。本项目只保存标题、最多 600 字符的纯文本摘要和元数据，带来源和原文链接，不抓取全文。发布前应审查每个来源条款；不满足授权要求就禁用/替换。演示资料为项目自编，不来自第三方文章。

本次工作发生在 Qoder Desktop，会话中有真实编码、命令执行和测试记录。比赛名称、届次、模型白名单、IDE/录屏/提交要求尚未提供，因此不能宣称参赛合规已确认。请保留当前 Qoder 会话和本地验收产物，并按比赛正式要求导出或录屏；过程文档不是平台认证证据，也未伪造 Git 提交。

这是单用户研发/受保护演示版本，已有双层共享口令验证，本轮加入并验证本地累计尝试次数上限，但仍没有多用户账户/配额、模型账单保证、后台任务队列和生产限流。不得裸露后端/数据库端口；只通过 HTTPS 向已获口令的可信演示者分享。Origin 校验和 Basic 登录都不授予模型或资讯使用权。下一步已具备单条真实推理的本地验证条件，但必须先取得用户新批准、重新核验独立授权与当前额度，并按实际已审计次数显式提高总上限；仅调用获准的单条资讯，失败不自动重试，再讨论预测与假设引擎。
