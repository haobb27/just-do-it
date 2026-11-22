# FutureLens V1 第一阶段验收

执行日期：2026-11-20；执行环境：本次 Qoder Desktop 会话、Windows 本机。这里只记录实际执行结果，不将 mock、演示、配置检查等同于外部模型或 Docker 验证。

下方初次交付及迁移章节保留历史结果（194/44 项测试、当时未加认证）；最新状态以文末“增量加固验收”章节为准，当前共享访问保护已启用。

## 已交付

- Next.js / TypeScript / Tailwind 前端，FastAPI / SQLAlchemy / Pydantic 后端，PostgreSQL / Alembic。
- 11 类领域对象与事件实体关联表；跨领域字段预留，API 当前仅支持 AI。
- 真实 RSS 接入、有限摘要、出处和时间、去重、逐源错误；不抓取第三方全文。
- Qoder 官方 SDK 与 OpenAI-compatible 模型适配层；严格 JSON、引用、类别校验与事务写入。
- 资讯列表、事件详情、结构分析三个页面，支持过滤、分页、证据定位和错误恢复。
- 演示为主动加载的人工虚构资料，明确标记非实时、非模型，不做自动替代。
- Docker Compose、迁移、锁文件、环境示例、OpenAPI、测试、启动脚本和开发过程文档。
- Forecast / Scenario / ScenarioVariable / ForecastOutcome 仅建模，未实现预测或推演引擎。

## 自动化与数据库

| 检查 | 实际结果 | 证据 |
|---|---|---|
| PostgreSQL | 18.7，真实本机数据库，非 SQLite | 数据库版本查询与本次会话 |
| Alembic | revision 0001；upgrade、幂等 seed、check 通过，无 schema 漂移 | 本次命令记录 |
| pytest | 194 passed，0 skipped，2 warnings | `.artifacts/backend-test-run.log`、`backend-tests.xml` |
| 后端覆盖率 | 96%（772 statements，31 missed） | 同上 |
| Vitest | 5 个文件、44 tests passed | `.artifacts/frontend-tests.xml` |
| TypeScript | `tsc --noEmit` 通过 | 本次命令记录 |
| Next.js 生产构建 | 最终 `npm run build` 成功，三条业务页面路由生成 | `.artifacts/frontend-build.log` |
| Ruff | app、tests、migrations、Python scripts 的 check 和 format --check 通过 | 本次命令记录 |

后端集成测试使用独立 `futurelens_test` 数据库，每例事务回滚。测试模型为明确 mock/stub，测试 HTTP 禁止意外联网；通过这些测试不代表真实模型服务已授权或可用。

保留的两项第三方弃用警告：Starlette TestClient 的 httpx 使用方式、feedparser 的 updated_parsed/published_parsed 兼容映射。它们未导致失败，也未被静默屏蔽。

## 真实外部链路

证据：`.artifacts/smoke.json`。

| 动作 | 结果 |
|---|---|
| `/health` | 200，数据库 SELECT 成功 |
| status、sources、OpenAPI | 200 |
| OpenAI RSS 首次抓取 | 新增 30 条真实资讯 |
| OpenAI RSS 重复抓取 | 新增 0，跳过 30，去重生效 |
| Hugging Face RSS | 两次 FEED_TIMEOUT，保存并展示失败，不伪装成功 |
| 真实资讯请求分析（无模型配置） | 503 LLM_NOT_CONFIGURED，没有创建虚假分析 |
| 主动创建演示 | 创建 1 条明确自编资讯与事件；详情、分析读取成功 |
| 不存在的事件 | 404 EVENT_NOT_FOUND |

历史 smoke 中的资讯样本反映当时列表排序。后续修正为优先按发布时间倒序、缺失时用抓取时间，增加排序回归用例；没有改写历史抓取记录。

## 真实浏览器验收

使用 ego-browser 接管本次任务专属空间操作本机 Next.js 页面，没有替换为静态 HTML 或假 API。

布局证据：`.artifacts/browser-acceptance.json`。三页各检查 375px 与 1280px，共 6 组：

- 页面无横向溢出、无可见文字被裁切；最小可见字体 12px。
- 手机宽度 375，scrollWidth=375；桌面宽度 1280，scrollWidth=1265（滚动条占位）。
- 已回读查看 `news-desktop.png`、`news-mobile.png`、`analysis-desktop.png`，检查实际版式、来源错误与演示警示。

实际交互包括：主动加载演示 → 事件详情 → 结构分析；引用跳转；真实资讯下一页/上一页；无模型错误；Hugging Face 过滤空态；演示过滤；不存在事件错误。

审计期间 JavaScript exceptions=0、console errors=0。HTTP 503 与 404 分别来自主动验证的缺模型和缺事件路径，不是未解释的失败。7 个 Fetch `ERR_ABORTED` 均标记 canceled=true，发生于页面/过滤切换；没有记录未取消的网络失败。

首轮布局审计失败是测试脚本误将 `.sr-only` 的无障碍文本当作被裁切文字；实测页面宽度正常。修正审计排除 `.sr-only` / `.skip-link` 后重新完成全部 6 组检查，没有删除无障碍文本或用隐藏溢出来掩盖布局问题。保留首轮 `browser-run.log` 与后续 `browser-round2.log`。

最终生产构建后再次访问开发预览，标题为 FutureLens · 资讯分析工作台，真实资讯当前页 20 条、无横向溢出、JavaScript exceptions=0，证据为 `.artifacts/final-preview.json`；API 健康检查也返回 200。这里确认的是开发预览可用，不是生产服务器或容器端到端验收。

## 未验证与明确限制

1. **真实模型端到端未执行**：无用户提供的独立 PAT/API key；已检查安装的 Qoder SDK 1.0.17 公共接口并完成 stub 测试，但没有借用编辑器凭证，也没有真实模型输出。下一步需在规则允许的账号上验收成功、超时、无效引用与费用记录。
2. **Docker/Compose 未运行**：本机没有 Docker。配置、Dockerfile 与 Next 构建期代理已检查，本机 PostgreSQL 启动不能替代容器验收。
3. **来源许可待正式审查**：公开 RSS 可读取不等于拥有商业分发授权。当前仅保存标题、至多 600 字符摘要、出处元数据，不下载全文；上线前必须逐源确认使用条款。
4. **Hugging Face 当前网络不可达**：保留 FEED_TIMEOUT。后续在合规网络/显式代理下验证，不用演示数据填充成功状态。
5. **比赛合规未确认**：未提供比赛名称、届次、模型白名单或 IDE/录屏/提交要求；当前是 Qoder Desktop，不能自行证明符合 IDE 专属规定。请保留会话，按正式要求导出并录屏；本文件不是认证证明。
6. **初次验收时的部署限制**：当时无身份认证；后续已增加双层共享 Basic 保护，详见文末。仍无费用上限、生产限流或后台任务队列。PostgreSQL 已迁入本项目 `.local/postgres-runtime`，应定期备份，不将辅助数据库当作生产部署。

## 迁移复验（2026-11-20）

项目根目录已统一为 `F:/work/qoder-fight/future`，包含源代码、隐藏配置、依赖、验收资料与 PostgreSQL 数据；原位置保留停用备份。

- `.artifacts/migration-copy-verification.json`：23,386 个项目文件与 3,218 个数据库运行文件逐文件 SHA-256 完全一致，随后仅做新路径适配及依赖入口重建。
- `.artifacts/migration-database.json`：实际 SQL 数据目录为本项目 `.local/postgres-runtime/data`，30 条真实资讯、1 条演示资讯、1 个事件均保留。
- `.artifacts/migration-backend-tests.log` / `migration-backend-tests.xml`：新位置 194 tests passed，覆盖率 96%。
- `.artifacts/migration-frontend-tests.xml` / `migration-frontend-build.log`：44 tests passed，TypeScript 与生产构建通过。
- 本次进程核验：3000、8000、55432 的服务均使用新项目路径；后端健康及前端同源 API 返回 200。
- `.artifacts/migration-browser.json` / `migration-analysis.png`：真实浏览器重新访问资讯、事件详情与结构分析；资讯数量正确、引用存在、无横向溢出、无 JavaScript 异常，截图已回读检查。

## 本机访问与复现

- 前端：<http://127.0.0.1:3000>
- API 文档：<http://127.0.0.1:8000/docs>
- 完整安装、环境变量、测试命令与故障排查：[README](../README.md)。

后续重新启动，在 FutureLens 根目录执行（保留已有 `.env`，不要覆盖）：

```powershell
uv run --project backend --extra qoder python scripts/local_db.py start
.\scripts\dev.ps1 backend
# 另开终端
.\scripts\dev.ps1 frontend
```

如果本轮服务仍在运行，不要重复启动。辅助数据库状态可用 local_db.py status 检查；它不创建系统服务，也不会重置已有数据库。

## 下一阶段

先补齐比赛规则、来源许可、真实模型和 Docker 验收，再讨论预测目标与可验证时间窗、概率校准、ForecastOutcome 回收及情景变量推演。本阶段不以占位预测展示为完成品。

提交前按比赛要求检查并打包源码、锁文件、迁移、测试、文档及脱敏验收产物；不要打包 `.env`、`.env.access`、`.local`、数据库目录或依赖目录。本次未进行 Git 提交或创建新的公网隧道。

## 增量加固验收（2026-11-20）

本轮目标仅为保留原工程的增量修复，不重建项目、不替换页面、不升级依赖、不实现预测或假设引擎。以下结论区分本地测试、真实 HTTP、真实模型及当前运行状态。

### 自动化与保留检查

| 检查 | 本轮真实结果 | 证据（项目根目录下） |
|---|---|---|
| 后端测试 | 格式整理后再次 265 passed，0 skipped，2 warnings；97% 覆盖率（840 statements，25 missed） | `.artifacts/hardening-backend-final.log`、`hardening-backend-final-tests.xml`；此前结果也保留 |
| 前端测试 | 189 passed、6 个文件，含 145 个门禁用例及原有 44 个用例 | `.artifacts/hardening-frontend-tests.log`、`hardening-frontend-tests.xml` |
| 类型与构建 | TypeScript、Next.js 生产构建通过，三页路由和 Proxy 已生成 | `.artifacts/hardening-frontend-build.log`、本次命令记录 |
| Ruff / Alembic | app、tests、migrations、init_access、smoke 的 check / format --check 均通过（27 文件已格式化）；Alembic check 无迁移漂移 | `.artifacts/hardening-backend-final.log` |
| 公网辅助脚本 | PowerShell 5.1 四文件解析通过；实际前后端归属/回环监听/401 通过；拒绝旧创建时间、外项目路径、纯 PID 和 dev 模式 | `.artifacts/hardening-script-check.json` |
| 数据保留 | 30 条真实资讯、1 条演示资讯、1 个事件完整保留；非 sources 表的全部历史行哈希不变 | `.artifacts/hardening-final.json` |
| 原始配置 | 原 `.env` SHA-256 不变；新增单独 `.env.access`，未输出口令 | `.artifacts/hardening-preflight.json`、`hardening-final.json` |
| 原有实现 | models、analysis service、三页及其业务组件、CSS、两个锁文件、全部迁移与修复前字节一致 | `.artifacts/hardening-final.json` |

数据库仍为 `F:/work/qoder-fight/future/.local/postgres-runtime/data`；3 个来源保留，只更新预期的抓取状态/时间/错误元数据。Forecast、Scenario、ScenarioVariable、ForecastOutcome 的表及模型全部保留，当前各 0 行，没有伪造预测结果。

SDK 的成功、超时、失效令牌、无效结构及错误脱敏属于 stub/mock 测试；另外用真实安装的 SDK 公共类型配合 stub query 检查接口兼容性。这些测试均不是外部模型成功证明。两项已有第三方弃用警告仍保留；本地 `next start` 实际运行成功，但仍提示 standalone 配置建议使用独立服务器，不能表述为无警告或容器验收通过。

### 真实资讯、网络和模型结果

- OpenAI RSS 本轮连续两次真实抓取均成功，每次新增 0、跳过 30；重复数据未入库，不把 0 新增解释为抓取失败。
- Hugging Face 预检在 14:46 UTC 取得 HTTP 200、无重定向、270424 字节 XML；当时 DNS 为 `198.18.0.10`。后续正常采集两次均 FEED_TIMEOUT。
- 14:57 UTC 有限交叉检查：DNS 为 `199.59.149.136`；独立 HTTP 约 8.3 秒、同一 RSS 适配器约 20.3 秒、运行中后端约 20.6 秒均连接超时，后端 request_id 为 `a38c7550-e2b2-4c56-bc6b-c52fb8b6afbf`。请求没有取得 HTTP 响应，不能伪报上游状态码。
- 现有 RSS 地址未变，前次成功时无重定向；没有显式代理，客户端 `trust_env=False`，未修改系统 DNS/代理。证据证明解析/网络状态变化，不能进一步断言 TCP 与 TLS 的具体责任方；环境可达性尚未恢复。
- 仅细化 FEED_TIMEOUT 的连接/TLS、读取、发送、连接池阶段描述，不增加自动重试，不延长超时，不用演示替代。OpenAI 的处理未被 HF 单源失败阻断。

证据：`.artifacts/hardening-preflight.json`、`hardening-smoke.json`、`hf-crosscheck.json`。

三条真实资讯执行了读资讯及分析 API 的**缺配置失败验收**，不是三条完整模型全链路：

| 真实资讯 ID | 分析 HTTP / 错误码 | request_id |
|---|---|---|
| 20305d3c-6c48-44e3-953e-e2ad33a644c4 | 503 / LLM_NOT_CONFIGURED | abceff37-264d-43b1-bd31-91c2f181f9c1 |
| e90a1fc3-e8d3-47d6-a972-b52060b2d108 | 503 / LLM_NOT_CONFIGURED | f0b76929-d334-456b-b73b-a863e36d2c95 |
| 392b269f-e74d-435b-93c7-59aaab32f354 | 503 / LLM_NOT_CONFIGURED | 384a5dd1-4fe0-436f-9000-4b38f9447c2b |

三条均 `model_called=false`、`end_to_end_success=false`，没有新增分析事件、真实 SDK 响应或费用记录。待用户提供独立 PAT、账户可用模型的 value 标识、允许使用的额度与比赛规则后，才能执行“读取 → 模型调用 → JSON → 引用 → 存储 → UI”的至少三条成功验收；当前完成数为 **0/3**。

官方授权核验见 README“模型接入”：PAT 支持独立集成，但编辑器登录不等于应用授权，模型示例不证明账户权益，max_turns 不是费用上限。没有读取编辑器内部凭证、调用私有账户查询、购买服务或切换供应商；OpenAI-compatible 仅保留为用户明确授权后的备选。

### 访问限制与运行状态

`.artifacts/hardening-access.json` 记录 52 项真实 HTTP 检查，全部与预期相符（2026-11-20 14:56 UTC）：

- 本机后端/前端匿名及错误口令为 401，正确 Basic 为 200，响应带 no-store/request_id。
- 资讯读取、状态以及采集、演示、分析写入接口均拒绝匿名；后端 docs/redoc/OpenAPI 也为 401，GET /health 为 200。
- 未知 Host 为 400，跨域写入为 403；伪造 X-Forwarded-Host 或 x-middleware-subrequest 不能绕过门禁。
- 前端首页及发现的静态 CSS/JS 资源匿名 401、认证后 200；检查的响应及客户端资源不包含实际口令，未将秘密配置注入前端 bundle。
- 当时已有公网地址的首页/news/status、三个关键写接口匿名均为 401；正确凭证读取 status 为 200，恶意 Origin 的认证写请求为 403。公网首页匿名 request_id：`f0f62ccf-a749-4000-b62f-ecab1f3bd1f5`。

**当前在线状态与历史测试分开**：15:04 UTC 只读核验时，本机前后端分别由已确认的本项目进程监听 127.0.0.1:8000 / 3000，匿名均 401；本项目 cloudflared 数量为 0。未重建或重启隧道，不能把旧 public_url.txt 当作可用地址。旧纯 PID 记录保留并由 status 脚本明确告警，没有根据旧记录终止进程。

新版 start/stop 没有进行有副作用的完整生命周期测试；只完成解析、辅助函数及 status 只读实测。启动会先验证本机门禁、生产构建和精确 Host，再创建隧道；状态脚本不发送公网凭证、不把匿名 401 当作业务或模型健康。共享 Basic 不提供多用户撤销、生产限流或模型费用上限。

### 受保护生产页面的浏览器验收

使用同一个 ego-browser 任务空间访问正在运行的本机生产前端，认证凭证仅通过本机请求头设置，没有放入 URL、浏览器截图或客户端代码。三页分别检查 1280px / 375px，共 6 组：scrollWidth 为 1265 / 360（15px 滚动条占位），均无横向溢出；六张视口截图已回读检查，原有布局及演示警示正常。

- 真实资讯首屏 20 条，下一页 10 条，再上一页恢复 20 条。
- HF 来源筛选为空态且保留 FEED_TIMEOUT；演示筛选只有 1 条明确自编内容。
- 事件详情进入结构分析成功，点击引用得到 `#evidence-1`，页面仍明确声明“非模型输出”。
- 真实资讯的缺模型错误在 UI 显示为 LLM_NOT_CONFIGURED，request_id 为 `969655b5-ea8e-4a05-93e1-ad0badb10e81`；没有显示伪分析。
- 不存在事件显示 EVENT_NOT_FOUND。最后一轮筛选/分页/错误页监测到 JavaScript exceptions=0、console errors=0，仅有预期 API 404 及 2 次 canceled=true 的 ERR_ABORTED；不将这轮监测范围扩称为整个会话无错误。

证据：`.artifacts/hardening-browser-layout.json`、`hardening-browser-interactions.json`，以及 `hardening-{news,event,analysis}-{1280,375}.png`。浏览器任务完成后已关闭专属空间，保留本机服务。

### 本轮修改清单

修改现有文件（18 个）：

- `.env.example`、`compose.yaml`：独立访问配置接线和示例，不改原 `.env`。
- `backend/app/config.py`、`backend/app/main.py`：读取单独访问文件、门禁和统一错误响应。
- `backend/app/adapters/qoder.py`、`backend/app/adapters/sources.py`：SDK 认证错误映射/子进程敏感变量隔离、RSS 超时阶段报告。
- `backend/tests/conftest.py`、`backend/tests/test_qoder.py`、`backend/tests/test_network_config.py`：认证测试夹具与诊断回归。
- `scripts/smoke.py`：受保护 API 请求、三条真实资讯缺配置报告、可指定证据文件。
- `scripts/start_public.ps1`、`scripts/status_public.ps1`、`scripts/stop_public.ps1`：安全进程归属、生产门禁及不冒报公网状态。
- `frontend/next-env.d.ts`：生产构建自动从 `.next/dev/types` 更新到 `.next/types`，未手动更改页面。
- `README.md`、`docs/architecture.md`、`docs/verification.md`、`docs/development-log.md`：配置、授权、验收和过程说明。

新增实现/测试（6 个）：`backend/app/access.py`、`backend/tests/test_access.py`、`frontend/proxy.ts`、`frontend/tests/proxy.test.ts`、`scripts/init_access.py`、`scripts/public_common.ps1`。

新增私有运行配置：`.env.access`（已忽略，不提交、不分享）；新增诊断脚本、测试日志、JSON 和截图均位于 `.artifacts/`，分享前需人工脱敏审查。原有页面、模型、数据库和历史验收产物没有被替换或删除。

### 尚未完成的验收

1. 独立模型授权、账户可用模型/额度及比赛规则未提供，真实模型成功全链路 0/3。
2. HF 网络状态变化导致连接超时，尚不能确认其当前稳定可达。
3. Docker/Compose 未实跑；新版公网启动/停止脚本未全生命周期执行，当前没有在线隧道。
4. 浏览器原生 Basic 登录框的人工输入流程未测试；浏览器验收通过本机凭证请求头执行，不将其表述为人工登录验收。
5. RSS 商业使用许可、比赛合规、生产多用户认证/限流/成本控制仍需另行确认，未通过本轮共享门禁自动获得。

