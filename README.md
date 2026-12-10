# FutureLens · 未来透镜

**Open-Source Global Multi-Domain Intelligence, 3D Causal Future-Direction Graph, Empirical Self-Calibration & Zero-Look-Ahead Event-Driven Quant Workbench.**

开源的全球多领域情报捕获、3D 概率递减因果推演、真实行情无未来数据事件回测与模拟实盘研究平台。

---

## 核心特性 (Key Features)

- **全球 26 路一手直连信源**：覆盖 **AI 与前沿科技、宏观与金融、国际与政策、能源与气候** 四大频道，自动去重、多源事件聚类、每日北京时间精选与中英双语翻译缓存。
- **3D 概率递减未来走向画布（`/predict`）**：多源证据收敛 → 历史前序事件串联 → 1/2/3 层连锁传导分支（严格乘法概率递减，绝不虚标 100%），支持自由拖拽、节点追问展开与多事件跨领域合流推演。
- **28 跨市场量化信号雷达与零未来数据回测（`/quant`）**：覆盖美股科技芯片、中概与港 A 股（`9988.HK` / `0700.HK` / `KWEB` / `ASHR` / `FXI`）、宏观债汇（`SPY` / `TLT` / `UUP`）及能源避险（`GLD` / `USO` / `XLE`），接入 Yahoo Finance 真实日线收盘价，严格按信号发布后首个交易日收盘价入场回测胜率、超额 Alpha、最大回撤，并提供前瞻模拟持仓账本与 CSV 导出。
- **3–4 天准确度自检与模型自进化闭环（`/forecasts`）**：每次推演自动留档，定期对照后续真实新闻与资产行情核验，自动计算贝叶斯平滑校准系数回流 3D 概率，并将已验证教训注入后续推演上下文。
- **AI Agent 原生可读（`/llms.txt` & `/api/v1/agent/feed`）**：内置标准 `llms.txt` 导航与低 Token 结构化 JSON 摘要接口，方便 Claude / Gemini / Cursor 或外部量化脚本直接读取全球情报与多空信号。
- **隐私优先的访客 BYOK 架构**：公开部署默认 `LLM_PROVIDER=disabled`，不暴露托管方任何 API Key；每位访客仅在自己浏览器本地填入 OpenAI 兼容 API Key（支持 DeepSeek、Gemini、GPT、Qwen、Kimi、GLM、OpenRouter 与本机 Ollama）。

---

## 技术栈 (Tech Stack)

- **Frontend**: Next.js 16 (App Router, Standalone) · React 19 · TypeScript · Tailwind CSS 4 · Vitest
- **Backend**: Python 3.12+ · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · Pytest
- **Database**: PostgreSQL 16–18 (本地或免费云端 Neon / Supabase)

---

## 0 元永久云端部署（推荐：Hugging Face Spaces + Neon）

电脑关机后也能 24 小时免费在线、自带固定 HTTPS 网址与 `/llms.txt`：
详见完整三步指南：[docs/DEPLOY_HF_NEON.md](docs/DEPLOY_HF_NEON.md)（使用根目录 [Dockerfile.hf](Dockerfile.hf) 与 [scripts/hf-entrypoint.sh](scripts/hf-entrypoint.sh)）。

---

## 本地一键开发与运行

### 方式 1：Docker Compose（推荐）
```bash
cp .env.example .env
# 在 .env 中设置 POSTGRES_PASSWORD；LLM_PROVIDER 保持 disabled 即可在页面左下角按需填入自己的 Key
docker compose up -d --build
```
访问：`http://127.0.0.1:3000`

### 方式 2：Windows 本机开发脚本
```powershell
# 启动 PostgreSQL + FastAPI (:8000) + Next.js (:3000)
.\scripts\dev-up.ps1

# 仅以严格访客 BYOK 模式临时生成公网穿透链接（绝不加载本机 .env 中的 LLM Key）
.\scripts\share-public-byok.ps1

# 运行全部前后端自动化测试
.\scripts\test-all.ps1
```

---

## AI Agent 与量化脚本直接接入

任何外部 AI 工具或 Python 量化脚本都可以直接调用以下只读接口（公开模式下免鉴权）：

| 用途 | 接口路径 |
| :--- | :--- |
| AI Agent 自动发现与实时摘要 (Markdown) | `GET /llms.txt` |
| 低 Token 结构化情报与信号摘要 (JSON) | `GET /api/v1/agent/feed?limit=15&domain=all` |
| 今日决策驾驶舱总览 | `GET /api/v1/brief/today` |
| 当日精选全球动态 | `GET /api/v1/feed/curated?domain=all&limit=20` |
| 28 资产多空信号雷达 | `GET /api/v1/quant/radar?days=30&market=all` |
| 原始事件-资产信号流 | `GET /api/v1/quant/signals?days=30&limit=80` |
| 无未来数据策略回测 | `POST /api/v1/quant/backtest` |
| 概率自校准诊断 | `GET /api/v1/quant/calibration` |
| OpenAPI 完整规范 | `GET /openapi.json` |

如需通过 API 触发新的 AI 推演或翻译，请在请求头中携带你自己的 OpenAI 兼容凭证：
- `X-LLM-Base-URL`（例如 `https://api.deepseek.com/v1`）
- `X-LLM-API-Key`（你自己的 API Key）
- `X-LLM-Model`（例如 `deepseek-flash`）

---

## 免责声明

本项目所有事件推演、概率估计、历史回测与模拟持仓数据均仅用于信息整理与量化研究验证，不构成任何投资建议。
