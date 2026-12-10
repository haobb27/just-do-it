# FutureLens 0 元永久在线部署指南（Hugging Face Spaces + Neon）

本方案全程 **\$0 / 月**，你的电脑关机后网站依然 **24 小时可访问**（Hugging Face Spaces 免费 Docker 实例提供 **2 核 16GB 内存**，48 小时无访问才休眠），并且默认处于 **严格访客 BYOK 模式（`LLM_PROVIDER=disabled`）**，绝不消耗或暴露你的个人 API Key。

---

## 第一步：创建永久免费 PostgreSQL 数据库（Neon）

1. 打开 [https://neon.tech](https://neon.tech) 用 GitHub 登录，免费新建一个 Project（例如 `futurelens`）。
2. 在 Dashboard 复制 **Connection string**（形如 `postgresql://neondb_owner:xxxx@ep-xxxx.us-east-2.aws.neon.tech/neondb?sslmode=require`）。
   - 不需要手动改前缀，`scripts/hf-entrypoint.sh` 会在启动时自动把 `postgresql://` 转为 `postgresql+psycopg://`。

---

## 第二步：将本项目推送到 GitHub（开源仓库）

1. 在 GitHub 新建一个公开仓库（例如 `futurelens`）。
2. 在本机执行推送（仓库 `.gitignore` 已自动排除 `.env`、`.env.*`、`.local/` 与所有日志，绝不会上传你的密钥）：

```powershell
git remote add origin https://github.com/<你的用户名>/futurelens.git
git push -u origin main
```

---

## 第三步：部署到 Hugging Face Spaces（免费 Docker）

1. 打开 [https://huggingface.co/new-space](https://huggingface.co/new-space)：
   - **Space name**：`futurelens`
   - **SDK**：选择 **Docker** → **Blank**
   - **Hardware**：保持默认 **CPU basic · 2 vCPU · 16 GB · FREE**
   - 点击 **Create Space**。
2. 在新 Space 的 **Settings → Variables and secrets → New secret** 中添加仅需的 1 个密钥：
   - Name: `DATABASE_URL`
   - Value: 粘贴第一步复制的 Neon 连接串
3. 将仓库代码推到 Hugging Face Space（或在 Space 根目录放置本仓库的 `Dockerfile.hf` 重命名为 `Dockerfile`，并在 Space 的 `README.md` 顶部加上 HF 元信息）：

```yaml
---
title: FutureLens
emoji: 🔭
colorFrom: gray
colorTo: indigo
sdk: docker
app_port: 7860
---
```

```powershell
# 方式 1：直接把当前仓库推到你的 HF Space（先把 Dockerfile.hf 复制为 Dockerfile）
Copy-Item Dockerfile.hf Dockerfile -Force
git add Dockerfile
git commit -m "chore: enable Hugging Face Spaces root Dockerfile"
git remote add hf https://huggingface.co/spaces/<你的HF用户名>/futurelens
git push hf main
```

等待约 2–4 分钟自动构建完成后，你的永久免费公网网址就会上线：
- Space 页面：`https://huggingface.co/spaces/<你的HF用户名>/futurelens`
- 直连全屏网址：`https://<你的HF用户名>-futurelens.hf.space`
- AI Agent 自动发现入口：`https://<你的HF用户名>-futurelens.hf.space/llms.txt`

---

## 安全确认清单（已内置于 `Dockerfile.hf`）
- `LLM_PROVIDER=disabled`、`LLM_API_KEY=""`：服务端不配置任何默认模型密钥。
- `FUTURELENS_BYOK_ONLY=1`：禁用服务端本地托管密钥写入，每位访客仅在自己浏览器 `localStorage` 中填写自己的 API Key。
- `FUTURELENS_PUBLIC_OPEN=1` + `FUTURELENS_ALLOW_HF_IFRAME=1`：允许公开直连访问与 Hugging Face Space 内嵌展示，同时保留同源 CSRF 校验。
- 首次启动自动运行 `alembic upgrade head` 建表并 `python -m app.seed` 初始化 26 路全球直连 RSS 信源，随后每 30 分钟自动同步最新全球新闻。
