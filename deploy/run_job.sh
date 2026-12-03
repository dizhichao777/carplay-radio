#!/usr/bin/env bash
# 行途新闻广播 · 腾讯云宝塔专用 Crontab 健壮执行器 (https://radio.fourior.com)
# - 内置 flock 排队锁，防止早报/专题/周复盘重叠冲突
# - 失败自动重试最多 3 次（间隔 90 秒）
# - 自动将成品同步到宝塔网站根目录（默认 /www/wwwroot/radio.fourior.com），
#   绝不破坏宝塔 .user.ini 与 SSL 证书自动续签目录 .well-known/

set -euo pipefail

SHOW_TYPE="${1:-daily}"
EXTRA_TOPIC="${2:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs"
LOCK_FILE="/tmp/carplay_radio.lock"
WEB_ROOT_CFG="${PROJECT_DIR}/deploy/.web_root"
BASE_URL_CFG="${PROJECT_DIR}/deploy/.base_url"

WEB_ROOT="/www/wwwroot/radio.fourior.com"
BASE_URL="https://radio.fourior.com"
[ -f "${WEB_ROOT_CFG}" ] && WEB_ROOT="$(tr -d '\r\n' < "${WEB_ROOT_CFG}")"
[ -f "${BASE_URL_CFG}" ] && BASE_URL="$(tr -d '\r\n' < "${BASE_URL_CFG}")"

mkdir -p "${LOG_DIR}"
export TZ="Asia/Shanghai"
export LANG="C.UTF-8"
export LC_ALL="C.UTF-8"
# 清理终端残留的无效代理变量，国内腾讯云机房直连新闻源与晓晓语音最稳
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY

LOG_FILE="${LOG_DIR}/radio_$(date +%Y-%m).log"
exec >> "${LOG_FILE}" 2>&1

echo "============================================================"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 开始执行节目任务: show_type=${SHOW_TYPE} topic=${EXTRA_TOPIC:-<auto>}"

exec 9>"${LOCK_FILE}"
if ! flock -w 900 9; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] [ERROR] 等待任务锁超时，退出本次执行。"
  exit 1
fi

cd "${PROJECT_DIR}"
PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"
if [ ! -x "${PYTHON_BIN}" ]; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] [ERROR] 未找到虚拟环境 ${PYTHON_BIN}，请先执行 bash deploy/install_tencent.sh"
  exit 1
fi

sync_to_webroot() {
  if [ -z "${WEB_ROOT}" ] || [ ! -d "${WEB_ROOT}" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [WARN] 网站根目录不存在 (${WEB_ROOT})，仅保留在 ${PROJECT_DIR}/output/"
    return 0
  fi
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 正在同步最新节目到宝塔网站目录: ${WEB_ROOT}"
  mkdir -p "${WEB_ROOT}/episodes"
  # 仅更新我们的广播静态资源，完好保留宝塔 .user.ini 与 SSL 续签目录 .well-known
  cp -f "${PROJECT_DIR}/output/index.html" "${WEB_ROOT}/index.html"
  cp -f "${PROJECT_DIR}/output/feed.rss" "${WEB_ROOT}/feed.rss"
  cp -f "${PROJECT_DIR}/output/feed.xml" "${WEB_ROOT}/feed.xml"
  cp -f "${PROJECT_DIR}/output/cover_sunny.jpg" "${WEB_ROOT}/cover_sunny.jpg"

  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete "${PROJECT_DIR}/output/episodes/" "${WEB_ROOT}/episodes/"
  else
    rm -f "${WEB_ROOT}/episodes/"*.mp3 "${WEB_ROOT}/episodes/"*.meta.json
    cp -f "${PROJECT_DIR}/output/episodes/"* "${WEB_ROOT}/episodes/"
  fi

  # 宝塔 Nginx 默认运行用户为 www，确保可读权限
  chmod -R a+rX "${WEB_ROOT}/episodes" "${WEB_ROOT}/index.html" "${WEB_ROOT}/feed.rss" "${WEB_ROOT}/feed.xml" "${WEB_ROOT}/cover_sunny.jpg" 2>/dev/null || true
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] [SYNC OK] 已同步上线: ${BASE_URL}/feed.rss"
}

MAX_RETRY=3
for attempt in $(seq 1 "${MAX_RETRY}"); do
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 第 ${attempt}/${MAX_RETRY} 次尝试生成..."
  if [ "${SHOW_TYPE}" = "special" ] && [ -n "${EXTRA_TOPIC}" ]; then
    if "${PYTHON_BIN}" -u main.py generate --type "${SHOW_TYPE}" --topic "${EXTRA_TOPIC}" --base-url "${BASE_URL}"; then
      sync_to_webroot
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] [SUCCESS] 任务完成！"
      exit 0
    fi
  else
    if "${PYTHON_BIN}" -u main.py generate --type "${SHOW_TYPE}" --base-url "${BASE_URL}"; then
      sync_to_webroot
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] [SUCCESS] 任务完成！"
      exit 0
    fi
  fi

  if [ "${attempt}" -lt "${MAX_RETRY}" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [WARN] 本次执行失败，90 秒后自动重试..."
    sleep 90
  fi
done

echo "[$(date '+%Y-%m-%d %H:%M:%S')] [FATAL] 连续 ${MAX_RETRY} 次尝试均失败，请检查上方日志。"
exit 1
