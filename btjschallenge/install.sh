#!/bin/bash
# BT JS Challenge: safe install. It does NOT modify any website vhost or reload Nginx.
set -euo pipefail
PLUGIN=btjschallenge
PLUGIN_DIR=/www/server/panel/plugin/${PLUGIN}
ROOT=/www/server/btjschallenge

if [ "$(id -u)" -ne 0 ]; then echo "请以 root 执行安装脚本。" >&2; exit 1; fi
if [ ! -f "${PLUGIN_DIR}/btjschallenge_main.py" ]; then
  echo "未找到插件目录 ${PLUGIN_DIR}，请先通过宝塔导入插件 ZIP。" >&2; exit 1
fi

if [ -x /www/server/panel/pyenv/bin/python3 ]; then PY=/www/server/panel/pyenv/bin/python3
elif [ -x /www/server/panel/pyenv/bin/python ]; then PY=/www/server/panel/pyenv/bin/python
elif command -v python3 >/dev/null 2>&1; then PY="$(command -v python3)"
else echo "未找到 Python 3。" >&2; exit 1; fi

"$PY" - <<'PY'
import sys
if sys.version_info < (3, 7):
    raise SystemExit('需要 Python 3.7 或更高版本')
print('Python:', sys.version.split()[0])
PY

if ! getent group btjschallenge >/dev/null 2>&1; then groupadd --system btjschallenge; fi
if ! id btjschallenge >/dev/null 2>&1; then
  if command -v useradd >/dev/null 2>&1; then
    useradd --system --gid btjschallenge --home-dir /nonexistent --no-create-home --shell /sbin/nologin btjschallenge
  else echo "缺少 useradd，无法创建隔离服务账户。" >&2; exit 1; fi
fi

install -d -o root -g btjschallenge -m 0750 "$ROOT" "$ROOT/run" "$ROOT/nginx" "$ROOT/backups"
install -d -o btjschallenge -g btjschallenge -m 0750 "$ROOT/data" "$ROOT/logs"
if [ ! -f "$ROOT/config.json" ]; then
  "$PY" - "$PLUGIN_DIR/config.default.json" "$ROOT/config.json" <<'PY'
import json, os, secrets, sys
src, dst = sys.argv[1], sys.argv[2]
with open(src, 'r', encoding='utf-8') as f: cfg = json.load(f)
cfg['secret'] = secrets.token_hex(32)
cfg['route_id'] = 'btjsc_' + secrets.token_hex(4)
tmp = dst + '.tmp'
with open(tmp, 'w', encoding='utf-8') as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.flush(); os.fsync(f.fileno())
os.replace(tmp, dst)
PY
fi
chown root:btjschallenge "$ROOT/config.json"
chmod 0640 "$ROOT/config.json"
chown -R btjschallenge:btjschallenge "$ROOT/data" "$ROOT/logs" "$ROOT/run"
chmod 0750 "$ROOT/data" "$ROOT/logs" "$ROOT/run"

# Copy a documented empty CSV template only if absent.
if [ ! -f "$ROOT/data/country-cidrs.csv" ]; then
  install -o btjschallenge -g btjschallenge -m 0640 "$PLUGIN_DIR/data/country-cidrs.csv" "$ROOT/data/country-cidrs.csv"
fi

# Validate Python modules without changing Nginx.
"$PY" -m py_compile "$PLUGIN_DIR/btjschallenge_main.py" "$PLUGIN_DIR/daemon.py" "$PLUGIN_DIR/lib/security.py" "$PLUGIN_DIR/lib/nginx.py"

# Start the local-only service. No vhost edits, no nginx -s reload.
"$PLUGIN_DIR/service.sh" start

if "$PY" - "$PLUGIN_DIR" <<'PY'
import subprocess, sys
sys.path.insert(0, sys.argv[1])
from lib.nginx import auth_request_available
sys.exit(0 if auth_request_available() else 1)
PY
then
  echo "Nginx auth_request 模块可用。仍需在插件界面手动选择站点部署。"
else
  echo "警告：当前 Nginx 未检测到 http_auth_request_module；插件已安装，但不能启用站点挑战。"
fi

echo "安装完成。安全默认：disabled=false / mode=monitor；未修改网站 vhost；未 reload Nginx。"
