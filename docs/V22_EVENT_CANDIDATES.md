# FutureLens V2.2 候选关联

结构化事件保存完主体、证据和影响路径后，在入库事务中自动查找已有事件。世界事件详情可用“发现相关事件”重扫。扫描范围为已支持领域中与当前事件同属真实或演示的已保存事件。数据库按双端和类型去重，换一端重扫也会回读原候选。时间信息按公布日期计算，缺日期时保留未知。

## 发现与审核

- 同一主体 ID、同名同类主体、固定中英文主题词表、原文可见 URL 交叉引用和同名影响对象都是线索。时间距离用于辅助判断，孤立的时间接近不产生候选。
- 同一主体须在两端引文中可定位，才能提议共享主体。有明确日期、证据及同一主体或交叉引用时，180 天内可提议先后关系。同日、缺日期或超过窗口时仍可供人工查看。已有指向目标事件的影响路径可以提供影响推断线索，接受前仍需经过 V2.1 的路径起点和方向校验。
- 只有待审核且通过 V2.1 正式校验的候选可接受。词语相似、同名影响对象和时间接近本身不足以进入正式关系图。结论与审核说明按次保存，审批竞争时用期望审核次数检测过期操作。已接受、已拒绝的结果保留，重扫不会覆写。审核人是填写的本地标签。
- 候选表保存发现时的证据快照、规则版本和审核历史。M3/M4 继续读取正式关系。旧事件、旧分支和历史预测无需回填。

## 接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/events/{event_id}/link-candidates` | 查询任一端的候选，支持 `limit`、`offset` |
| POST | `/api/v1/events/{event_id}/link-candidates/discover` | 手动执行同一规则 |
| POST | `/api/v1/events/{event_id}/link-candidates/{candidate_id}/review` | 提交 `decision`、`reviewer`、`note`、`expected_reviews` |

`0012` 只新增 `event_link_candidates` 表及索引，保持事件和快照格式。测试可指向专用 PostgreSQL 库运行 `python -m alembic upgrade head`、`python -m alembic check` 和 `python -m pytest -q tests/test_event_candidates.py`。两条真实官方案例沿用 V2.1 的[芯片法公告](https://digital-strategy.ec.europa.eu/en/news/digital-sovereignty-european-chips-act-enters-force)和[联合事业公告](https://digital-strategy.ec.europa.eu/en/news/commission-launches-chips-joint-undertaking-under-european-chips-act)。测试文件中的合成记录标为演示，链接为保留测试域。
