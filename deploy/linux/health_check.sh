#!/usr/bin/env bash
set -euo pipefail

PLUGIN_DIR="${1:-/www/wwwroot/joker-web}"
cd "$PLUGIN_DIR"

if [[ ! -f web_client/.env ]]; then
  echo "失败：web_client/.env 不存在"
  exit 1
fi
if grep -q 'replace_with_' web_client/.env; then
  echo "失败：web_client/.env 仍有未替换的占位值"
  exit 1
fi

.web-venv/bin/python -m web_client --help >/dev/null
curl --fail --silent --show-error http://127.0.0.1:8765/health/live
echo
curl --fail --silent --show-error --max-time 8 http://127.0.0.1:8765/health/ready
echo

echo "网页进程、数据库和 /health 检查正常。"
