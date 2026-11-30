# B1.5 阶段一 · 假设分支版本历史

迁移 0019 为 M3 增加独立的 `scenario_versions` 表。现有单条件表单与 API 继续使用当前分支；新历史接口只读取指定分支已保存的版本，归档后也可以回读。

## API

以下路径相对于 `/api/v1`。

| 方法与路径 | 输入／返回 |
|---|---|
| `GET /scenarios/{scenario_id}/versions` | 按 revision 降序列出版本 ID、分支 ID、版本号、分支名、分支状态、基线指纹、规则版本、快照来源和记录时间。 |
| `GET /scenarios/{scenario_id}/versions/{revision}` | 在上述字段之外返回当版的条件、基线、推演结果和证据。分支或版本不存在返回 404。 |
| `PATCH /events/{event_id}/scenarios/{scenario_id}` | 继续提交 name、condition 和读取时的版本号。新客户端使用 expected_revision，已有客户端可继续使用 revision。版本过期返回 409，重新读取并核对后再提交。 |

## 保存语义

- `version_id` 是每个快照独立的 UUID，数据库保证 `(scenario_id, revision)` 唯一。创建、编辑和归档分别追加 `created`、`edited`、`archived` 快照。当前分支、变量和历史快照共用原有请求事务。数据库会在提交时检查新的分支版本是否有对应快照。
- `conditions_snapshot` 是数组，每项保存变化 ID、变量名、原值、假设值和单位。本阶段写入一个条件。后续多条件引擎可以扩展数组并登记新的 rules_version；旧版本始终按保存时的 JSON 回读。
- `baseline_snapshot` 与 `baseline_fingerprint` 来自该分支冻结的现实基线；`evidence_snapshot` 来自这份基线内的证据；`result_snapshot` 和 `rules_version` 来自保存的推演结果。历史读取无需模型、最新 M2 裁决或重新执行规则。
- 已有分支只登记迁移当时留存的一版，标记 `migration`，created_at 是拍摄快照的时间。缺失的原始字段保持空值；旧数据没有 revision 时，以 0 作为迁移快照的读取编号。修订号有缺口时不补写。历史统计应把迁移快照和用户实际保存行为分开。

## 数据保护与回退

PostgreSQL 拒绝直接更新、删除或清空历史表。分支归档保留全部记录。0019 的降级只允许在历史表为空时执行；有历史时会中止。需要恢复 0018 时，将升级前备份恢复到**独立副本**，先核对表指纹和服务版本。只回退应用代码时，旧版 M3 写入不生成配套快照，会被数据库的提交检查拦截。

本阶段沿用现有服务访问控制。版本查询以分支 ID 与版本号共同定位；版本功能没有引入用户所有权模型。M2 审核、M4 预测快照和 Brier 评分沿用原有实现。
