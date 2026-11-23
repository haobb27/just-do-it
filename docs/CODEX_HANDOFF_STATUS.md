# FutureLens Codex 接管状态

2026-11-22 · 第一轮 · M1 事件分析离线验收

## 接管基线

当前目录为 `F:/work/qoder-fight/future`。交接前的源码基线为 `bb97155`，只跟踪源码、锁文件、测试、文档和配置模板。两份交接文档实查位于 Windows 下载目录。

| 项目 | 实查结果 |
| --- | --- |
| 环境 | 项目 Python 3.12.11、Node.js 24.21.0、PostgreSQL 18.7。前后端依赖锁文件均存在。 |
| 主库 | `futurelens`，`127.0.0.1:55432`，Alembic `0002`。30 条抓取资讯、1 条自编资讯、1 个自编事件。 |
| 历史审计 | 2 条，1 条成功、1 条失败。进程配置按项目环境解析时，本地调用上限为 0，保留 Qoder SDK 和 OpenAI-compatible 适配器。 |
| 现有服务 | `/health`、资讯列表、演示事件及分析 API、前端首页与分析 HTML 均实测 HTTP 200。现有 8000 服务仍返回旧版状态字段。 |
| 来源 | 主库最后状态为 OpenAI News 成功、Hugging Face Blog 失败，本轮只读。 |
| 后续引擎 | 已有影响关系表和分析页条目，尚无专门的关系查询与推演业务。假设和预测表存在，记录数均为 0。 |

## 本轮修改

- `backend/app/evidence.py`、`services/analysis.py` 共用官方声明的引文校验。声明必须与完整、可定位的已选引文逐字对应，事件变化的引文还须来自其引用索引。无支持则返回 `ANALYSIS_UNGROUNDED_EVIDENCE`，保留脱敏审计并取消业务入库。
- `backend/app/adapters/llm.py` 更新提示词约束与版本。`api.py`、`schemas.py` 向状态响应添加 `llm.zero_call_limit`，便于区分凭据齐备和本地禁止发起新调用。
- `frontend/components/news-dashboard.tsx`、`frontend/lib/types.ts` 根据零限额关闭新分析按钮，既有事件和演示入口仍可用。
- 后端回归文件为 `backend/tests/conftest.py`、`test_analysis.py`、`test_api.py`、`test_evidence.py`、`test_model_calls.py`，覆盖证据误用、失败审计和零限额。分析替身使用 `.invalid` 保留域名。
- `frontend/tests/dashboard.test.tsx` 覆盖按钮禁用与已保存事件入口。`README.md` 登记本轮交接记录。

## 验收及边界

- 指定 `futurelens_test`，将真实模型环境覆盖为 disabled 并清空测试进程的模型凭据，运行 `python -m pytest -q` 等效全量命令，**490 通过、0 跳过**。需要覆盖正式模型适配路径的测试以固定输出和 MockTransport 运行。Ruff 检查通过。
- Vitest **190 通过**，`tsc --noEmit --incremental false` 通过。
- FastAPI 测试从分析 POST 写入 PostgreSQL 测试库，经事件与分析 GET 回读。Chrome 加载现有 Next.js 页面，用浏览器拦截返回这批 API 响应，验证事件跳转、证据原句/原链接/锚点、未核验标识及零限额。375 和 1280 像素宽度无横向溢出，页面外部请求与 JavaScript 错误为 0。
- 对比验收前后主库和测试库各表行数据的 SHA-256 及配置文件摘要，结果相同。未运行迁移、真实 RSS 刷新及真实模型，模型费用为 0。现有后端进程需在获准重启后复验新增字段。
- 脱敏记录路径为 `.artifacts/codex-m1-20261122-verified/`，包含 `backend-tests.xml`、`data-preservation.json`、`analysis-test-fixture.json` 和 `browser-acceptance.json`。

## 后续任务

1. M2：从现有已保存事件读取影响关系，补齐变化起点、证据和不确定性，用简单列表呈现。
2. M3：允许选择事件变化创建持久化假设分支，比较基线与覆写值，明确规则可推导的范围。
3. M4：记录可判定命题、观察期限和判定依据，接入结果回收。证据不足时保留空概率，已有概率才计 Brier 分数。
4. M5：整体验收本地启动与迁移，整理数据源授权及交付边界。真实模型仍需独立配置和授权。

## 2026-11-22 · M2 事件影响关系

### 服务和数据

- 经监听端口、可执行文件及父进程核验后，重启 8000 服务。原 Qoder 共用会话随后退出，并带停前端和数据库。复用已正常关闭的原数据库目录及现有启动方式恢复三项本机服务。当前均监听 `127.0.0.1`，端口为 PostgreSQL 55432、FastAPI 8000、Next.js 3000。
- 主库已升级至 `0003`，仅新增 `impact_details`、`impact_change_links`、`impact_parent_links`。先在测试库独立事务中按旧迁移恢复逻辑备份，再验证 `0003` 升级和降级。历史业务表逐行核对一致，仍有 31 条资讯、1 个自编事件和 2 条模型审计。
- 模型上限为 0。实际浏览器首页已确认零限额提示和分析按钮禁用。只对历史自编事件新增整理好的关系记录，来源、事件、证据及模型审计的原始数据一致。

### 关系数据与 API

- 模型解析可在既有审计服务中接收 `impact_paths`。每条路径支持多个变化和多个上游影响。结构化影响对象必须对应事件中唯一的实体，路径统一检查引用范围、重复、缺失主体及循环。先完成校验，再与事件及审计状态一并提交。直接影响、间接影响都保留推断或假设类别。
- `GET /api/v1/events/{id}/impacts` 返回变化和实体 ID、影响 ID、上游 ID、证据 UUID、方向、说明、推理、不确定性、生成时间和引擎版本。证据 UUID 由本事件中经过验证的原始引用索引映射，刷新后保持稳定。
- `POST /api/v1/events/{id}/impacts` 使用已有分析整理旧事件。可通过共同引文定位候选起点，缺失主体或证据时标注限制。已有结果重复请求直接回读。历史分析缺少可核实的上游信息时保留现状，关系引擎不会从短文描述补出上游事件。
- 事件详情使用列表展示起点、影响、后果和证据。每个变化具有可引用的 UUID 和页面锚点，后续 M3 可以从同一变化建立独立分支，M4 可以引用保存的影响和证据。

### 文件清单

- 后端业务与契约为 `backend/app/models.py`、`schemas.py`、`evidence.py`、`adapters/llm.py`、`services/analysis.py`、`services/impacts.py`、`api.py`。
- 迁移和后端测试为 `backend/migrations/versions/0003_impact_graph.py` 与 `backend/tests/test_api.py`。
- 前端和测试为 `frontend/components/event-view.tsx`、`impact-graph.tsx`、`frontend/lib/api.ts`、`types.ts`、`frontend/tests/impact-graph.test.tsx`。
- 文档为 `README.md`、`docs/architecture.md`、`docs/development-log.md`、`docs/CODEX_HANDOFF_STATUS.md`。

### 验收与下一步

- 后端 500 项和前端 192 项均通过，Ruff、TypeScript 和两库的 Alembic check 通过。后端仍有 Starlette 和 feedparser 的原有弃用警告。
- Chrome 验证本机首页、历史演示的一次整理与刷新，以及由独立测试库回读的四条影响、三层路径、两个起点、证据链接和刷新稳定性。三层路径使用明确标注的 Mock；本轮真实模型请求和外部浏览器请求均为 0。
- 脱敏验收在 `.artifacts/codex-m2-20261122/`，同目录的 `private-pre-0003-logical-backup.json` 是仅供本机恢复的逻辑备份。
- M3 接下来读取变化 UUID 和现有影响网络，建立不覆盖现实基线的假设分支。M4 的预测与结果收集仍排在 M3 之后。

## 2026-11-22 · M3 假设推演

- 基线为 `636596c`，包含 M2 和本机免登录。事件详情每项关键变化可启动分支，工作台支持创建、读取、编辑、比较和归档。两个模型适配器和零调用限额继续沿用，实际模型请求为 0。
- 主库 `0004` 给 `scenarios` 增加基线快照、基线哈希、差异、修订号与更新时间，给 `scenario_variables` 增加变化外键。在专用测试库恢复主库逻辑备份并验证 `0004` 升降级。主库原有业务表指纹一致，共 31 条资讯、1 个自编事件、2 条历史模型审计。本轮仅重启既有 8000 后端，数据库与前端进程继续运行。
- 后端全量 510 项、前端 201 项、Ruff、TypeScript、主库和测试库 Alembic check 通过。既有 Starlette 与 feedparser 弃用提示继续存在。Chrome 实际保存自编事件的独立分支并验证刷新，地址为 [7c5725d4-0119-4485-a501-2aa3091fcb5d](http://127.0.0.1:3000/events/0d596701-5a84-4c6d-ad5c-83f0e66d9361/scenarios?branch=7c5725d4-0119-4485-a501-2aa3091fcb5d)。该原事件只有共同引用关系，关闭变化后剩余起点从 1 变为 0，因果依赖仍标为依据不足。
- 三项变化的离线示例使用工具开放、社区文档开放和扩大反馈三个起点。关闭工具开放后，六条关系中两条失效、两条重算、两条保持。改为 2027-02-01 的独立分支由于缺少时延，四条关联路径依据不足，两条独立路径保持。示例数据有测试标记，由专用测试库保存回读后导出，浏览器使用拦截的实际测试 API 响应复核。
- 对比结构化 JSON 位于 `.artifacts/codex-m3-20261122/m3-scenario-comparison.json`，同目录保留迁移、运行和浏览器核验报告。`private-pre-0004-logical-backup.json` 仅供本机恢复。
- 变更文件包括 `backend/app/api.py`、`main.py`、`models.py`、`scenario_schemas.py`、`services/scenario_rules.py`、`services/scenarios.py`、`backend/migrations/versions/0004_scenario_baseline.py`、`backend/tests/test_api.py`、`test_scenarios.py`。前端包括 `frontend/app/events/[id]/scenarios/page.tsx`、`frontend/components/impact-graph.tsx`、`scenario-workspace.tsx`、`frontend/lib/api.ts`、`scenario-types.ts`、`frontend/tests/scenario-workspace.test.tsx`。同步更新 README、架构、开发日志和本交接文档。
- Hugging Face 最后状态仍为 `FEED_TIMEOUT`。M4 可直接引用稳定分支 ID、修订号、基线哈希、变化 ID、影响 ID 和证据 ID。本轮交付停在 M3。

## 2026-11-22 · M4 可验证预测

- 基线为 `97002b8`。本机前端 3000、后端 8000、既有 PostgreSQL 55432 实测可用。仅重启既有 8000 后端。当前模型调用上限 0，真实模型请求 0，公网隧道数为 0。
- 主库已迁移 `0005`。给原 `forecasts` 增加命题定义、影响和分支引用，新增 `forecast_datasets`、`forecast_versions`、`forecast_reviews`、`forecast_backtests`，沿用原 `forecast_outcomes` 投影当前判定。先恢复历史数据到专用测试库的临时事务并验 `0005` 升降级。原有 31 条资讯、1 个事件、M2 关系、M3 分支和 2 条历史审计逐表数据一致。
- 后端 513 项、前端 203 项测试通过，Ruff、TypeScript 和两库 Alembic check 通过。Chrome 实测创建并刷新回读 [本机基线演示预测](http://127.0.0.1:3000/events/0d596701-5a84-4c6d-ad5c-83f0e66d9361/forecasts?forecast=1ec7dc14-5943-431f-b0eb-4bda09d6618b) 和 [本机条件性演示预测](http://127.0.0.1:3000/events/0d596701-5a84-4c6d-ad5c-83f0e66d9361/forecasts?forecast=1dc9d561-e33b-4a10-88d6-cc5a3dd70e0a)。完整生命周期与回测界面用测试库回读数据验收，外部浏览器请求与页面脚本异常均为 0。
- 固定样本初版 3/5，概率 60%，新增已公开案例后第二版 4/6，概率 66.667%。人工审核从待验证到达标、有冲突、再更正为未达标。回测两条已评分留出案例，平均 Brier Score 0.302224。案例和资料均标明演示。结构化数据保存在 `.artifacts/codex-m4-20261122/m4-forecast-lifecycle.json`，同目录含本机核验及私有备份。
- M4 核心文件为 `backend/app/forecast_api.py`、`forecast_schemas.py`、`services/forecast_rules.py`、`services/forecast_datasets.py`、`services/forecasts.py` 和 `backend/migrations/versions/0005_forecast_lifecycle.py`；前端预测入口为 `frontend/app/events/[id]/forecasts/page.tsx`，组件为 `forecast-workspace.tsx` 和 `forecast-detail.tsx`。完整清单可通过 `git show --stat` 查看。
- V1 整体验收仍需同口径官方历史数据、资料出处与发布时间的人工核对、到期后的真实预测审核、充分留出样本验证和真实模型授权后的事件分析复验。Hugging Face 仍为 `FEED_TIMEOUT`；公网、自动资料采集和生产监控保持待验收。完整例见 [预测生命周期](forecast-workflow.md)。本轮交付停在 M4。

## 2026-11-22 · V1 全链路集成验收第一轮

- M1–M4 使用同一个演示事件，在真实 FastAPI 路由和独立 PostgreSQL 测试 schema `v1_accept_ac14dd2bb0d0` 中完成浏览器端到端验收。原服务进程持续运行，主库 `0005` 及原表指纹保持一致，31 条资讯和 2 条模型审计仍在。测试模型调用及外部浏览器请求均为 0。
- 验证了三个变化、五条影响、多上游关系、分支创建和编辑、条件性预测空概率、基线预测追加两个快照、到期人工阈值判定、Brier Score 和历史回测。完整对象和 ID 见 [V1 验收报告](V1_INTEGRATION_ACCEPTANCE.md)，API 与持久化原始记录位于 `.artifacts/v1-integration-20261122/final/integration-evidence.json`。
- 修复预测返回时影响锚点未滚入视口，更新首页和 OpenAPI 过时范围文案。隔离应用已验证新 OpenAPI；主库后端无重启，简介待下次启动更新。后端 513 项、前端 203 项、Ruff、TypeScript 及 Alembic 检查均通过。
- Hugging Face 超时隔离验证通过。真实世界数据与模型需另行完成外部验收，本轮停在 V1。

## 2026-11-22 · V1.2 真实 AI 数据接入与历史预测验证

- 基线为 `a143b34`。主库 `0005 → 0006`，仅增加 4 个可空字段。按历史字段投影逐表比对 SHA-256，31 条原资讯、1 个自编事件、1 个假设、2 条预测及其版本、2 条模型审计均一致。主库新增 5 条 GOV.UK 资讯、2 个来源登记、1 个真实历史数据集、1 次历史回测。
- 真实 GOV.UK Search 接入，限 DSIT 的 AI 新闻稿和部门动态。原始链接 5/5 返回 200，重复抓取跳过 5 条。5 条首发时间均未由索引提供，来源更新时间和抓取时间单独保存。许可链接在资讯源列表展示，官方公告仍显示内容待独立核验。GDELT DOC 返回 HTTP 429，Hugging Face 保留独立连接超时诊断。
- vLLM 官方档案的 21 条发布记录纳入 12 个观测案例，按固定参考/留出分段运行 M4。数据集 `342dc655-5fd7-426a-8b49-41fefe2829ba`，回测 `266598aa-9c62-4cfa-9d24-098602864c6d`，6 个留出样本平均 Brier Score 0.235000。复现方式、资料边界和链接见 [V1.2 数据验收](V12_DATA_VALIDATION.md)。
- 后端 520、前端 203 项通过，Ruff、TypeScript 和两库 Alembic check 通过。Chrome 原 V1 的 12 个检查点通过；另通过运行中的 Next.js、FastAPI 和 PostgreSQL 验收真实资讯、许可、回测及刷新。业务库模型上限为 0，真实模型请求 0 次。确认后重启原 FastAPI，三项本地服务都继续使用 127.0.0.1。
- V1.3 Demo 定版待补：恢复或替换 Hugging Face 源、审核更广的授权聚合来源，补足频道首发时间、增加独立历史系列和预留验证集。真实资讯的自动事件分析仍取决于单独授权的运行时模型。原始采集及验收证据位于 `.artifacts/v12-20261122/`。

## 2026-11-22 · V1.3 本机比赛 Demo 定版

- V1.2 基线 `c96e43c`，业务库 `0006 → 0007`。新增 19 条真实资讯，总计 54 条真实资讯和 1 条自编演示。原有 36 条资讯（含最初 31 条和 GOV.UK 5 条）、事件、关系、场景、预测版本、vLLM 数据及 2 条模型审计按历史字段逐表指纹一致。
- 接入 Google Gen AI Python SDK 和 Hugging Face Transformers 的官方 GitHub Releases API，分别入库 10、9 条。重复复查新增 0 条，真实来源条目未关联虚构事件。Hugging Face 博客仍连接超时；GDELT 本机结果为 `FEED_RATE_LIMITED`，常规抓取跳过，单独抓取受 PostgreSQL 冷却保护。
- Transformers 2025 历史档案有 34 条官方发布、6 个参考与 6 个留出窗口。数据集 `4ef2772e-8e96-477b-bb6c-98be7a0e46d9`、结果 `4bd685f3-1835-455f-af67-854a3bc5c0fa`，平均 Brier Score 0.134259。历史回放使用固定时间切分，vLLM 原回测 0.235000 可继续查看。
- 实测通过后端 525 项、前端 203 项、Ruff、TypeScript、两库 Alembic check、实际采集 API、原链路 12 个 Chrome 检查点。另验收当前运行中的应用、375/1280 CSS 像素及刷新回读。在确认后只重启回环 FastAPI，模型上限和真实请求均为 0。
- 达到本机比赛 Demo 标准。真实付费模型的端到端、生产频率校准及公网部署仍待单独验收。启动、模块边界、数据许可证、Demo 路线和 V2 接口预留见 [交付指南](V1_DEMO_DELIVERY.md)。原始采集和验收证据位于 `.artifacts/v13-20261122/`。

## 2026-11-23 · 本机访问默认免登录

- 修正常规 Next.js / Uvicorn 启动未带开发开关时再次要求用户名密码的问题。回环访问现在默认免登录，并校验转发头和写入 Origin。显式 FUTURELENS_LOCAL_DEV=0 可以要求认证。
- 本轮只调整认证入口、定向回归与使用说明，业务数据及迁移保持原配置。
- 验证通过后端认证 41 项、前端代理 153 项、Ruff、TypeScript 和前端生产构建。重启已确认的本机前后端并启动原 PostgreSQL 后，Chrome 全新会话访问 localhost 与 127.0.0.1 的首页、API 和刷新均为 200，54 条真实资讯可读，模型上限为 0。

## 2026-11-23 · GDELT 与 Hugging Face 来源修复

- 从 `c2467af` 接续 V1.3，本机库升级到 `0008`。资料源保留最近实际尝试、最近成功、脱敏错误类型、冷却截止及上次资料是否可读。已有最近尝试成功的来源沿用旧记录的时间，无法确认的旧成功时间仍为空。
- GDELT DOC 仅在单独选择时请求。使用有效的 `Retry-After`，并保留每轮请求至少 10 分钟的间隔。没有有效指示时连续 429 分别等待 30、60、120、240 分钟，上限 240 分钟，成功后重置。冷却与退避次数写入 PostgreSQL，冷却内的请求返回缓存状态。前端显示可再次尝试的时间，禁用所选来源和两个重试入口，到期自动恢复。
- 实测 HTTPX 使用原端点、`trust_env=False`、无项目代理。单次 GDELT 诊断探测在连接阶段超时，之后真实业务抓取得到 HTTP 429。业务日志中同源获取只尝试一次，紧接的第二次调用读取持久冷却。服务端具体限流判定依据未知。 [GDELT DOC 接口](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) · [GDELT 使用条款](https://gdeltproject.org/about.html#termsofuse)
- Hugging Face 博客旧错误记录为 HTTPX 连接或 TLS 阶段超时。本轮探测解析到 IPv4，未取得 IPv6 地址。TCP 443、带验证的 TLS 1.3 与 HTTP 均通过，原 URL 返回 200，有效 RSS 含 915 条。沿用正常 RSS 入口，将该源的连接时限缩至最多 5 秒，沿用读取时限，失败后冷却 15 分钟。实测同一业务批次 30 条成功入库。独立的 Hugging Face Transformers 发布源可继续使用。 [RSS 原地址](https://huggingface.co/blog/feed.xml)
- 数据核验覆盖全部原有 55 条资讯及其余业务记录的行指纹。新增 30 条资讯，现有 84 条真实资讯与 1 条演示，2 条模型审计仍匹配，模型调用上限为 0。后端 527 项、前端 205 项通过，Ruff、TypeScript、生产构建和两库 Alembic check 通过。Chrome 验证冷却显示、按钮禁用和到期重新开放。真实探测与采集证据保存在 `.artifacts/source-repair-20261123/`。

## 2026-11-23 · V1.4 预测质量审计

- 观察窗口开始时锁定预测版本，旧窗口内版本保留并从事前评分排除。同组参考或留出窗口重叠会被识别。回测增加同评分窗口固定 50% 的基准，历史页保持事后回放标记。
- 独立复算 vLLM 0.235000、Transformers 0.134259，基准均为 0.250000，各 6 个留出窗口。逐窗核对时间和引用、两次结果一致。窗口可用时间为历史档案回放约定，小样本和档案回溯偏差限制校准与比较结论。
- 隔离环境验证 3 项变化、5 条关系。关闭起点后 2 失效、1 重算、2 不受影响。条件性预测缺少对应资料时保持空概率。浏览器刷新核对分支、预测版本和结果。
- 527 个后端测试、205 个前端测试、Ruff、TypeScript、生产构建及 Alembic check 通过。Chrome 真实历史页和隔离业务链路通过。主库 `0008`、85 条资讯、预测快照和审计等行指纹一致，模型上限和真实调用均为 0。详见 [V1.4 审计报告](V14_FORECAST_QUALITY.md)，原始实测位于 `.artifacts/forecast-audit-20261123/`。

## 2026-11-23 · V2.0 世界事件第一阶段

- 以 `ff11852`、主库迁移 `0008` 为起点，新增宏观经济与科技产业政策两个试点。AI 资讯与业务入口继续沿用 V1。试点事件可保存多个领域、事件类型、证据标准、公告日期和官方参照链接。影响关系沿用变化、证据和上游依赖，额外保存关系类型、目标领域、有效时间及关联事件。
- 新增 `GET /api/v1/world/events` 和 `/world`，支持按试点领域筛选。详情、影响、假设及预测共用原有接口。`0009_world_events.py` 只追加两个可空字段；预测的跨领域背景写入现有定义和版本快照。已保存的 V1 预测无需回填。
- 两条真实历史资料经 `app.world_pilot` 人工核对后导入专用测试库。欧盟《芯片法》事件归入科技产业政策和宏观经济，欧洲央行利率决议作为同期观察背景。跨事件关系标注推断、方向未知、观察期间和不确定性。两条原始公告都按日期精度保留。
- 科技政策试点关闭法案生效条件后，原有三条关系中一条失效、一条重算、一条保持。原始基线与图谱接口回读一致。用欧委会公告建立 90 天内相关设计支持项目数达到 1 项的可验证命题，用央行数据建立 30 天存款便利利率终值命题。试点目前缺少可用于估计的同口径历史序列，基线和假设快照均返回 `insufficient_evidence`，概率为空。窗口从创建预测后的下一个 UTC 自然日开始，属于核验命题的功能测试。
- 本轮真实模型调用为 0。测试库 `0009` 升级及 Alembic check 通过，后端 529 项、前端 205 项、Ruff、TypeScript 和 Next.js 生产构建通过。主库在 `0008`，本轮仅执行只读完整性校验，21 张表逐行摘要一致，含 85 条资讯、2 个预测快照、2 条历史模型审计。既有本地服务沿用原进程。
- 试点入口、官方材料和复现方式见 [V2 世界事件试点](./V2_WORLD_PILOT.md)。目前事件通过人工整理导入，页面验收为组件测试和生产构建，业务验收为 FastAPI 和 PostgreSQL 集成测试。试点导入和迁移均在专用库完成。

## 2026-11-23 · V2.0 简体中文展示与本机翻译

- 实查本轮开始时主库为 `0008`，资讯 85 条。经授权增量升级 `0009` 和 `0010`，用已有导入命令加入欧委会《芯片法》与欧洲央行利率决议两条试点。新增 `translation_cache` 后，原有 20 张业务表中的所有旧行摘要一致，预测快照、评分、审计和证据原文保持原值。新增世界试点带来 2 条资讯和 3 条原始证据。FastAPI 8000、Next.js 3000 继续在本机回环地址提供服务，模型限额为 0。
- 资讯和世界事件列表返回独立译文与状态。事件分析、影响、场景及预测和回测通过只读展示接口取译文。证据编号仍指向原始引文，翻译内容单独标为供阅读。新的分析提示词要求简体中文叙述并逐字保留原语言引文。
- 本地 CPU 运行固定版本 OPUS-MT，使用简体中文目标标记、技术术语保护、版本号原样展示和数字校验。87 条资讯中 79 条有中文缓存，7 条保留原文并标为翻译未完成，待译 0 条，另有 1 条中文自编原文。两条世界事件均有中文展示，另缓存 3 条分析字段和引用译文。
- 同内容与同译文方法版本重复扫描命中原缓存。修改原文后以新哈希呈现为待译。独立工作进程每 120 秒扫描新增内容。原始抓取及证据验证与译文任务隔离。真实模型请求和外部翻译 API 调用均为 0。
- 迁移检查、Ruff、后端 532 项、前端 205 项、TypeScript 和 Next.js 构建均通过，含 PostgreSQL 真实缓存写入和回读。模型准备、复现命令、缓存边界见 [简体中文展示与离线翻译](./LOCAL_TRANSLATION.md)。
- Ego Lite 在 1280 像素桌面与 390 像素手机视口确认 AI 资讯、世界事件、结构证据、假设、预测和历史验证页面。刷新后译文一致，证据 [1] 同时可见机器译文和原始引文，欧委会原文链接实开。浏览器验收材料在本轮交付目录。

## 2026-11-23 · V2.0 翻译质量复核

- 逐条复现了 7 条旧失败。4 条为数字校验，其中包含等值金额、千位写法及 BotPsy 参数上限误译。另有 2 条遗漏专名及 1 条译码未按时结束。抽审共覆盖 16 条，修订了 Revolut 品牌、编码耗时的降幅语义、软件智能体和 NHS 等术语。三条样本在复译后做了人工措辞校订。
- 本轮经逐条审核更新 13 条缓存，含原先 7 条失败及已有中文的 6 条。每条修复的失败状态、原因、方法和时间仍可在缓存中查到。主库共 87 条，86 条译文，1 条原生中文，失败和待译均为 0。全部原始业务表和迁移共 21 张表的行指纹一致，主库仍为 `0010`。
- 金额、限定词、日期、百分比和区间的数字校验持续启用。模型遗漏标记时最多用另一种标记重试一次，仍要求全部标记准确出现。普通定时扫描复用旧译文及已记录的失败，新原文进入待译流程。
- 仅重载了本地翻译工作器，FastAPI、Next.js 和 PostgreSQL 的监听进程保持原样。模型限额为 0。4 线程 CPU 在 16 条样本上耗时中位数 0.62 秒、最长 1.24 秒，热缓存回读不运行推理。
- 后端 544 项、前端 205 项、Ruff、TypeScript、测试库 Alembic 检查通过。原始证据、影响关系、假设、预测及回测数据经数据库核验保持原值。
- 浏览器在 1280 像素桌面视口下验证了 OpenAI 资讯的金额、人数上限和刷新回读。在 390 像素手机视口下，两条 V2 世界事件正常展示，英文引文与官方 URL 保持一致。逐条失败原因、样本对照和性能原始读数已随本轮交付。
