# FutureLens 0 元永久在线部署指南（Vercel + Render + Neon）

全程 **\$0 / 月**，你的电脑关机后网站依然在线：
- **数据库（Neon）**：你已经建好了（刚才复制的 `DATABASE_URL` 直接用，不用重做）。
- **后端（Render 免费 Web Service）**：跑 FastAPI + 26 路全球 RSS 定时同步，严格锁定访客 BYOK 模式（不放你的 API Key）。
- **前端（Vercel 免费 Hobby）**：原生托管 Next.js 16，全球 CDN 极速访问。

---

## 第一步：把代码推到你的 GitHub 仓库

在 GitHub 新建一个公开仓库（例如 `futurelens`），在 `F:\work\futurelens` 目录执行：

```powershell
git remote add origin https://github.com/<你的GitHub用户名>/futurelens.git
git push -u origin main
```

---

## 第二步：部署免费后端到 Render（约 2 分钟）

1. 打开 [https://dashboard.render.com](https://dashboard.render.com) 用 **GitHub 登录**。
2. 点击 **New +** → **Blueprint**（或者 **Web Service**），选择你刚刚推送的 GitHub 仓库 `futurelens`。
   - Render 会自动识别根目录的 [`render.yaml`](../render.yaml)，保持 **Free** 免费套餐即可。
3. 在提示输入 `DATABASE_URL` 时，粘贴你刚才在 Neon 复制的那条 **不带 `-pooler`、不带双引号** 的连接串。
   - 如果是 `postgresql://neondb_owner:...`，请把开头的 `postgresql://` 改成 `postgresql+psycopg://`（例如 `postgresql+psycopg://neondb_owner:...`）。
4. 点 **Apply / Deploy**，等待约 2–3 分钟变成 **Live** 后，复制顶部的后端网址（例如 `https://futurelens-api.onrender.com`）。

---

## 第三步：部署免费前端到 Vercel（约 1 分钟）

1. 打开 [https://vercel.com/new](https://vercel.com/new) 用 **GitHub 登录**，导入同一个 `futurelens` 仓库。
2. 展开配置项：
   - **Root Directory**：点 Edit 改成 **`frontend`**（非常关键！）。
   - **Environment Variables** 添加以下几项：
     - `BACKEND_URL` = 粘贴第二步拿到的 Render 网址（例如 `https://futurelens-api.onrender.com`）
     - `FUTURELENS_PUBLIC_OPEN` = `1`
3. 点 **Deploy**，约 1 分钟后就会生成你的永久免费公网网址（例如 `https://futurelens-xxx.vercel.app`）！

> **提示**：Render 免费版 15 分钟无请求会休眠，下次有人打开首屏若等待约 20–30 秒属于正常冷启动唤醒，刷新一下即可；如果希望 24 小时不休眠，可以用免费监控工具（如 UptimeRobot）每 10 分钟请求一次 `https://你的Render域名/health`。
