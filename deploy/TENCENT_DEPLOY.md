# 腾讯云 Linux 服务器独立部署指南（彻底脱离 GitHub，3 分钟搞定）

部署到你自己的国内腾讯云服务器后：
- **100% 准点永不漏单**：使用 Linux 原生 `crontab` 定时（每天 **06:00** 早报、每周五 **11:50** 一小时深度复盘、每周二/四/六 **17:20** 热点专题），内置失败自动重试 3 次 + 并发锁 + 完整日志。
- **全国 5G 满速直连**：走你自己的国内备案域名 HTTPS，iPhone 17 不用开代理，荣放跑高速、进地库缓存飞快。

---

## 第 1 步：把项目放到腾讯云服务器（选一种最顺手的）

### 方式 1（推荐）：直接在服务器拉取代码
```bash
sudo mkdir -p /opt/carplay-radio && sudo chown -R "$USER":"$USER" /opt/carplay-radio
git clone https://github.com/dizhichao777/carplay-radio.git /opt/carplay-radio
```
> 如果国内机房拉 GitHub 慢，直接把本机 `e:\wechatgroup\carplay` 文件夹（**跳过 `.venv/` 和 `output/`**，总共不到 1MB）通过宝塔/1Panel 文件管理或 SCP 传到 `/opt/carplay-radio` 即可！

---

## 第 2 步：运行一键安装与定时配置脚本（约 1 分钟）

把下面的地址换成你的真实 HTTPS 域名（独立二级域名或子路径都可以）：

```bash
cd /opt/carplay-radio
bash deploy/install_tencent.sh --base-url "https://你的域名/radio"
```

脚本会自动完成全部 6 件事：
1. 创建 `.venv` 虚拟环境，通过国内清华 PyPI 镜像秒装全部依赖（含内置 FFmpeg，无需系统编译）
2. 自动把你的 HTTPS 地址写入 `config.yaml`
3. 实测服务器直连微软「晓晓」语音通道是否畅通
4. 写入 Linux 原生 `crontab`（每天 06:00 / 周五 11:50 / 二四六 17:20，均为北京时间）
5. 立刻生成第一期正式节目到 `/opt/carplay-radio/output/`

---

## 第 3 步：在 Nginx / 宝塔 / 1Panel 暴露静态目录（30 秒）

- **子路径挂在已有网站下（如 `https://你的域名/radio/`）**：打开宝塔/1Panel 该站点的 Nginx 配置文件，把 `deploy/nginx_radio.conf` 中的 `location ^~ /radio/ { ... }` 整段粘贴进去、重载 Nginx。
- **独立二级域名（如 `https://radio.你的域名`）**：在宝塔/1Panel 新建站点、申请免费 SSL、将网站根目录指向 `/opt/carplay-radio/output`，再贴入 `deploy/nginx_radio.conf` 底部那两小段规则即可。

---

## 第 4 步：iPhone 17 换绑国内高速订阅源（10 秒）

1. 先用手机 Safari 打开 `https://你的域名/radio/`，确认看到阳光封面试听台并可秒跳章节。
2. 打开 iPhone 17 **「播客」App**，取消关注之前的 `github.io` 源（避免重复），重新「通过 URL 关注节目」填入：
   `https://你的域名/radio/feed.rss`
3. 快捷指令里「连接 CarPlay 时播放播客」重新选中这个新的《行途新闻广播》即可！

---

## 日常运维常用命令

```bash
# 查看每次定时运行日志（看准点出片记录）
tail -n 50 /opt/carplay-radio/logs/radio_$(date +%Y-%m).log

# 随时手动补跑一期早报 / 周复盘 / 指定主题专题
bash /opt/carplay-radio/deploy/run_job.sh daily
bash /opt/carplay-radio/deploy/run_job.sh weekly
bash /opt/carplay-radio/deploy/run_job.sh special "新能源汽车"

# 检查 Linux 定时任务是否就位
crontab -l | grep carplay-radio
```
