# FutureLens V2.1 跨事件关联

## 数据与 API

Alembic `0011` 增加 `event_links` 表。两端事件、共享主体和支撑路径沿用已有外键。每条关联记录两端原始证据编号、说明、不确定性、创建时间和分析版本。`GET /api/v1/events/{event_id}/links` 从任一端读取关联，`POST` 在当前事件下创建。以下字段可按类型组合。

| 关系 | 校验依据 | 典型字段 |
| --- | --- | --- |
| `shared_subject` 共享主体 | 两端绑定同一主体 ID，且每端至少一条所选引文包含该名称 | `shared_entity_id` |
| `precedes` 时间先后 | 两端公布日期明确且来源事件先公布，按日期精度判断 | `source_evidence_ids`、`target_evidence_ids` |
| `possible_influence` 可能影响 | 来源事件的已保存 M2 路径有变化起点，且与选定原始引文重合 | `supporting_impact_id`、可选 `target_change_id` |

全部创建请求都需要 `target_event_id`、`relation_type`、两端证据 ID 数组、`reasoning` 和 `uncertainties`。两端均从 M1 输入快照校验引文位置和原文链接。共享主体按无向关系归一化，影响和时间关系按方向检查整体拓扑。首次创建返回 `201`，有效的相同请求返回 `200` 和原 ID。同一事件对、同类型的冲突修改和循环返回 `409`。混用演示与真实事件、反向日期和不合法的证据返回 `422`。

前端在事件的影响关系区展示中文关联、公布日期和两端证据。共享主体沿用已绑定的原称。展开关联可查看原始引文及链接。已核对主体或日期的状态仅覆盖这两类可查事实，影响关系标为推断。演示事件之间的链接标为测试案例。

## 假设及预测

M3 将关联一并冻结到分支基线。关闭政策变化时，来源路径失效会使依附它的关联失效。日期调整或目标变化的后果缺少依据时显示待推演。档案中已记录的主体、公布日期及不受影响的路径保持原样。后来新增的关联适用于新基线，既有分支继续使用自己冻结的版本。

M4 的 `event_link_ids` 接收当前事件或所选分支基线中的关联。冻结的关联快照包含证据与公布日期。若分支中的关联失效或待推演，创建接口提示不可引用。当前跨事件样本缺少有效的参考数据集，返回 `insufficient_evidence` 和空概率。既有 V1、V2.0 预测定义可按原格式回读。

## 官方案例

试点使用四份公开资料，官方记录与测试数据库的验收场景分别标明。欧委会在 2023-11-30 的公告注明芯片联合事业在《欧洲芯片法》下启动。这给出了可核对的政策执行路径，推断仍需更多资料检验。利率决议及首批 AI 工厂公告在该流程中仅参与日期先后和预测背景。

- [欧洲央行 2023-09-14 利率决议](https://www.ecb.europa.eu/press/pr/date/2023/html/ecb.mp230914~aab39f8c21.en.html)
- [欧盟委员会 2023-09-21 芯片法生效公告](https://digital-strategy.ec.europa.eu/en/news/digital-sovereignty-european-chips-act-enters-force)
- [欧盟委员会 2023-11-30 芯片联合事业启动公告](https://digital-strategy.ec.europa.eu/en/news/commission-launches-chips-joint-undertaking-under-european-chips-act)
- [欧盟委员会 2024-12-10 首批 AI 工厂遴选公告](https://digital-strategy.ec.europa.eu/en/news/seven-consortia-selected-establish-ai-factories-which-will-boost-ai-innovation-eu)

复测时将 `DATABASE_URL` 和 `TEST_DATABASE_URL` 指向专用测试库，用现有虚拟环境执行 `python -m alembic upgrade head`、`python -m alembic check` 及 `python -m pytest -q tests/test_event_links.py`。样本导入保存在 `backend/tests/v21_pilot.py`，限定两个项目测试库。模型配置采用 `LLM_PROVIDER=disabled`、`LLM_MAX_CALLS=0`。
