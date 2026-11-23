# V2 世界事件试点

## 试点资料

| 事件 | 领域 | 公告日期 | 核验入口 |
| --- | --- | --- | --- |
| 欧盟《芯片法》正式生效 | 科技产业政策、宏观经济 | 2023-09-21 | [欧盟委员会公告](https://digital-strategy.ec.europa.eu/en/news/digital-sovereignty-european-chips-act-enters-force)、[法规 2023/1781](https://eur-lex.europa.eu/eli/reg/2023/1781/oj/eng) |
| 欧洲央行 2023 年 9 月利率决议 | 宏观经济 | 2023-09-14 | [欧洲央行公告](https://www.ecb.europa.eu/press/pr/date/2023/html/ecb.mp230914~aab39f8c21.en.html)、[利率时间序列](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html) |

两条记录导入标题、短引和官方链接。日期按公告精度保存。央行公告列明新利率于 2023-09-20 生效。利率变化在芯片政策下作为同期融资环境背景，关系方向为未知，备注说明缺少项目融资成本或因果估计。

## 数据和接口

- `Event.world` 保存领域标签、事件类型、公告日期、来源和证据标准。`ImpactDetail.world` 保存关系分类、目标领域和观察区间，关联事件沿用 `ImpactRelation.target_event_id`。关系里的推理、证据 UUID 和不确定性沿用 M2。
- 世界事件入口为 `/world`，列表接口为 `GET /api/v1/world/events`。试点可用 `domain=technology_policy` 和 `domain=macroeconomics` 筛选。现有 `/api/v1/events/{id}` 及子接口继续提供详情、影响、假设和预测。
- 预测快照保存参与验证命题的路径 ID、关联事件及其证据 ID。分支已移除的路径排除在该快照的支撑路径之外。可核验结果需遵守预测定义指定的发布机构、观察期和指标口径。

## 复现实验

在 `backend` 目录使用项目虚拟环境。按照 README 配置专用 PostgreSQL 测试库并设置 `TEST_DATABASE_URL`，将 `LLM_MAX_CALLS` 设为 `0`。将 Alembic 的 `DATABASE_URL` 指向同一专用库后执行 `python -m alembic upgrade head`、`python -m alembic check`。运行 `python -m pytest -q tests/test_world_events.py`，测试会在可回滚的事务中完成两次导入、API 写入和数据回读。

如需在独立环境查看页面，确认当前 `DATABASE_URL` 仍指向专用 `0009` 库，再执行 `python -m app.world_pilot`，随后按 README 启动前后端并打开“世界事件”。再次导入会回读同一批事件。代码升级依赖迁移 `0009`，本轮仅对专用库执行了该迁移。

打开《芯片法》事件并选择生效变化，创建“发生”的假设分支，随后改为“不发生”。应看到一条路径失效、一条重新计算、一条保持。创建命题时选择两条路径共同支撑的关系，用欧盟委员会为验证方，设置从创建预测后的下一个 UTC 自然日起计 90 天的观察窗，阈值为 1 项，并限定项目公告明确援引法规 2023/1781。基线和假设各自可保存快照。专用库测试使用的是历史输入和新创建的验证命题，未执行历史回放。

## 统计边界

两条公告可核对事件和证据关系。科技政策试点缺少覆盖观察规则并具备公开时间的同口径样本，宏观试点的来源序列已记录为核验入口，尚未作为参考数据集接入。两个试点返回 `insufficient_evidence`、空概率，也没有可计算的预测评分。领域分类、政策逻辑和背景关系本身均不参与概率估计。
