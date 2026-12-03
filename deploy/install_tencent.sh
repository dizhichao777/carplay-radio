#!/usr/bin/env bash
# 行途新闻广播 · 腾讯云 Linux 一键部署脚本
# 适用：Ubuntu / Debian / CentOS / OpenCloudOS / TencentOS Server（SSH 或宝塔/1Panel）
# 用法：
#   bash deploy/install_tencent.sh --base-url "https://你的域名/radio"
#   或直接运行：bash deploy/install_tencent.sh（脚本会交互式询问你的域名地址）

set -euo pipefail

BASE_URL=""
SKIP_FIRST_RUN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --base-url)
      BASE_URL="${2:-}"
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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

echo "============================================================"
echo "  行途新闻广播 · 腾讯云 Linux 一键安装与定时配置"
echo "  项目目录: ${PROJECT_DIR}"
echo "============================================================"

if [ -z "${BASE_URL}" ]; then
  read -r -p "请输入你的公网 HTTPS 播客根地址（例如 https://radio.example.com 或 https://example.com/radio）: " BASE_URL
fi
BASE_URL="${BASE_URL%/}"
if [[ ! "${BASE_URL}" =~ ^https:// ]]; then
  echo "[ERROR] Apple 播客强制要求 https:// 开头，当前输入: ${BASE_URL}"
  exit 1
fi

# 1. 查找 Python 3.10+
PYTHON_SYS=""
for cand in python3.12 python3.11 python3.10 python3; do
  if command -v "${cand}" >/dev/null 2>&1; then
    VER="$("${cand}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
    MAJOR="${VER%%.*}"
    MINOR="${VER##*.}"
    if [ "${MAJOR}" -ge 3 ] && [ "${MINOR}" -ge 10 ]; then
      PYTHON_SYS="${cand}"
      break
    fi
  fi
done

if [ -z "${PYTHON_SYS}" ]; then
  echo "[ERROR] 未检测到 Python 3.10+。请先安装 python3（如 Ubuntu: sudo apt update && sudo apt install -y python3 python3-venv python3-pip）"
  exit 1
fi
echo "[1/6] 使用系统 Python: ${PYTHON_SYS} ($("${PYTHON_SYS}" --version))"

# 2. 创建虚拟环境并用国内清华源安装依赖
echo "[2/6] 创建虚拟环境并安装依赖（清华 PyPI 镜像加速）..."
if [ ! -d ".venv" ]; then
  "${PYTHON_SYS}" -m venv .venv
fi
.venv/bin/pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple >/dev/null
.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 3. 写入你的 HTTPS 域名到 config.yaml
echo "[3/6] 更新 config.yaml 中的 station.base_url = ${BASE_URL} ..."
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
print("已写入 base_url:", base_url)
PY

# 4. 校验国内机房直连晓晓语音（Edge TTS）连通性
echo "[4/6] 检测本机直连微软晓晓语音（Edge TTS）..."
.venv/bin/python - <<'PY'
import asyncio, tempfile
from pathlib import Path
import edge_tts

async def test():
    tmp = Path(tempfile.gettempdir()) / "test_xiaoxiao.mp3"
    await asyncio.wait_for(
        edge_tts.Communicate("行途新闻广播语音通道测试正常。", voice="zh-CN-XiaoxiaoNeural").save(str(tmp)),
        timeout=25.0,
    )
    sz = tmp.stat().st_size
    tmp.unlink(missing_ok=True)
    assert sz > 1000
    print(f"[OK] 晓晓语音直连测试通过（生成测试音频 {sz} 字节）")

asyncio.run(test())
PY

# 5. 安装 Linux 原生 Crontab（100% 准点到秒，永不漏单）
echo "[5/6] 写入 Linux 原生 Crontab 定时排期（北京时间）..."
chmod +x "${PROJECT_DIR}/deploy/run_job.sh"

# 检查服务器系统时区，确保 cron 按北京时间执行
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
echo "[OK] 已写入 Crontab，当前电台定时规则："
crontab -l | grep -E 'carplay-radio|deploy/run_job\.sh'

# 6. 立刻生成第一期节目验收全流程
if [ "${SKIP_FIRST_RUN}" != "true" ]; then
  echo "[6/6] 正在立即生成第一期今日早报（约 1-2 分钟）..."
  bash "${PROJECT_DIR}/deploy/run_job.sh" daily
  echo "[OK] 首期节目已生成到 ${PROJECT_DIR}/output/"
else
  echo "[6/6] 已跳过首次生成（后续可手动运行: bash deploy/run_job.sh daily）"
fi

echo ""
echo "============================================================"
echo "  安装完成！最后只需把 Nginx 静态目录指向："
echo "    ${PROJECT_DIR}/output"
echo "  参考配置见: deploy/nginx_radio.conf"
echo ""
echo "  配置好 Nginx 后，你的国内满速播客地址："
echo "    网页试听台 : ${BASE_URL}/"
echo "    Apple 播客 : ${BASE_URL}/feed.rss"
echo "  查看每日运行日志："
echo "    tail -f ${PROJECT_DIR}/logs/radio_$(date +%Y-%m).log"
echo "============================================================"
