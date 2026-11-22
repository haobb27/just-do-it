# FutureLens V1 架构

## 范围与决策

V1 仅开放 `domain=ai`，支持来源接入、证据结构化、影响关系、假设推演、预测版本、结果审查和历史回测。概率校准、跨领域检索与多用户账户仍待开发。采用前后端分离的模块化单体，无消息队列、向量库或微服务；手动抓取与单条分析以同步 HTTP 完成，降低部署复杂度。未来高并发需任务队列与全局限额，而不是直接公开本地版本。

Next.js + TypeScript + Tailwind → 同源 `/api/v1` 重写 → FastAPI/Pydantic → SQLAlchemy/Alembic → PostgreSQL。生产目标数据库为 PostgreSQL；测试也使用 PostgreSQL，不使用 SQLite 代替其 JSONB、约束或并发语义。

## 目录与职责

- `backend/app/config.py`：仅服务端环境变量；模型密钥使用 SecretStr。
- `database.py`、`models.py`、`migrations/`：连接、领域表、版本化迁移；请求不自动 create_all。
- `schemas.py`：请求、响应、模型输出 Schema；OpenAPI 由其生成。
- `adapters/sources.py`：可替换 SourceAdapter；RSS/Atom 实际 HTTP 请求、大小/超时/重定向限制、纯文本摘要。
- `adapters/llm.py`：ModelAdapter 与 OpenAI-compatible HTTP；`adapters/qoder.py`：官方 Qoder Agent SDK 可选接入。
- `services/ingestion.py`：来源隔离错误、幂等导入；`services/analysis.py`：引用校验、事务持久化和重复调用防护。
- `api.py`：API；`main.py`：健康检查、统一错误、JSON 请求日志与 Origin 校验；`access.py`：Basic 凭证及精确 Host 校验。
- `frontend/proxy.ts`：服务端全路由访问门禁，包含静态资源与 API 重写；不修改原有页面。
- `seed.py`：幂等初始化来源；演示资料仅显式请求后创建。
- `frontend/app/`：资讯页、事件详情页、分析页；`frontend/lib/`：类型与统一 fetch 错误处理。
- `scripts/`：启动、真实请求 smoke、测试和本机数据库辅助脚本。
- `docs/development-log.md`、`verification.md`：开发过程与验收边界；`.artifacts/` 为忽略版本控制的执行产物。

## 数据关系

主要业务对象使用 UUID 与带时区的时间字段，关联表使用外键组合约束。Alembic 单独维护 schema 版本。下表为基础对象，M2–M4 扩展见对应章节。

| 表 | 核心关系与约束 |
|---|---|
| sources | 名称唯一；适配器类型、feed、网站、来源性质、使用说明、获取状态 |
| news_items | source_id 外键；source_id + external_id 唯一；external_id 来自适配器定义的稳定标识；摘要≤600 字符；原始链接、发布/获取时间、domain、is_demo |
| events | news_item_id 唯一；domain 索引；分析 JSONB、输入快照及哈希、模型、provider、提示词版本、generation_method |
| entities | name + entity_type + domain 唯一；未做跨语言主体消歧 |
| event_entities | event_id + entity_id 复合主键 |
| event_changes | event_id 外键；描述、认知类别、证据索引 |
| evidence | event_id + position 唯一；news_item_id 外键、原文短引、URL、来源性质、verification_status |
| impact_relations | event_id 与可选 target_event_id 外键；目标、机制、方向、认知类别、证据索引；不是概率预测 |
| forecasts | event_id 外键；命题、预测区间、0≤probability≤1、horizon_end>horizon_start；定义与不可变版本由 M4 服务维护 |
| scenarios | event_id 外键、名称、假设、状态、冻结的 M2 基线与变更差异 |
| scenario_variables | scenario_id + name 唯一；原值/改值 JSONB、单位及关键变化关联 |
| forecast_outcomes | forecast_id 唯一；判定结果、时间、理由、证据 ID 集合及当前审核结果 |

领域不是数据库枚举，未来可新增 economics/finance/politics/technology/culture，而 V1 API 始终限定 ai。当前一条资讯对应一个分析事件，重复请求返回已保存事件；未来多资讯融合、版本化重分析和证据修订需要另行迁移。证据索引只指向该事件有序证据列表，写入前必须通过应用校验。下游 API 保留原事件、影响、假设版本和证据关系，回测使用独立历史数据集。

## 信任与事实边界

认知类别：fact / official_statement / inference / assumption。本阶段只有单条标题和短摘要，不具备独立验证条件，因此拒绝模型将任何输出标为 fact。官方来源的声明仍是 unverified；官方 feed 不能证明声明本身真实。Hugging Face 博客含社区贡献，按 publisher 而非 blanket official 处理。

模型必须返回严格 JSON，不接受代码围栏和多余字段；限制集合/文本长度、证据索引和关键字段。每个引用须逐字匹配标题或摘要且 URL 对应输入，禁止编造引用。潜在影响只允许 inference/assumption。引用匹配证明的是出处，不证明语义蕴含或主张真实性。原始资料和哈希记录实际输入，不下载全文。内容作为不可信数据发送，不能发起工具调用。

Qoder 适配器显式使用独立 PAT，禁止隐式使用编辑器登录；`tools=[]`、`skills=[]`、`setting_sources=[]`、无 MCP/插件、dontAsk、单轮、临时工作目录。SDK 自身启动本地 CLI，不等于系统级沙箱；部署需额外隔离和账户费用限制。没有凭证或未满足比赛规则时保持 disabled，不能声称已验证真实模型。OpenAI-compatible 接口独立可替换，服务端校验相同。

## 可靠性与安全

- RSS 地址仅来自服务端允许列表，禁止 API 输入任意抓取 URL；所有重定向重新验证，拒绝 DTD/实体、超限数据和无效 feed。
- 展示纯文本与 HTTP(S) 原文链接；不执行 feed HTML 或复制第三方全文。公开 RSS 并不自动赋予商用转载权，发布前须核查来源条款。
- 来源失败逐项记录，不自动回退演示。演示数据自编、URL 使用保留的 `.invalid` 域、无假发布时间、generation_method=demo_fixture、模型名为空。
- 导入使用 PostgreSQL ON CONFLICT；单资讯分析采用事务级 advisory lock，避免并发重复付费；失败事务不留下半成品事件。
- 日志包含 request_id、状态、路径、时长，不记录密钥、模型原始请求或数据库凭证；错误响应不暴露上游正文。
- 本机启动脚本启用回环免登录模式，仍校验准确 Host 和写入 Origin。共享启动模式使用同一演示 Basic 凭证，缺配置拒绝访问。`.env.access` 独立保存随机口令，不改原 `.env`，不向 SDK 子进程传递口令。
- 仍仅回环监听；公网必须使用 HTTPS 及精确 Host/Origin 允许列表。无多租户隔离、单用户撤销、生产限流或费用上限，不能将基本演示门禁当作完整生产安全方案。Origin 检查不是鉴权。

## 比赛与后续

本轮在 Qoder Desktop 会话中实际编码、运行和测试。用户尚未给出本届比赛规则，不能断言 Desktop 与 IDE 等价，也不能断言某模型/凭证合规。保留会话与本地记录，待提供规则后补齐逐项映射；不得倒填未发生的提交或测试。

下一阶段先完成真实模型授权与评测集、来源使用权确认、多证据交叉验证，再讨论预测目标、时间窗、概率校准/Brier score、ForecastOutcome 解析标准与 ScenarioVariable 传播规则。


## M2 事件关系

- `ImpactRelation` 继续保存旧版分析的对象描述、影响机制、方向和证据位置。`impact_details` 为该影响补充目标实体 UUID、推理、不确定性、图版本和生成时间。由 `impact_change_links`、`impact_parent_links` 保存多对多关系，原始引用位置通过本事件 `Evidence` 解析成稳定证据 UUID。
- 模型适配器接收有界的影响路径草案。引擎拒绝无效引用、重复节点、找不到的主体和循环，允许在多个父节点间合并影响。子节点继承起点，引用和认知类别分别保留，缺少直接引用时增加明确标识。
- 已保存事件整理使用行级锁和同一事务。共同引用可以提供关联定位，无法唯一对应实体或变化时保留标签和限制。新事件中的影响结构和模型审计仍走原事务及预算控制。
- 事件详情读取专用关系 API。M3 使用变化 UUID 分支，M4 使用事件、影响及证据 UUID 记录验证问题。复杂可视化和概率推断留在后续阶段。

## M3 假设推演

- 场景复用 `scenarios` 与 `scenario_variables`。`0004` 只增加可空字段和变化外键。分支保存事件输入哈希、完整 M2 快照、快照哈希、修改条件、版本和差异结果。一条分支改一项变化，编辑沿用创建时的基线。
- 条件为是否发生或指定日期。M2 路径按依赖顺序计算。关闭所有已记录起点且各上游路径已失效时，结构化路径失效。有剩余起点或上游时记录重算结果及不确定性。共同引用、缺失起点和缺失时延标记依据不足。当前规则的新增关系数量固定为 0。
- 归档只处理场景数据，修改和归档要求提交当前版本，事务行锁避免覆盖并发编辑。其他事件、证据与原关系通过已有 UUID 继续查询。
- `ScenarioEvaluator` 提供独立的计算接口。现有实现只接受已冻结的 M2 数据和结构化条件。预测可在后续使用 `scenario_id`、`revision`、`baseline_hash`、变化 UUID、影响 UUID 与证据 UUID 追溯构建输入。

## M4 可验证预测

- `forecasts` 保存客观阈值命题、观察窗口、所属事件及影响关系，条件性预测保存假设分支修订号、条件和基线哈希。`forecast_versions` 通过 API 追加，冻结问题、原始引用、数据截止、估计及算法版本。
- `forecast_datasets` 保存人工登记的官方观测资料和首次公开时间，参考与留出按角色分开。经验频率基于不少于五条同口径且当时已公开的参考案例。换用数据集时校验来源、演示类型、指标、单位、阈值和窗口长度。`ProbabilityEstimator` 保留独立的替换接口。
- 到期后验证覆盖全窗口的来源域名、发布时间和观测值，使用阈值生成结果。`forecast_reviews` 追加人工复核和更正，`forecast_outcomes` 保留当前判定。缺失和冲突对应待验证，审核人明确记录永久缺证时可标记无法判定。
- `forecast_backtests` 为每次回测保存数据集、时间截止和模型版本。每条留出案例仅使用其预测时间点前公开的参考资料，其实际结果还须在回测截止前公开。有效的二元判定和有概率的版本才计 Brier Score。

## V1.2 资讯来源与历史档案

- GOV.UK Search 是单独的 `govuk_search` 适配器。固定 HTTPS 地址和 DSIT 筛选只收集标题、短摘要、官方 URL、来源分类及时间。`first_published_at` 和 `public_timestamp` 映射至不同字段，资讯首次发布时间缺失时为空。按 `source_id / content_id` 去重，资料首次入库后保留其快照；来源状态单独记录每次抓取结果。
- Alembic `0006` 给 `sources` 加入可空的 `license_url`，给 `news_items` 加入可空的 `official_url`、`source_updated_at`、`source_category`。资讯 API 区分 `demo`、`pending`、`official_source`；最后一项表示可回溯官方公告，正文陈述仍待独立核验。原有 M1 的证据分级和审计接口继续执行。
- 审核过的 vLLM 发布清单由本地 CLI 经 M4 的 `create_dataset`、`run_backtest` 写入历史数据集和回测。数据集版本绑定发布记录内容，观测窗口、证据和各次评分的参考 IDs 一并留存。公开的数据集写入 API 不能上传官方档案标识。回测是事后重建的结果，使用原有 JSONB 快照，无需新增业务表。
- `/history` 使用现有数据集、详情、回测读接口。GOV.UK 资讯、vLLM 历史数据与自编演示有独立来源和显示状态。

## V1.3 来源稳定性与扩展边界

- 两个固定的 GitHub Releases API 地址复用 `SourceAdapter` 及现有事务。源内以正式版本标签唯一，发布时间取 `published_at`。短摘要按标签生成，正文和附件不进入资料库。
- GDELT 是明确选择的第三方索引，常规抓取批次排除。抓取服务按源锁行，从 PostgreSQL 回读 `next_fetch_at`，间隔内返回 `cached` 并仍使用已入库数据。GitHub 源间隔 5 分钟，GDELT 10 分钟。HTTP 429 取 `Retry-After` 与最短间隔的较晚时间，缺失指示时退避 30 分钟。没有后台重试；失败不覆盖已有资讯。
- Transformers 与 vLLM 使用相同的历史观测口径，各有独立来源、参考集、留出集、归档版本和回测快照。两组结果分别展示，历史可用时间与此次收集时间分开。
- V2 可在 SourceAdapter、ModelAdapter 和 ProbabilityEstimator 三个边界扩展来源、模型与统计法。领域列、证据关系与版本对象可复用。开放其他领域前，需分别定义领域词表、事件判定规则、授权来源和评估集，继续经过结构校验与成本审计。
