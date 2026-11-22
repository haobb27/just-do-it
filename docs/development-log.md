# FutureLens 开发过程记录

日期：2026-11-20。工作平台：本次 Qoder Desktop 会话。工作区初始为空、非 Git 仓库；未创建 Git 提交，也未伪造过去的编码记录。本文为人工整理的过程索引，不替代平台会话导出或比赛要求的录屏。

## 开始前：范围与架构

在创建应用代码前，已在对话输出完整目录、分层架构、11 类对象的关系及四阶段开发任务。确认仅实现工程基础、资讯接入、事件分析和三个页面；预测与情景引擎仅保留数据表，不暴露伪造结果。

环境检查发现：Node 可用、Python 3.14 和 3.12 可用；无 Docker/psql，未配置模型密钥。选择 Python 3.12.11 建立独立 uv 环境，采用项目本地依赖和临时 PostgreSQL，不改变用户系统设置。

比赛规则未提供。已明确提示当前产品是 Desktop，无法先认定其等同于规则要求的 IDE，也无法认定任何模型已获参赛许可。

## 阶段一：基础工程与迁移

实际创建 FastAPI/SQLAlchemy/Pydantic 工程、环境示例、Compose、日志、错误合约、OpenAPI 和 12 张业务表（11 类对象 + event_entities）。Next.js 前端按共享 schemas.py 合约并行实现。

执行记录：

- `uv sync` 安装并锁定后端依赖；前端 `npm install` 生成锁文件。
- 首轮导入检查通过，12 张业务表可由 SQLAlchemy 正确装载。
- npm 安装项目本地 PostgreSQL 二进制包，版本查询实际数据库为 PostgreSQL 18.7。
- 首次 initdb 在中文路径下失败：`invalid byte sequence for encoding UTF8`。没有删除用户数据，失败初始化目录由 initdb 自动回收。
- 定位为 Windows 原生 PostgreSQL 路径编码问题后，改用本项目独立的 `C:/Windows/Temp/futurelens-pg-*` 运行目录；随机密码保留在忽略文件中，数据库仅监听 127.0.0.1:55432。源码没有迁出项目。
- `alembic revision --autogenerate --rev-id 0001 -m initial`、`alembic upgrade head`、`alembic check`、`python -m app.seed` 实际通过，schema revision=0001，无漂移。

## 阶段二：真实 RSS

实现真实 HTTP、RSS/Atom 解析、有限纯文本摘要、GUID/URL 哈希去重、日期保真、超时/响应大小/重定向/允许域限制、逐源错误保存。拒绝 XML DTD，不下载文章全文。

联调发现并修复：

1. 本机 `NO_PROXY` 含 IPv6 表达，HTTPX 客户端构建抛 `InvalidURL: Invalid port ':1]'`，首轮 smoke 失败。
2. 一次网络诊断检查 DNS/TCP/TLS/代理配置，证明 OpenAI TLS 可达、Hugging Face 直连超时；不是用硬编码数据代替接口。
3. 改为 `trust_env=False` 和显式 `OUTBOUND_PROXY`，不修改系统代理；增加代理配置回归测试。
4. 真实 smoke 成功：OpenAI RSS 新增 30 条，再抓新增 0、跳过 30；Hugging Face 两次返回 FEED_TIMEOUT，界面保留错误，不加载替代演示。

执行产物：`.artifacts/smoke.json`、`smoke-run.log`、`backend-server.log`。所有已入库的外部资讯 is_demo=false，演示按显式操作另行创建。

## 阶段三：模型适配与证据验证

实现 OpenAI-compatible HTTP 和官方 Qoder Agent SDK 两条独立适配器。查阅官方 SDK 安装、授权、禁工具和 Python 类型文档，并安装 SDK 1.0.17，实际检查 QoderAgentOptions、query、access_token 和 ResultMessage 签名。

Qoder 适配器要求显式 PAT，不读取编辑器内部凭证；禁工具/MCP/插件/指令文件，单轮临时目录，超时和结构验证。HTTP 适配器校验 JSON、stop 结束原因和大小。两者共用证据、认知分类及事务写入校验。

本轮没有授权模型凭证：没有真实模型推理调用、没有声称演示是模型结果。真实资讯点击分析返回 503 LLM_NOT_CONFIGURED。测试使用 MockTransport/SDK stub，并禁止测试中的真实 HTTP。

测试发现并修复：

- 空 RSS 响应中缺少 version，原先抛 AttributeError；改成显式缺失检查，返回 FEED_INVALID。
- 模型返回 `choices:[null]` 时原先抛 AttributeError；增加 choice 对象验证，返回 LLM_INVALID_OUTPUT。
- 初轮单测 141 通过、2 失败，修复后完整数据库测试运行 193 项全部通过、0 跳过，覆盖率 96%。43 个 API 集成用例使用独立 PostgreSQL 测试库及事务回滚。
- Ruff 全目录检查及 Alembic 一致性检查通过。保留两项第三方依赖弃用警告，未通过屏蔽告警伪装结果。

## 阶段四：前端与联调（验收结果另见 verification.md）

前端完成三个页面、同源代理、来源/演示过滤、分页、主动演示、分析错误/404/空态、证据定位、生成记录和不确定性。44 项前端测试、类型检查及首次生产构建通过。主代理复查修正：生成方式与后端 model 枚举对齐、fact 图例符合本阶段“不自动核实”边界、publisher 中文标签、默认仅本机监听、Compose 显式传递构建期后端地址。

真实浏览器完成：加载自编演示 → 事件详情 → 结构分析与引用；三个页面分别在 375px/1280px 检查，共 6 组，无横向溢出或可见文字裁切；分页、缺模型、来源空态、演示过滤、引用锚点和不存在事件均通过。实际回读桌面/手机截图，未用类型检查替代 UI 验证。

收尾发现与复验：

- 首轮浏览器审计把 1px 的 `.sr-only` 无障碍文本误判为裁切；实测页面宽度正常，修正审计排除项后重跑全部布局和交互检查。保留失败日志，没有通过删除无障碍内容修复测试。
- 最新资讯最初按抓取时间排序，同批导入顺序使旧新闻排前；改为发布时间倒序、缺失时用抓取时间，增加回归用例。最终 pytest 194 passed、0 skipped、覆盖率 96%。
- 最终前端 44 tests passed，TypeScript 和 Next.js 生产构建成功；浏览器 JavaScript exception/console error 均为 0，503/404 为预期负向用例，7 个网络取消均有 canceled=true。
- 扩大 Ruff 范围至辅助脚本时发现导入顺序和脚本路径初始化的 E402；整理导入、将依赖项目路径的导入放入 main，格式化脚本与新增测试，再跑 Ruff check/format、Alembic check 和完整 pytest，均通过。
- Windows 停止前端后台启动器后，Next 子进程仍存在；再次启动被已有开发实例拒绝。根据端口、命令与项目路径确认是本次服务，未强杀未知进程；复查前端及 API 均返回 200，沿用既有服务。生产构建的成功不表述为生产服务器端到端验收。

## 目录迁移（2026-11-20）

用户指定项目统一放入 `F:/work/qoder-fight/future`，该目录作为新的项目根目录，不额外嵌套 FutureLens。

- 先核实目标为空，只停止本项目的前后端进程，并用 pg_ctl 正常关闭 PostgreSQL 后再复制数据。
- 首次复制因用户中断而停止；收到继续指令后核对部分复制状态，增量补齐，没有删除或覆盖无关目录。
- 复制 23,386 个项目文件及 3,218 个 PostgreSQL 运行文件，逐文件 SHA-256 校验全部一致；记录在 `.artifacts/migration-copy-verification.json`。
- 包含隐藏环境配置、依赖、历史日志和验收产物；原项目及旧临时数据库保留为停用回退副本，今后仅从新位置启动。
- PostgreSQL 移至项目内 `.local/postgres-runtime`，更新路径记录和辅助启动脚本；浏览器脚本的输出根目录改为相对脚本位置解析。
- Python 环境在新位置使用锁文件从本机缓存离线重装 59 个相同版本包，刷新迁移后可能失效的控制台入口，不升级依赖。
- 新目录的前端 44 项测试、TypeScript 检查和生产构建通过；后端 194 项测试全部通过，覆盖率 96%，Ruff 与 Alembic 一致性检查通过。
- SQL `SHOW data_directory` 确认数据库位于新项目内，保留 30 条真实资讯、1 条演示资讯与 1 个演示事件。服务进程核实前端、后端和 PostgreSQL 均从新根目录启动，健康接口与同源代理均返回 200。

## 证据与待确认

- 会话中保留：需求/架构输出、工具调用、并行编码、失败原因及修复、命令实际退出状态。
- 文件中保留：源代码、锁文件、迁移、测试、README、架构与过程说明。
- 本地执行产物：pytest/Vitest JUnit、smoke、浏览器量测/截图、服务日志；位于忽略的 `.artifacts/`，分享前应人工检查并按比赛要求打包。
- 初次交付时未验证：Docker 镜像实际构建与 Compose 启动、真实模型端到端、公开发布授权、本届比赛条款；当时未发布网站或代码，未向平台发送项目资料。后续已有公网地址的限制测试见下文增量记录。

## 原工程增量加固（2026-11-20）

1. 重读 README、架构、验收及已有适配器，在现有根目录建立非敏感文件备份、数据库行哈希和原 `.env` 哈希基线；只检查配置是否存在，不打印密钥，不删除历史数据。
2. 核查 Qoder SDK 官方授权/模型/用量/错误文档及安装的 1.0.17 公共类型：支持独立 PAT，但未获得本项目 PAT、模型权益或比赛许可。保持 LLM_PROVIDER=disabled，不使用编辑器内部令牌、不购买服务、不切换供应商。
3. 增量增加 FastAPI 和 Next 服务端双层 Basic、精确 Host、跨域写入限制、失败关闭和 no-store；新口令只写单独 `.env.access`。三页业务实现及原分析事务/引用验证逻辑均不动。
4. 首轮访问测试发现当前 Starlette TestClient 构造器不接受 auth 参数，改为创建后设置 client.auth；修复后全后端 265 passed、0 skipped、97% 覆盖率。原有两项弃用警告保留。
5. SDK 按实际公开的认证失效回调、AuthNotConfiguredError 和 ProcessError.exit_code=41 分类；不依赖不存在的 Result.error_code，不从错误字符串猜授权状态。增加错误脱敏、子进程凭证隔离及 mock 回归，并用实际安装类型配合 stub query 检查兼容性。
6. HF 预检 HTTP 200 后，在真实抓取时变为 ConnectTimeout；只进行一次有限三路径对照，发现 DNS 从 198.18.0.10 变为 199.59.149.136，独立 HTTP/适配器/后端一致连接超时。只细化阶段错误，不自动重试、不改变网络设置、不用演示替代；OpenAI 两轮抓取均成功跳过已存在的 30 条。
7. 三条真实资讯分析实际得到 503 LLM_NOT_CONFIGURED；没有模型调用、模型结果或新增事件。保留每条 request_id，明确成功全链路完成数为 0/3，待合法独立授权。
8. 前端 189 tests passed、类型检查及生产构建通过；构建自动更新 next-env.d.ts 的生产类型引用。启动生产前端及后端后，52 项实际 HTTP 门禁检查通过，包含已有公网的匿名 401、正确认证 200、恶意 Origin 403 和本机静态资源保护；凭证未进入前端资源。
9. 修复已有公网脚本的旧 PID 盲停/误认旧 dev/用旧 URL 冒报在线问题：核验路径、命令、创建时间和真实监听，先门禁再隧道；默认保留数据库。补齐 Windows venv 控制台入口和 npm 归一化 Next 路径的识别。四份脚本静态解析与辅助函数反例通过；只运行 status，不执行新版 start/stop 或重建隧道。
10. 门禁验收后发现已有 tunnel 进程已不在运行，原因未确认；记录当前无公网隧道，不把历史验证结果表述为现在仍在线，不清理旧 URL/PID 以掩盖状态。当前本机前后端和数据库保留运行。
11. 浏览器沿用 ego-browser 任务空间检查真实页面。调试中先后遇到跨脚本认证头需重新设置、等待后端原文而非 UI 翻译文本、滚动后返回页头按钮可见性超时；检查实际快照后调整测试，不改业务页面来迎合错误断言。实际缺模型提示和 request_id 已在 UI 出现，事件/分析页仍明确标注非实时、非模型输出。
12. 辅助结果汇总第一次使用 Windows 默认 GBK 读取 UTF-8 JSON 而失败，显式 encoding=utf-8 后成功；这是验收工具读文件问题，不是应用数据损坏。完整结果及截图索引见 verification.md 与 `.artifacts/hardening-*`。
13. 三页 375/1280 宽度复验与六张截图回读完成；筛选、分页、引用锚点及错误页通过，末轮没有 JavaScript 异常或 console error，预期 404 与两次主动取消单独记录。随后关闭浏览器任务空间，没有关闭本机服务。
14. 最后补跑 format --check 发现 7 个已修改 Python 文件尚未规范格式，只做自动排版、不改逻辑；根目录脚本从不同工作目录检查时使用了不同默认行宽，改为显式使用 backend/pyproject.toml。保留此前失败输出；最终 Ruff check / format --check、Alembic check 与全量后端再次通过（265 passed、0 skipped、97% 覆盖率），记录在 `hardening-backend-final.log` / `hardening-backend-final-tests.xml`。

原 `.env`、既有资讯/事件、四类未来模型、全部迁移、页面/组件/CSS 和锁文件的保留结果以 `hardening-final.json` 为准。Docker、真实模型全链路、比赛合规和新版公网启动/停止生命周期均未冒报完成。



## Codex M2 · 2026-11-22

- 追踪旧 8000 进程的项目归属，重启后验证 M1 零调用限额。旧 Qoder 会话退出时一并停止原数据库和前端，随后按原目录和回环地址独立恢复并验证历史数据。
- 新增 0003 迁移、影响路径验证及详情页。保留原始分析和审计，使用关系表记录变化及上游，用原始 Evidence UUID 追踪证据。
- 使用测试库的固定模型响应验证四条影响和三层关系，同一模型防护下通过正常业务事务保存。在浏览器检查已保存演示与测试库回读的多层结果，完整验收见 [Codex 交接状态](CODEX_HANDOFF_STATUS.md)。

## Codex M3 · 2026-11-22

在现有事件图上保存冻结基线、条件与逐路径差异。通过 PostgreSQL 测试库验证分支多开、保留独立影响、停止依赖路径、时间依据不足、并发版本检测及归档。浏览器实测从事件页创建假设并刷新回读。详见 [Codex 交接状态](CODEX_HANDOFF_STATUS.md)。

## Codex M4 · 2026-11-22

扩展已有预测和结果表，新增版本、人工核验、历史数据集与回测。完成保留截止前样本、截至时间滚动回测、条件性预测空概率、数据库迁移恢复演练及 Chrome 刷新回读。固定生命周期示例见 [M4 示例](forecast-workflow.md)。

## Codex V1 全链路验收第一轮 · 2026-11-22

在独立 PostgreSQL 测试 schema 中通过浏览器运行 M1–M4，验证零限额、RSS 错误隔离、证据回链、假设和预测写入与刷新、到期审核和回测。主库全程只读，详见 [验收细节](V1_INTEGRATION_ACCEPTANCE.md)。

## 2026-11-22 · V1.2 真实 AI 数据与历史验证

- 接入 GOV.UK DSIT 公告元数据，5 条官方链接均返回 200，第二次抓取新增 0 条。GDELT DOC 实测 429，Hugging Face 连接超时单独记录。
- 官方 vLLM 2025 存档包含 21 条稳定版本，按预先固定的 12 个 30 日窗口生成 6 个参考和 6 个留出案例。回测参考频率法，Brier Score 0.235000，总计 6 个评分。实际发布时间与回放可用时点分别记录。
- 主库迁移 0005 → 0006，31 条旧资讯和其余历史记录的行指纹不变。FastAPI 在确认后以原 8000 端口重启。520 项后端测试、203 项 Vitest、Ruff、TypeScript、Alembic 检查和 Chrome 浏览器通过。详情见 [V1.2 数据验收](V12_DATA_VALIDATION.md)。

## 2026-11-22 · V1.3 数据补强与 Demo 定版

- V1.2 基线为 `c96e43c`，主库迁移 `0007` 仅增加来源冷却时间。通过业务 API 新增 Google 官方发布 10 条、Hugging Face Transformers 官方发布 9 条，本机共 54 条真实资讯和 1 条自编演示。原 36 条资讯及既有业务记录均逐表核对。
- GDELT 为显式选择的可选来源，本机结果为 `FEED_RATE_LIMITED`。Hugging Face 博客的 DNS 可解析、TCP 超时，保持逐源失败隔离。Transformers 历史档案新增 34 条发布记录和 12 个案例窗口，6 个留出窗口平均 Brier Score 0.134259。
- 后端 525、前端 203 项通过，原 M1–M4 共 12 个 Chrome 检查点及当前运行环境的回读和移动端检查通过。发布来源、使用限制、演示和真实模型待验证边界见 [V1 Demo 交付指南](V1_DEMO_DELIVERY.md)。
