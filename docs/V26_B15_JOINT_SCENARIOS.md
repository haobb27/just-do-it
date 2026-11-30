# B1.5 阶段二 · 多条件分支接口

接口前缀为 `/api/v1`。本阶段沿用迁移 0019。一个活动条件占用一行 scenario_variables，其主键就是 condition_id。新行使用 UUID 作为内部变量名以满足原有唯一约束。每次成功保存都把完整条件数组、冻结基线及原有指纹、证据、结果和规则版本写入 scenario_versions。

## 创建、替换与回读

| 方法和路径 | 用途 |
|---|---|
| POST /events/{event_id}/scenarios | 提交 name 与非空 conditions，一次创建并求值 |
| PATCH /events/{event_id}/scenarios/{id} | 提交 name、expected_revision、完整 conditions。省略已存在的项即从当前组合移除，历史版本仍可读 |
| GET /events/{event_id}/scenarios | 每个活动分支一条摘要，包括 condition_count、revision |
| GET /events/{event_id}/scenarios/{id} | 读取当前条件、基线图、每条路径的处置和证据 |
| GET /scenarios/{id}/versions 或 /versions/{revision} | 读取保存的版本目录或不可变原始快照，支持归档分支 |
| GET /events/{event_id}/scenarios/compare | 参数为 left_id、left_revision、right_id、right_revision，均必填。只比较属于此事件的已保存版本 |

下面是英国算力支持及数据中心挑战档案的**反事实输入示例**。

```json
{
  "name": "若没有算力支持，且数据中心挑战改期",
  "conditions": [
    {"change_id": "1185c28e-eaf9-494a-bfdc-952ed281f3dc", "condition": {"kind": "occurrence", "occurs": false}},
    {"change_id": "a60ddc1f-e1b6-42f4-bd84-82ebbbd8dd95", "condition": {"kind": "timing", "effective_on": "2027-01-01"}}
  ]
}
```

新增项省略 condition_id。编辑已有项时带回其 ID，可更换类型、目标或值。同一变化和同一类型未提供 ID 时，服务端复用本分支匹配项。UI 回传 change_id、condition 和已有项的 condition_id；original_condition 是只读返回字段。发生与指定日期可并存；未发生与指定日期、同类型不同值、完全重复的条件均返回 422。日期使用真实有效的 YYYY-MM-DD，历史反事实允许过去日期。空组合、缺字段、其他分支的条件 ID、基线外的变化均被拒绝。过期版本返回 409，客户端应先重新读取。

单条件调用继续接受原有字段以及 revision 别名。多条件详情的单项投影 change_id、condition、original_condition 为 null；读取 conditions 数组。旧单条件 PATCH 无法覆盖多条件分支。已有单条件表单仅编辑单条件分支。

## 联合计算与比较

规则版本为 `scenario-path-eligibility-v2`。本次组合的全部条件先在同一冻结图上汇总，再按父节点先于子节点的次序遍历。每个节点只产生一条结果。affected_change_ids 记录能追溯的改动起点；通过 impact_id 在 baseline.graph.impacts 中读取终点、原始说明及来源。变更日期但缺传播时延、共同引用不足以说明依赖、或组合的残余支撑是否充分无法判断时，会显示依据不足。removed 指该情景中已保存路径的支撑全部关闭。结果不推算现实概率或百分比。

比较响应给出两个 version_id、条件、跨事件关联及按 impact_id 对齐的左右路径行，缺侧为 null。通过 same_baseline、same_rules、comparable 判断能否归因于条件差异。不同基线或规则版本仍可并排阅读，但不能直接归因于组合。历史 v1 使用保存的结果；不会补算为 v2。多条件进入 M4 时冻结完整条件，沿用现有审核、情景模拟和评分规则。

## 离线真实档案回归

在 GPT 独立研发库运行 scripts/audit_joint_scenarios.py（Python 模块搜索路径包含 backend）。脚本以 PostgreSQL 只读事务读取三个已有事件，输出原始变化、证据、假设输入及逐路径结果，并验证交换条件顺序不改变输出。这些结果只验证规则，不衡量真实世界预测准确率。
