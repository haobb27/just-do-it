# FutureLens V2.5 D 独立媒体与真实事件核验

## 来源准入

试点在 GPT 独立研发库运行。新渠道只保留原始题名、原文链接和已公布的发布时间或日期。试点发现一条 OpenAI 参考链接仅末尾斜杠不同，已记录同源关系并修正后续登记复用。媒体正文、摘要、图片和翻译未入库。源浏览和公开展示分别评估，独立研发库继续限回环访问。

| 新渠道 | 接入方式 | 使用边界 |
| --- | --- | --- |
| TechCrunch | 正式公开 RSS、已阅历史参考 | RSS 展示依发行方条款，以源名称署名并链接原文。保留源题名，不修改馈送，也不插入广告。历史参考限本机核验。[RSS 条款](https://techcrunch.com/rss-terms-of-use/) |
| Ars Technica | 正式公开 RSS、已阅历史参考 | 公开馈送仅作本机阅读索引，订阅全文与公开再发行另审。[官方 RSS 清单](https://arstechnica.com/rss-feeds/) · [出版方条款](https://www.condenast.com/user-agreement) |
| Google AI 官方博客 | 正式公开分类 RSS、已阅官方参考 | 题名、时间、链接，公开再分发另审。[官方博客使用说明](https://blog.google/about/) · [Google 条款](https://policies.google.com/terms) |
| The Decoder | 已阅历史参考，自动抓取保持禁用 | RSS 端点可连通，未找到能据以公开聚合的许可。按独立媒体登记题名、日期和链接。[编辑与出版方说明](https://the-decoder.com/about/) |
| Anthropic | 已阅官方参考，自动抓取保持禁用 | 公告站逐条核对。其服务条款限制自动抓取行为。[Newsroom](https://www.anthropic.com/news) · [条款](https://www.anthropic.com/legal/consumer-terms) |

OpenAI News 和 Hugging Face Blog 属既有来源。The Verge、MIT Technology Review、InfoQ 的公开馈送可用，许可边界仍待细项确认，本轮暂缓接入。VentureBeat 一次探测受限，Microsoft AI 博客的所试旧馈送返回 HTTP 410。机器之心、量子位和新智元暂未确认发布方明确提供且有合适使用条款的接口。

## 实际核验集

`v25d_event_corpus.json` 保存 18 条实有资讯、35 对编辑标注和 6 个事件组。审核以出版方原页及日期为依据。每日只有日期时，档案显示「仅公布日期」。TechCrunch 提供时分的记录带偏移量入库。媒体的厂商引语和厂商评分保留归因，不能据其重复出现证明性能。

同一人工标注集分两次评估。C 规则在 34 对可定案样本中正确筛出 25 对负例，漏出 9 对正例。D 新增仅题名时的产品名、版本、发布时间窗、发布范围和本地化线索。保守词项规则继续支持有正文摘要的资料。D 在同一批样本识别 9 对正例、安全筛出 25 对负例，1 对事件粒度待审核。该样本参与了规则修正，结果属于样本内核验。正式归档仍由编辑核对。负例未被机器判为归并，其人工拒绝记录独立保存。

六个档案分别覆盖 Gemini 4 Hydrogen、Gemini Mac 端电脑操作、Genie 4 研究公告、Claude Fable 5.2 与 Mythos 5.2、GPT-6 Sol 与 Luna、Google Search 接入 Hydrogen。Genie 4 韩语版记为同出版方转载，证据来源组维持 2 组。Google Search 的部署和通用模型发布按不同范围收录，部分边界关系保留待审核。

## API、数据和回滚

- `POST /api/v1/dossiers/editorial/review` 记录编辑审核，包括关联、转载、拒绝和暂缓。留存原机器类别及采用理由。
- `POST /api/v1/dossiers/{id}/brief` 保存中文编辑简报、发生日期和共同事实，至少引用档案中两个不同独立来源组。事件详情显示原始证据和口径说明。
- `GET /api/v1/dossiers/{id}/m1-evidence` 读取证据清单、原始版本、资料指向及核对时间粒度。此入口只准备参考证据，现有 M1 分析与 M2–M4 快照原样保留。
- `POST /api/v1/dossiers/{id}/sources/{news_id}/split` 拆分非锚点的可拆资讯。有转载链或有效简报证据依赖时阻止拆分。 `POST /api/v1/dossiers/actions/{id}/undo` 撤回最新有效审核、归档、拆分或简报。历史保留在追加式审计中。
- `0016` 新增 `dossier_actions` 和 `dossier_visibility`。旧档案无可见性行时依旧可见。分拆与撤销以可见性覆盖表达，不删除原文或历史记录。

回滚仅针对独立库。保留数据库备份，以及 `0016` 的两张新表、阶段 D 新增的来源/资讯/档案导出。切回阶段 C 代码并执行 `alembic downgrade 0015` 只撤销两个新表，需要完全回到 C 数据状态时应在单独数据库恢复阶段前备份再切换。只降级不会擦除这轮新增资讯和已存档关系，也不能保留撤销覆盖的显示效果。
