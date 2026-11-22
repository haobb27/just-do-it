# FutureLens Codex 接管状态

2026-11-22 · 第一轮 · M1 事件分析离线验收

## 接管基线

当前目录为 `F:/work/qoder-fight/future`。交接前的源码基线为 `bb97155`，只跟踪源码、锁文件、测试、文档和配置模板。两份交接文档实查位于 Windows 下载目录。

| 项目 | 实查结果 |
| --- | --- |
| 环境 | 项目 Python 3.12.11、Node.js 24.21.0、PostgreSQL 18.7。前后端依赖锁文件均存在。 |
| 主库 | `futurelens`，`127.0.0.1:55432`，Alembic `0002`。30 条抓取资讯、1 条自编资讯、1 个自编事件。 |
| 历史审计 | 2 条，1 条成功、1 条失败。进程配置按项目环境解析时，本地调用上限为 0，保留 Qoder SDK 和 OpenAI-compatible 适配器。 |
| 现有服务 | `/health`、资讯列表、演示事件及分析 API、前端首页与分析 HTML 均实测 HTTP 200。现有 8000 服务仍返回旧版状态字段。 |
| 来源 | 主库最后状态为 OpenAI News 成功、Hugging Face Blog 失败，本轮只读。 |
| 后续引擎 | 已有影响关系表和分析页条目，尚无专门的关系查询与推演业务。假设和预测表存在，记录数均为 0。 |

## 本轮修改

- `backend/app/evidence.py`、`services/analysis.py` 共用官方声明的引文校验。声明必须与完整、可定位的已选引文逐字对应，事件变化的引文还须来自其引用索引。无支持则返回 `ANALYSIS_UNGROUNDED_EVIDENCE`，保留脱敏审计并取消业务入库。
- `backend/app/adapters/llm.py` 更新提示词约束与版本。`api.py`、`schemas.py` 向状态响应添加 `llm.zero_call_limit`，便于区分凭据齐备和本地禁止发起新调用。
- `frontend/components/news-dashboard.tsx`、`frontend/lib/types.ts` 根据零限额关闭新分析按钮，既有事件和演示入口仍可用。
- 后端回归文件为 `backend/tests/conftest.py`、`test_analysis.py`、`test_api.py`、`test_evidence.py`、`test_model_calls.py`，覆盖证据误用、失败审计和零限额。分析替身使用 `.invalid` 保留域名。
- `frontend/tests/dashboard.test.tsx` 覆盖按钮禁用与已保存事件入口。`README.md` 登记本轮交接记录。

## 验收及边界

- 指定 `futurelens_test`，将真实模型环境覆盖为 disabled 并清空测试进程的模型凭据，运行 `python -m pytest -q` 等效全量命令，**490 通过、0 跳过**。需要覆盖正式模型适配路径的测试以固定输出和 MockTransport 运行。Ruff 检查通过。
- Vitest **190 通过**，`tsc --noEmit --incremental false` 通过。
- FastAPI 测试从分析 POST 写入 PostgreSQL 测试库，经事件与分析 GET 回读。Chrome 加载现有 Next.js 页面，用浏览器拦截返回这批 API 响应，验证事件跳转、证据原句/原链接/锚点、未核验标识及零限额。375 和 1280 像素宽度无横向溢出，页面外部请求与 JavaScript 错误为 0。
- 对比验收前后主库和测试库各表行数据的 SHA-256 及配置文件摘要，结果相同。未运行迁移、真实 RSS 刷新及真实模型，模型费用为 0。现有后端进程需在获准重启后复验新增字段。
- 脱敏记录路径为 `.artifacts/codex-m1-20261122-verified/`，包含 `backend-tests.xml`、`data-preservation.json`、`analysis-test-fixture.json` 和 `browser-acceptance.json`。

## 后续任务

1. M2：从现有已保存事件读取影响关系，补齐变化起点、证据和不确定性，用简单列表呈现。
2. M3：允许选择事件变化创建持久化假设分支，比较基线与覆写值，明确规则可推导的范围。
3. M4：记录可判定命题、观察期限和判定依据，接入结果回收。证据不足时保留空概率，已有概率才计 Brier 分数。
4. M5：整体验收本地启动与迁移，整理数据源授权及交付边界。真实模型仍需独立配置和授权。
