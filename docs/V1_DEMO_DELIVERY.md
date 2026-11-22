# FutureLens V1.3 本机 Demo 交付指南

2026-11-22 · 基线 `c96e43c` · PostgreSQL 迁移 `0007`

## 1. 交付状态

达到本机比赛 Demo 标准。首页展示可回到发布方的海外 AI 资料，演示资料独立标识。已验证 M1 证据、M2 影响图、M3 假设比较、M4 命题／快照／结果审核，也能查看真实档案的历史留出回测。现有真实资讯共 **54 条**，另有 1 条自编演示。

真实运行时模型的端到端验收仍待授权。新入库的真实资讯没有派生的 AI 分析、影响关系或概率。真实预测上线后的到期结果跟踪与校准、公开部署、其他领域和量化交易均在本机 Demo 范围之外。

## 2. 架构与业务关系

浏览器通过 Next.js 同源 API 连接 FastAPI，PostgreSQL 存储来源、分析、快照、审计和回测。Alembic 管理 schema。

| 模块 | 输入与输出 |
| --- | --- |
| 资讯接入 | 固定的 RSS 或公开 API → 来源、可追溯资讯和健康状态。按来源和稳定标识去重。 |
| M1 事件与引用 | 资讯 → 带证据编号的事件、变化与认知类别；引用准确支持与独立核实分别判断。 |
| M2 事件影响 | 事件、变化与证据 → 可按 ID 回链的影响路径，标明关联依据和不确定性。 |
| M3 假设推演 | 独立保存基线、选定变化和覆写条件；只重算受影响路径，保留依据不足项。 |
| M4 可验证预测 | 影响或假设 → 有期限、指标和验证标准的命题；保留历史概率快照与人工结果审查。 |
| 历史验证 | 版本化官方档案 → 固定参考/留出窗口 → 概率、实际结果、评分及可点击的发布证据。 |

详细分层见 [架构](architecture.md)。

## 3. Windows 本机启动

环境需要 Python 3.12+、uv、Node.js 和现有 PostgreSQL。配置模板和依赖锁文件均在仓库，旧环境沿用其数据库和设置。新环境先按 [README](../README.md) 恢复依赖并设置服务器侧数据库连接；应用库和测试库使用不同数据库名。

从仓库根目录执行，前后端在两个 PowerShell 窗口运行，数据库需先可连接。已有监听时复用对应进程。

```powershell
./scripts/dev.ps1 migrate
./scripts/dev.ps1 backend
# 另一个终端
./scripts/dev.ps1 frontend
```

打开 [资讯工作台](http://127.0.0.1:3000/) 和 [历史验证](http://127.0.0.1:3000/history)。本机 Demo 使用回环与 Origin 校验，无需共享口令。后端健康页为 [FastAPI health](http://127.0.0.1:8000/health)。验收实例的数据库端口为 55432，按本地 `DATABASE_URL` 为准。

历史资料可从仓库快照离线恢复。以下命令从 `backend` 目录执行，默认写入当前后端配置的数据库；仅在明确选好的开发库或专用测试库使用。重复导入同一快照回读同一版本及回测。

```powershell
uv run --extra qoder python -m app.import_release_history ../data/historical/vllm-2025-release-metadata.json
uv run --extra qoder python -m app.import_release_history ../data/historical/transformers-2025-release-metadata.json
```

## 4. 模型配置与费用

Demo 固定 `LLM_MAX_CALLS=0`。开发者可使用 `LLM_PROVIDER=disabled`；本机配置中即使存在合法供应商信息，计数上限为 0 时新推理同样会被阻止。本轮真实调用次数为 0。历史参考频率、Brier Score 和已存对象回读无需模型。

未来独立授权测试可选择 `openai-compatible`，在后端环境配置自己的 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`；或选择 `qoder-sdk`，使用个人合法授权的 `QODER_ACCESS_TOKEN` 和 `LLM_MODEL`。密钥置于被 Git 忽略的服务端环境，后端重启后读入。命中已有事件时优先回读，实际尝试通过 PostgreSQL 审计累计。真正测试前须核对授权、供应商定价与账单限制，再确定本次允许的调用额度；这个数字是次数保护。Codex 编程会话与网站运行环境独立。

## 5. 来源与网络

| 来源 | 验收情况与用途 |
| --- | --- |
| Google Gen AI Python SDK | 实际 API 入库 10 条正式版本公告。仅使用公开发布的版本标签、时间和链接；摘要依据标签生成。 [官方发布页](https://github.com/googleapis/python-genai/releases) |
| Hugging Face Transformers | 实际 API 入库 9 条正式版本公告。同一公司的博客不可达时可展示该发布流。 [官方发布页](https://github.com/huggingface/transformers/releases) |
| OpenAI News | 原有 RSS 本机返回 200，原有 30 条保存资讯继续可读。沿用受限摘要，公开再分发时需另外核对内容权利。 [原始 RSS](https://openai.com/news/rss.xml) |
| GOV.UK / DSIT | 原有 5 条官方 AI 公告可回读，本机索引返回 200。保留 OGL v3 署名、原文和第三方权利例外。 [再利用条件](https://www.gov.uk/help/reuse-govuk-content) |
| Google 官方 AI 博客与 Anthropic | Google AI 类目 RSS 新地址返回 200，旧地址 301；本轮选用元数据边界更清楚的 Google 官方 SDK 发布资料。测试的 Anthropic 新闻 RSS 地址返回 404，未作为数据源。 |
| Hugging Face Blog | 博客域名成功解析，TCP 443 连接超时，尚未达到 TLS 握手或 HTTP 重定向阶段。本机没有启用项目出站代理，独立验证了超时不会阻塞其他来源。 |
| GDELT DOC 2.0 | 仅支持显式选择。直接探测曾在连接阶段超时，后经实际业务抓取复现 HTTP 限流，状态 `FEED_RATE_LIMITED`、入库 0 条，立即再请求返回缓存。仅表示第三方索引，保留 GDELT 署名和原始发布方链接。 [接口公告](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) · [数据使用条件](https://www.gdeltproject.org/about.html#termsofuse) |

两个 GitHub 源使用公开 [Releases API](https://docs.github.com/en/rest/releases/releases#list-releases)和[平台 API 条款](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms)。仓库源码许可证另列，资料库只存版本元数据。抽查 3/4 个官方发布原文返回 HTTP 200，另一个在本机连接超时。冷却期间可继续读取已入库资料。GitHub 最小间隔 5 分钟，GDELT 10 分钟。GDELT 的 HTTP 429 遵循有效的 `Retry-After`，缺失时退避至少 30 分钟；同源锁与冷却时间跨请求和进程保存，未设置自动重试。GDELT 入库时不把收录时间冒作原文发布时间。

## 6. 一条完整演示路线

1. **真实资料。** 在首页按 Google 或 Hugging Face Transformers 筛选，点开「查看官方发布」，指出原始发布时间和独立核验标记。观察模型上限提示。
2. **结构分析与关系。** 回首页点击「加载自编演示」，进入事件详情和「结构分析与引用」。按引用编号回到原始演示片段，指出影响路径与变化、依据的对应关系。
3. **假设推演。** 在关系图选择一项变化创建假设分支，将条件改为「未发生」或指定日期并保存。比较基线、改变项和依据不足的路径，刷新重开保存的分支。
4. **预测命题、统计和核验。** 从影响关系打开预测页，填写验证来源、可量化指标、阈值与观察天数。演示分支显示证据不足时可直接说明。完整的计时回放使用独立测试库脚本，实际业务 UI 会依次创建 60% 和 66.667% 两个演示快照、到期录入结果、核对旧快照，并执行示例评分。
5. **真实历史验证。** 打开「历史验证」，切换 vLLM 与 Transformers，展开留出窗口，回到官方发布页，解释参考数量、当时可用资料及评分局限。

跑第 4 步的完整彩排，从仓库根目录执行 `python -B scripts/v1_demo_browser.py`。该验收依赖已运行的本机 Next.js/后端、系统 Python 的 Playwright、Chrome 和专用 PostgreSQL 测试库。它使用明确标记的固定输入和测试时钟，调用真实 M1–M4 业务 API。证据保存至 `.artifacts/`，主库保持只读。 [业务回归说明](V1_INTEGRATION_ACCEPTANCE.md)

## 7. 真实历史回测

两套历史档案分别来自 vLLM 项目与 Hugging Face Transformers 项目。每套使用 2025-01-01 至 2025-12-27（不含右端）的 12 个连续 30 日窗口，前 6 个参考、后 6 个独立留出，判定窗口内是否至少有 2 个公开、非预发布的 `vX.Y.Z` 正式版本。Transformers 协议在本轮采集前保存，排除草稿、预发布及其他标签。原始 `published_at`、窗口截止和采集时间分别保存。回放约定为窗口结束 24 小时后可用，评分只覆盖在回放截止时可判定的窗口。

| 官方档案 | 发布记录 | 参考窗口 | 留出评分样本 | 方法 | Brier Score |
| --- | ---: | ---: | ---: | --- | ---: |
| vLLM | 21 | 6 | 6 | 参考窗口达标频率 | 0.235000 |
| Hugging Face Transformers | 34 | 6 | 6 | 参考窗口达标频率 | 0.134259 |

Transformers 逐窗口结果如下。使用持久化数据集 `4ef2772e-8e96-477b-bb6c-98be7a0e46d9`、版本 `transformers-stable-30d-2025-v1-aa33cbfeb26be213` 以及回测记录 `4bd685f3-1835-455f-af67-854a3bc5c0fa` 可逐条追到发布原文和参考样本。

| 留出窗口 | 实际发布次数 | 当时可用参考窗口 | 历史估计 | Brier Score |
| --- | ---: | ---: | ---: | ---: |
| 07 | 4 | 5 | 100% | 0.000000 |
| 08 | 5 | 6 | 83.333% | 0.027779 |
| 09 | 3 | 6 | 83.333% | 0.027779 |
| 10 | 2 | 6 | 83.333% | 0.027779 |
| 11 | 2 | 6 | 83.333% | 0.027779 |
| 12 | 0 | 6 | 83.333% | 0.694439 |

固定方法没有依留出结果调参。第一个留出窗只使用 5 个当时可用的参考窗，后续每窗使用 6 个。5 个参考窗口全部达标时，经验频率会显示 100%，它只描述这 5 个历史样本。评分是概率对真实二元结果的平方误差；样本少于 5 个时 M4 返回证据不足。当前档案可能经过事后修订或删除，两个项目也可能承受共同的行业影响。两个小规模留出样本的评分只描述各自回放，不能推出通用准确率、市场表现或当年发布过的预测。

## 8. 验收、已知问题与延伸

- pytest 525 项，Vitest 203 项，Ruff、TypeScript、业务库及专用测试库的 Alembic check 均通过。12 个隔离 Chrome 端到端检查点通过。迁移后 Chrome 同源 API 回读两家官方源、两个历史档案及既有演示，375/1280 CSS 像素宽度均无横向溢出，未记录 JavaScript 错误。
- PostgreSQL `0007` 只给 `sources` 添加可空的 `next_fetch_at`。原 36 条资讯和其余业务表的历史字段指纹在迁移、真实写入和重启后逐表一致，含原始 31 条、5 条 GOV.UK、2 条历史模型审计、事件、关系、场景及预测快照。
- 已知限制为 Hugging Face Blog 连接失败、GDELT 可达性不稳定、部分索引首发时间缺失、模型授权和真实预测校准待验。早期依赖的两个弃用提示仍在。外网部署需要另行授权和验证。
- V2 可复用 SourceAdapter、ModelAdapter、ProbabilityEstimator，保留 `domain` 字段、证据关系、时间语义和版本快照。扩展时应新增独立领域规则及评估数据；V1 路由当前只开放 AI。
