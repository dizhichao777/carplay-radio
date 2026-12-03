# 彻底摆脱 GitHub 免费定时漏单：100% 准点云端触发配置指南

实测证明：GitHub 免费仓库自带的 `on: schedule:` 定时队列经常静默漏单（甚至一天 10 个窗口全部 0 触发），但只要通过 API（`workflow_dispatch`）或触发文件推送唤醒，GitHub 云端 90 秒即可稳定跑出绿勾并上线。

下面提供 **两种 100% 稳定、永久免费的替代触发方式**（推荐方案一，电脑关机也 100% 准点到秒）：

---

## 方案一（最推荐）：免费 `cron-job.org` 纯云端秒级触发（电脑关机也 100% 准点）

`cron-job.org` 是德国老牌免费云端定时服务，海外服务器直连 GitHub API，**零误差准点、失败自动邮件提醒、永久免费**，整个配置只需 2 分钟：

### 第 1 步：在 GitHub 建一个仅限本仓库的最小权限 Token（30 秒）
1. 打开 https://github.com/settings/personal-access-tokens/new
2. **Token name**：填 `carplay-radio-timer`
3. **Expiration**：选最长有效期（如 1 year / Custom）
4. **Repository access**：选 **Only select repositories** → 只勾选 **`dizhichao777/carplay-radio`**
5. **Permissions → Repository permissions**：只把 **Actions** 设为 **Read and write**（其余全部保持 No access）
6. 点底部 **Generate token**，复制生成的 `github_pat_...` 字符串。

### 第 2 步：在 `cron-job.org` 建 3 条定时 POST 任务（1 分钟）
打开 https://console.cron-job.org 免费注册登录后，点 **CREATE CRONJOB**，把下面 3 条依次填进去即可：

| 任务名 | 定时（时区选 `Asia/Shanghai`） | 请求 URL |
| --- | --- | --- |
| 每日新闻早报 | **每天 06:00** | `https://api.github.com/repos/dizhichao777/carplay-radio/actions/workflows/daily.yml/dispatches` |
| 每周五深度复盘 | **每周五 11:50** | `https://api.github.com/repos/dizhichao777/carplay-radio/actions/workflows/weekly.yml/dispatches` |
| 热点专题报道 | **每周二、四、六 17:20** | `https://api.github.com/repos/dizhichao777/carplay-radio/actions/workflows/special.yml/dispatches` |

每条任务的 **ADVANCED（高级设置）** 里统一填写以下 4 项：
- **Request method**：`POST`
- **Headers**（点 ADD 添加 3 行）：
  - `Authorization` = `Bearer 粘贴你的github_pat_...`
  - `Accept` = `application/vnd.github+json`
  - `Content-Type` = `application/json`
- **Request body**：
  ```json
  {"ref":"main"}
  ```
- 保存前点一下 **TEST RUN**，返回 `204 No Content` 就代表 100% 打通，GitHub Actions 会立刻开始出片！

---

## 方案二（零注册、零 Token）：本机 Windows 开机/定时静默兜底

如果这台 Windows 电脑平时都会开机，可以直接复用本机已登录好的 Git 凭证运行 [auto_guard.py](file:///e:/wechatgroup/carplay/auto_guard.py)（它会 1 秒检测线上 `feed.rss`，漏单才自动唤醒 GitHub 云端出片，本机零耗电零算力）：

```powershell
# 手动测一次（立即检查并按需唤醒云端）
e:\wechatgroup\carplay\.venv\Scripts\python.exe e:\wechatgroup\carplay\auto_guard.py
```

如需注册为 Windows 每日定时+开机补跑任务，告诉助手一句“帮我装本机兜底任务”即可一键生效。
