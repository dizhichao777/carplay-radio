#!/usr/bin/env bash
# 行途新闻广播 · 腾讯云宝塔面板一键安装脚本（已为 https://radio.fourior.com 专属定制）
# 用法（默认直接开箱即用，无需传参）：
#   bash deploy/install_tencent.sh
# 如需自定义目录或域名：
#   bash deploy/install_tencent.sh --base-url "https://radio.fourior.com" --web-root "/www/wwwroot/radio.fourior.com"

set -euo pipefail

BASE_URL="https://radio.fourior.com"
WEB_ROOT="/www/wwwroot/radio.fourior.com"
SKIP_FIRST_RUN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --base-url)
      BASE_URL="${2:-}"
      shift 2
      ;;
    --web-root)
      WEB_ROOT="${2:-}"
      shift 2
      ;;
    --skip-first-run)
      SKIP_FIRST_RUN="true"
      shift
      ;;
    *)
      echo "未知参数: $1"
      exit 1
      ;;
  esac
done

BASE_URL="${BASE_URL%/}"
WEB_ROOT="${WEB_ROOT%/}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

echo "============================================================"
echo "  行途新闻广播 · 腾讯云宝塔专属一键部署"
echo "  项目目录 : ${PROJECT_DIR}"
echo "  播客域名 : ${BASE_URL}"
echo "  宝塔目录 : ${WEB_ROOT}"
echo "============================================================"

if [ ! -d "${WEB_ROOT}" ]; then
  echo "[WARN] 未检测到默认宝塔站点目录 ${WEB_ROOT}，请确认宝塔中站点根目录路径。"
  read -r -p "请输入宝塔中 radio.fourior.com 的实际网站根目录路径: " WEB_ROOT
  WEB_ROOT="${WEB_ROOT%/}"
  if [ ! -d "${WEB_ROOT}" ]; then
    echo "[ERROR] 目录不存在: ${WEB_ROOT}"
    exit 1
  fi
fi

# 保存部署路径供 crontab 执行器读取
printf '%s\n' "${BASE_URL}" > "${PROJECT_DIR}/deploy/.base_url"
printf '%s\n' "${WEB_ROOT}" > "${PROJECT_DIR}/deploy/.web_root"

# 1. 查找 Python 3.10+（兼容系统 Python 与宝塔 Python 管理器）
PYTHON_SYS=""
for cand in python3.12 python3.11 python3.10 python3 /www/server/python_manager/versions/3.12*/bin/python3 /www/server/python_manager/versions/3.11*/bin/python3; do
  if [ -x "${cand}" ] || command -v "${cand}" >/dev/null 2>&1; then
    VER="$("${cand}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "0.0")"
    MAJOR="${VER%%.*}"
    MINOR="${VER##*.}"
    if [ "${MAJOR}" -ge 3 ] && [ "${MINOR}" -ge 10 ]; then
      PYTHON_SYS="${cand}"
      break
    fi
  fi
done

if [ -z "${PYTHON_SYS}" ]; then
  echo "[ERROR] 未检测到 Python 3.10+。请先在终端或宝塔软件商店安装 Python 3.11/3.12（Ubuntu 可执行: sudo apt update && sudo apt install -y python3 python3-venv python3-pip）"
  exit 1
fi
echo "[1/6] 使用 Python: ${PYTHON_SYS} ($("${PYTHON_SYS}" --version))"

# 2. 创建虚拟环境并走国内清华源安装依赖
echo "[2/6] 创建虚拟环境并安装音频/新闻依赖（清华 PyPI 镜像加速）..."
if [ ! -d ".venv" ]; then
  "${PYTHON_SYS}" -m venv .venv
fi
.venv/bin/pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple >/dev/null
.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 3. 写入 base_url 到 config.yaml
echo "[3/6] 同步 config.yaml 中的域名为 ${BASE_URL} ..."
.venv/bin/python - "${BASE_URL}" <<'PY'
import sys, re
from pathlib import Path
base_url = sys.argv[1]
p = Path("config.yaml")
txt = p.read_text(encoding="utf-8")
new_txt, n = re.subn(r'(^\s*base_url:\s*)"[^"]*"', rf'\1"{base_url}"', txt, count=1, flags=re.M)
if n == 0:
    raise SystemExit("未在 config.yaml 找到 base_url 配置项")
p.write_text(new_txt, encoding="utf-8")
PY

# 4. 实测腾讯云直连微软「晓晓」语音通道
echo "[4/6] 检测腾讯云服务器直连「晓晓」免费语音（Edge TTS）..."
.venv/bin/python - <<'PY'
import asyncio, tempfile
from pathlib import Path
import edge_tts

async def test():
    tmp = Path(tempfile.gettempdir()) / "test_xiaoxiao.mp3"
    await asyncio.wait_for(
        edge_tts.Communicate("行途新闻广播腾讯云语音通道测试正常。", voice="zh-CN-XiaoxiaoNeural").save(str(tmp)),
        timeout=25.0,
    )
    sz = tmp.stat().st_size
    tmp.unlink(missing_ok=True)
    assert sz > 1000
    print(f"[OK] 晓晓语音直连测试通过！（生成测试音频 {sz} 字节）")

asyncio.run(test())
PY

# 5. 写入 Linux 原生 Crontab（100% 准点到秒，永不漏单）
echo "[5/6] 配置 Linux 原生 Crontab 定时任务（北京时间）..."
chmod +x "${PROJECT_DIR}/deploy/run_job.sh"

SYS_TZ="$(date +%z)"
if [ "${SYS_TZ}" != "+0800" ]; then
  echo "[WARN] 当前服务器时区为 ${SYS_TZ}，正尝试切换为 Asia/Shanghai..."
  if command -v timedatectl >/dev/null 2>&1; then
    sudo timedatectl set-timezone Asia/Shanghai 2>/dev/null || echo "[WARN] 请手动执行 sudo timedatectl set-timezone Asia/Shanghai"
  fi
fi

CURRENT_CRON="$(crontab -l 2>/dev/null || true)"
CLEAN_CRON="$(printf '%s\n' "${CURRENT_CRON}" | grep -v 'deploy/run_job\.sh' | grep -v '# carplay-radio' || true)"

NEW_CRON="${CLEAN_CRON}
# carplay-radio 定时排期（北京时间：早报06:00 / 周五复盘11:50 / 二四六专题17:20）
0 6 * * * ${PROJECT_DIR}/deploy/run_job.sh daily
50 11 * * 5 ${PROJECT_DIR}/deploy/run_job.sh weekly
20 17 * * 2,4,6 ${PROJECT_DIR}/deploy/run_job.sh special
"

printf '%s\n' "${NEW_CRON}" | sed '/^$/N;/^\n$/D' | crontab -
echo "[OK] Crontab 已生效："
crontab -l | grep -E 'carplay-radio|deploy/run_job\.sh'

# 6. 立即生成首期节目并同步覆盖宝塔默认 index.html
if [ "${SKIP_FIRST_RUN}" != "true" ]; then
  echo "[6/6] 正在生成今日首期早报并自动发布到 ${WEB_ROOT}（约 1-2 分钟）..."
  bash "${PROJECT_DIR}/deploy/run_job.sh" daily
  echo "[OK] 首期节目已同步上线！"
else
  echo "[6/6] 已跳过首次生成（可随时执行: bash deploy/run_job.sh daily）"
fi

echo ""
echo "============================================================"
echo "  部署成功！现在打开浏览器刷新即可看到阳光版试听台："
echo "    网页试听台 : ${BASE_URL}/"
echo "    Apple 播客 : ${BASE_URL}/feed.rss"
echo ""
echo "  建议最后在宝塔 -> 网站 -> radio.fourior.com -> 配置文件"
echo "  贴入 deploy/nginx_radio.conf 里的 12 行规则，让 Apple 播客刷新更快！"
echo "  查看运行日志: tail -f ${PROJECT_DIR}/logs/radio_$(date +%Y-%m).log"
echo "============================================================"
