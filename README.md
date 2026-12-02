# 行途新闻广播 · 私人 CarPlay 新闻电台（晓晓温润女主播版）

专为 **iPhone 17 + 丰田荣放 CarPlay** 打造的永久免费私人定制新闻广播系统，由免费神经女主播 **晓晓（温润沉稳调校）** 全自动播报，无广告、无杂讯、支持章节跳转与上车自动开播。

## 全自动节目排期（均为北京时间 · 含多重错峰兜底与幂等防重）

| 节目体裁 | 云端工作流 | 多重自动触发窗口（跑通一次后其余 4 秒跳过） | 目标时长 |
| --- | --- | --- | --- |
| `daily` 每日新闻早报 | `Daily Morning Radio` | **每天 05:07 / 05:41 / 06:19 / 06:53 / 07:27 / 09:11** | 约 15 分钟 |
| `weekly` 每周深度复盘 | `Weekly Friday Roundup` | **每周五 11:13 / 11:47 / 12:21 / 13:17** | 约 1 小时 |
| `special` 热点专题报道 | `Special Topic Report` | **每周二/四/六 17:13 / 17:49 / 18:23 / 19:19** | 约 10–15 分钟 |

## 永久免费上线到 iPhone 17 & 荣放 CarPlay（只需 3 步）

### 第 1 步：把项目推到 GitHub（1 分钟）
1. 登录 GitHub，点击右上角 **+** → **New repository**，仓库名填 `carplay-radio`（保持 **Public**，这样 GitHub Pages 永久免费且 Apple 播客能直接访问），不要勾选 README，点 **Create repository**。
2. 在本目录打开 PowerShell 运行：
   ```powershell
   .\setup_github.ps1 -RepoUrl "https://github.com/dizhichao777/carplay-radio.git"
   ```

### 第 2 步：在 GitHub 开启免费自动播客托管（1 分钟）
1. 进入你的仓库页面 → 点顶部 **Actions** → 选中左侧 **Build & Publish CarPlay Radio** → 点右侧 **Run workflow** 立即跑一次首期云端发布（约 2 分钟完成，自动生成 `gh-pages` 分支）。
2. 点顶部 **Settings** → 左侧 **Pages** → **Branch** 选择 `gh-pages`（目录 `/ (root)`）→ 点 **Save**。
3. 稍等 1 分钟，你的专属永久 HTTPS 播客订阅地址即生效：
   ```
   https://dizhichao777.github.io/carplay-radio/feed.rss
   ```
   （也可以直接用 iPhone Safari 打开 `https://dizhichao777.github.io/carplay-radio/`，点击页面右上角金色按钮 **「一键在 Apple 播客中订阅」**。）

### 第 3 步：iPhone 17 订阅 + 连接丰田荣放自动开播（1 分钟）
1. **订阅播客**：打开 iPhone 17 自带 **「播客」App** → 底部 **资料库** → 右上角 **「…」** → **通过 URL 关注节目** → 粘贴上面的 `feed.rss` 地址 → 点 **关注**。
   - 若国行 iPhone 提示“找不到服务器或者提要”，请先检查：**设置 → App → 播客 → 无线数据** 是否开启为「无线局域网与蜂窝数据」；若开有代理工具，添加时可临时切全局模式，或使用免费支持 CarPlay 的 **Overcast / Pocket Casts** 添加同一链接。
   - 建议顺手在节目右上角「…」→「设置」中确认开启**自动下载**，这样每天早上出门连 Wi-Fi 时已自动缓存好最新一期，地库没信号也能秒播！
2. **设置上车自动开播（零手动操作）**：
   - 打开 iPhone 自带 **「快捷指令」App** → 底部 **自动化** → 右上角 **+** → 选择 **CarPlay 车载** → 选择 **连接时** + **立即运行**（关闭“运行时通知”更安静）→ 点 **下一步** → 搜索并添加操作 **「播放播客」** → 选择 **《行途新闻广播》** → 完成！
3. 此后每天坐进丰田荣放、连上 CarPlay，无需掏手机，自动响起晓晓温润的新闻早报，车机屏幕显示完整新闻章节！

---

## 本地调试与常用命令

```powershell
# 启动本地与局域网试听台（支持 HTTP Range 章节瞬时跳转）
.\.venv\Scripts\python -u main.py serve --port 8765

# 手动跑一期每日早报 / 每周深度复盘 / 热点专题
.\.venv\Scripts\python -u main.py generate --type daily
.\.venv\Scripts\python -u main.py generate --type weekly
.\.venv\Scripts\python -u main.py generate --type special --topic "人工智能"
```

> **可选进阶**：目前全流程 100% 免费零 API 费用运行。如果以后想让播音稿更有“真人总编深度改写点评”的文采，只需在 [config.yaml](file:///e:/wechatgroup/carplay/config.yaml) 将 `llm.enabled` 改为 `true`，并在 GitHub 仓库 Settings → Secrets 中添加一个 `RADIO_LLM_API_KEY`（兼容 DeepSeek / 智谱 / 通义千问 / Gemini / OpenAI）即可无缝升级。
