# FutureLens V1.2 真实数据验收

2026-11-22 · 基于 `a143b34`

## 资讯来源和使用权

| 来源 | 实测 | 选择与使用限制 |
| --- | --- | --- |
| GOV.UK Search | HTTP 200，筛选后真实入库 5 条，重复导入 0 条 | 选用英国政府的公告索引，覆盖 DSIT 官方公告，范围较窄。只保存标题、最长 600 字的索引摘要、官方链接及元数据。保留 OGL v3.0 署名及许可链接，第三方权利等排除条款仍适用。每次手动抓取最多请求 8 条候选，无自动轮询与自动重试。 |
| GDELT DOC 2.0 | HTTP 429 | 可检索跨站报道并链接发布方。此次可达性测试受限，未启用。即使以后接入，GDELT 索引和原出版方报道的使用权仍需分别核对。 |
| OpenAI News | RSS 直连 HTTP 200 | 原有已登记来源。本轮仅探测，既有业务记录按原样保留。 |
| Hugging Face Blog | DNS 解析成功，连接阶段超时 | 原有 `FEED_TIMEOUT`，独立诊断。接口回归证实同一批次其他来源仍成功。 |

- GOV.UK 的 [Search API 文档](https://docs.publishing.service.gov.uk/repos/search-api/using-the-search-api.html)、[字段定义](https://github.com/alphagov/search-api/blob/main/config/schema/field_definitions.json)、[再利用说明](https://www.gov.uk/help/reuse-govuk-content)、[OGL 条款](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)。
- GDELT 的 [DOC API 说明](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)和[数据使用条款](https://www.gdeltproject.org/about.html#termsofuse)。

通过 `POST /api/v1/ingestions` 对正式业务服务执行两次真实抓取，`GET /api/v1/news` 回读了 5 条。5 个 GOV.UK 官方原文均经 HEAD 验证返回 HTTP 200。所有条目都携带来源更新时间；索引没有为这些条目提供首次发布时间，接口返回 `null`。抓取时间与前两者独立。原文发布方、内容待核验状态、来源许可证在浏览器可见。数据源防重以官方 `content_id` 为准。接入只收录资讯，所有新记录 `event_id=null`。第三方来源无法借由写入原文链接提高证据等级，官方陈述依然执行 M1 证据校验。

## vLLM 稳定版历史案例

命题为「vLLM 在接下来 30 日内是否至少发布 2 个正式稳定版？」口径为以发布 API 的 `published_at` 为准，计入公开、非预发布、匹配 `vX.Y.Z` 的唯一发布记录。样本范围为 `[2025-01-01T00:00Z, 2025-12-27T00:00Z)`，连续 12 个不重叠窗口。官方 [vLLM 发布档案](https://github.com/vllm-project/vllm/releases)和 [GitHub Releases API](https://docs.github.com/en/rest/releases/releases#list-releases)提供记录。采集使用公开接口，两页返回 200；档案快照只包含 21 条的发布 ID、版本标签、发布时间与链接。抽查首条发布原文返回 200。使用条件见 [GitHub API 条款](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms)。

观测、阈值与切分协议在获取这批记录前写入仓库收录的 `data/historical/historical-protocol.json`。前 6 窗作为参考样本，后 6 窗为留出集。本版只用固定的参考频率方法，无参数搜索。每个历史估计仅看其观测起点前达到可用时间的参考窗口。窗口结果以收盘后 24 小时作为保守的回放可用时间；真实发布时刻和此次采集时间另有记录。评分只计已在回放截止 `2025-12-28T00:00Z` 达到可用时间的留出记录，概率和实际结果关联到各自案例及发布记录。

| 留出窗口 | 参考窗口数 | 历史估计 | 实际发布次数 | Brier Score |
| --- | ---: | ---: | ---: | ---: |
| 07 | 5 | 60% | 2 | 0.160000 |
| 08 | 6 | 50% | 1 | 0.250000 |
| 09 | 6 | 50% | 1 | 0.250000 |
| 10 | 6 | 50% | 1 | 0.250000 |
| 11 | 6 | 50% | 2 | 0.250000 |
| 12 | 6 | 50% | 2 | 0.250000 |

**6 个留出窗口的平均 Brier Score 为 0.235000。** 第一窗起点时第 6 个参考结果仍未达到可用时点，因此仅使用 5 窗。任一估计的合格参考窗少于 5 个时，M4 返回证据不足。逐次核对实际采用的参考 ID、目标窗口时间和结果时间，未发现按现有档案时间可见的未来样本进入估计阶段。当前档案有回溯局限，删除或修订记录无法用逐日快照还原，时间切分不能排除此类档案偏差。样本来自一个项目，6 次评分不足以证明通用预测准确率。页面清楚标为事后回放，导入未创建当年真实预测或补写历史业务事件。

## 复现

在目标开发库或专用测试库先应用 `alembic upgrade head`。从项目根目录进入 `backend`，沿用已有虚拟环境和数据库配置。

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe -m app.import_release_history ..\data\historical\vllm-2025-release-metadata.json
```

离线导入复用 M4 的数据集和回测服务。相同快照重复导入返回相同记录。数据集版本为 `vllm-stable-30d-2025-v1-420c7bd5ecc224da`，方法版本为 `binary-reference-frequency-v1`。本机实测数据集 ID `342dc655-5fd7-426a-8b49-41fefe2829ba`，回测 ID `266598aa-9c62-4cfa-9d24-098602864c6d`。现有接口可回读 `GET /api/v1/forecast-datasets/{id}` 及 `GET /api/v1/forecast-datasets/{id}/backtests`；前端入口为 [历史验证](http://127.0.0.1:3000/history)。

## 验收与保全

- 专用 PostgreSQL 测试库运行 520 项 pytest，Vitest 203 项。Ruff、TypeScript 及主库和专用测试库的 Alembic check 通过。
- Chrome 走现有应用验收真实资讯筛选、许可链接、原始及更新时间字段、历史案例、发布证据、回测分数和页面刷新，未记录 JavaScript 错误。原有 M1–M4 12 个端到端检查点另在专用测试库全部通过。
- 主库增量迁移从 `0005` 到 `0006`。历史字段和行指纹保持一致，包括原有 31 条资讯、事件、证据、假设、预测版本、2 条模型审计。当前总资讯 36 条，其中 1 条自编演示。模型上限及真实模型调用次数均为 0。只重启了已确认归属的 8000 FastAPI，应用及数据库仍仅绑定回环地址。
- V1.3 需要扩大可授权来源和独立历史系列，补齐索引缺失的首发时间，处理 Hugging Face 连接问题。真实资讯的自动事件分析须等待授权运行时配置。
