#!/usr/bin/env bash
# 腾讯云 Linux Crontab 专用健壮执行器：
# - 内置 flock 防并发锁，避免长节目重叠
# - 失败自动重试最多 3 次（间隔 90 秒），抵御偶发网络波动
# - 全量时间戳日志写入 logs/radio_YYYY-MM.log

set -euo pipefail

SHOW_TYPE="${1:-daily}"
EXTRA_TOPIC="${2:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs"
LOCK_FILE="/tmp/carplay_radio.lock"

mkdir -p "${LOG_DIR}"
export TZ="Asia/Shanghai"
export LANG="C.UTF-8"
export LC_ALL="C.UTF-8"

LOG_FILE="${LOG_DIR}/radio_$(date +%Y-%m).log"
exec >> "${LOG_FILE}" 2>&1

echo "============================================================"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 开始执行节目任务: show_type=${SHOW_TYPE} topic=${EXTRA_TOPIC:-<auto>}"

# 非阻塞锁改为等待最多 15 分钟，确保早报/专题相邻触发时排队不丢单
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

MAX_RETRY=3
for attempt in $(seq 1 "${MAX_RETRY}"); do
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 第 ${attempt}/${MAX_RETRY} 次尝试生成..."
  if [ "${SHOW_TYPE}" = "special" ] && [ -n "${EXTRA_TOPIC}" ]; then
    if "${PYTHON_BIN}" -u main.py generate --type "${SHOW_TYPE}" --topic "${EXTRA_TOPIC}"; then
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] [SUCCESS] 任务完成！"
      exit 0
    fi
  else
    if "${PYTHON_BIN}" -u main.py generate --type "${SHOW_TYPE}"; then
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
