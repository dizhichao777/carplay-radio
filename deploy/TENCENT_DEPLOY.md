# 行途新闻广播 · 腾讯云宝塔 `https://radio.fourior.com` 专属上线指南

已为你的专属域名 **`https://radio.fourior.com`** 与 **宝塔面板** 量身定制，彻底脱离 GitHub，国内 5G 满速直连，Linux 原生定时 100% 准点到秒！

---

## 第 1 步：把项目放到腾讯云 `/opt/carplay-radio`（不污染网站目录）

SSH 登录腾讯云（或用宝塔左侧「终端」）运行：

```bash
mkdir -p /opt/carplay-radio
git clone https://github.com/dizhichao777/carplay-radio.git /opt/carplay-radio
```
> 若拉 GitHub 慢，直接把本机 `e:\wechatgroup\carplay`（跳过 `.venv`、`output`）打包传到 `/opt/carplay-radio` 解压即可。

---

## 第 2 步：一键安装、测语音、写定时、生成首期并发布到站点（1 条命令）

```bash
cd /opt/carplay-radio
bash deploy/install_tencent.sh
```

脚本已默认对齐你的 `https://radio.fourior.com` 和宝塔目录 `/www/wwwroot/radio.fourior.com`（若你的宝塔站点目录不是这个，运行时会自动提示你输入或加 `--web-root 实际路径`）。

它会自动做完：
1. 用国内清华源在 `/opt/carplay-radio/.venv` 装齐依赖（零污染系统 Python）
2. 实测腾讯云直连微软「晓晓」免费语音通道
3. 写入 Linux 原生 `crontab`（**每天 06:00 早报 / 每周五 11:50 一小时周复盘 / 每周二四六 17:20 热点专题**，失败自动重试 3 次 + `flock` 并发锁）
4. 立刻生成今天第一期早报，自动同步到 `/www/wwwroot/radio.fourior.com/`（自动替换宝塔默认欢迎页，完好保留 `.user.ini` 与 SSL 续签目录 `.well-known/`）

跑完后直接刷新 `https://radio.fourior.com`，就能看到阳光晨曦版《行途新闻广播》试听台！

---

## 第 3 步：宝塔站点补 12 行 Nginx 播客优化规则（30 秒）

打开宝塔面板 → **网站** → **`radio.fourior.com`** → **设置** → **配置文件**，在 `server { ... }` 里贴入 [nginx_radio.conf](file:///e:/wechatgroup/carplay/deploy/nginx_radio.conf) 中的 14 行规则并保存（保证 `feed.rss` 返回标准 `application/rss+xml` 不被旧缓存、MP3 开启 `Accept-Ranges bytes` 章节秒跳）。

---

## 第 4 步：iPhone 17 换绑你的专属国内高速源（10 秒）

1. 打开 iPhone 17 **「播客」App**，取消关注之前的 `github.io` 源（避免重复）。
2. 用 iPhone Safari 打开 **`https://radio.fourior.com`**，直接点右上角橙色按钮 **「一键在 Apple 播客中订阅」**（或手动「通过 URL 关注节目」填入 `https://radio.fourior.com/feed.rss`）。
3. 打开「快捷指令」→「自动化」→「CarPlay 连接时」重新选中这个新的《行途新闻广播》，并在播客设置里开启「自动下载」。

---

## 常用维护命令

```bash
# 查看定时执行日志
tail -n 50 /opt/carplay-radio/logs/radio_$(date +%Y-%m).log

# 随时手动加更一期（早报 / 周复盘 / 指定主题专题）
bash /opt/carplay-radio/deploy/run_job.sh daily
bash /opt/carplay-radio/deploy/run_job.sh weekly
bash /opt/carplay-radio/deploy/run_job.sh special "人工智能"
```
