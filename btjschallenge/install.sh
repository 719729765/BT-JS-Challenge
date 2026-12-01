#!/bin/bash
# BT JS Challenge: safe install. It does NOT modify any website vhost or reload Nginx.
set -euo pipefail
PLUGIN=btjschallenge
PLUGIN_DIR=/www/server/panel/plugin/${PLUGIN}
ROOT=/www/server/btjschallenge
PANEL_PY=/www/server/panel/pyenv/bin/python3

if [ "$(id -u)" -ne 0 ]; then echo "请以 root 执行安装脚本。" >&2; exit 1; fi
if [ ! -f "${PLUGIN_DIR}/btjschallenge_main.py" ]; then
  echo "未找到插件目录 ${PLUGIN_DIR}，请先通过宝塔导入插件 ZIP。" >&2; exit 1
fi

find_root_python() {
  local candidate candidate_name
  local candidates=(
    /www/server/panel/pyenv/bin/python3 /www/server/panel/pyenv/bin/python
    /usr/bin/python3 /usr/local/bin/python3
    /usr/bin/python3.13 /usr/local/bin/python3.13
    /usr/bin/python3.12 /usr/local/bin/python3.12
    /usr/bin/python3.11 /usr/local/bin/python3.11
    /usr/bin/python3.10 /usr/local/bin/python3.10
    /usr/bin/python3.9 /usr/local/bin/python3.9
    /usr/bin/python3.8 /usr/local/bin/python3.8
    /usr/bin/python3.7 /usr/local/bin/python3.7
  )
  for candidate in "${candidates[@]}"; do
    if [ -x "$candidate" ] && "$candidate" -c 'import sys; assert sys.version_info >= (3,7)' >/dev/null 2>&1; then echo "$candidate"; return 0; fi
  done
  for candidate_name in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3; do
    candidate="$(command -v "$candidate_name" 2>/dev/null || true)"
    if [ -n "$candidate" ] && [ -x "$candidate" ] && "$candidate" -c 'import sys; assert sys.version_info >= (3,7)' >/dev/null 2>&1; then echo "$candidate"; return 0; fi
  done
  return 1
}

PY_ROOT="$(find_root_python || true)"
if [ -z "$PY_ROOT" ]; then echo "未找到可用的 Python 3.7+，安装中止。" >&2; exit 1; fi
"$PY_ROOT" -c 'import sys,sqlite3; print("安装检查 Python:", sys.version.split()[0])'

# Standard Baota third-party plugin mode: the panel/install task runs as root.
# The local auth service is loopback-only and uses the panel's Python when available.
PY_SERVICE="$PY_ROOT"

install -d -o root -g root -m 0750 "$ROOT" "$ROOT/run" "$ROOT/nginx" "$ROOT/backups" "$ROOT/data" "$ROOT/logs"

# Upgrade path from beta11: stop the former dedicated-user daemon and retire
# only the plugin-created service account/group. The plugin now runs as root.
/bin/bash "$PLUGIN_DIR/service.sh" stop >/dev/null 2>&1 || true
if id btjschallenge >/dev/null 2>&1 && command -v userdel >/dev/null 2>&1; then
  userdel btjschallenge >/dev/null 2>&1 || true
fi
if getent group btjschallenge >/dev/null 2>&1 && command -v groupdel >/dev/null 2>&1; then
  groupdel btjschallenge >/dev/null 2>&1 || true
fi
if [ ! -f "$ROOT/config.json" ]; then
  "$PY_ROOT" - "$PLUGIN_DIR/config.default.json" "$ROOT/config.json" <<'PY'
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
chown root:root "$ROOT/config.json"
chmod 0640 "$ROOT/config.json"
chown -R root:root "$ROOT/data" "$ROOT/logs" "$ROOT/run"
chmod 0750 "$ROOT/data" "$ROOT/logs" "$ROOT/run"

if [ ! -f "$ROOT/data/country-cidrs.csv" ]; then
  install -o root -g root -m 0640 "$PLUGIN_DIR/data/country-cidrs.csv" "$ROOT/data/country-cidrs.csv"
fi
if [ ! -f "$ROOT/data/crawler-ranges.json" ]; then
  install -o root -g root -m 0640 "$PLUGIN_DIR/data/crawler-ranges.json" "$ROOT/data/crawler-ranges.json"
fi

"$PY_ROOT" -m py_compile "$PLUGIN_DIR/btjschallenge_main.py" "$PLUGIN_DIR/daemon.py" "$PLUGIN_DIR/geo_update_worker.py" "$PLUGIN_DIR/crawler_update_worker.py" "$PLUGIN_DIR/lib/security.py" "$PLUGIN_DIR/lib/nginx.py"

# Save the interpreter selected by the panel environment for cron/service consistency.
printf '%s\\n' "$PY_ROOT" > "$ROOT/python.path"
chmod 0640 "$ROOT/python.path"

# Daily DB-IP Lite monthly-release check. The worker runs as root because it
# atomically installs the database into the service-owned data directory.
cat > /etc/cron.d/btjschallenge-geo-update <<CRON
17 4 * * * root $PY_ROOT $PLUGIN_DIR/geo_update_worker.py --scheduled >> $ROOT/logs/geo-update.log 2>&1
CRON
chmod 0644 /etc/cron.d/btjschallenge-geo-update
cat > /etc/cron.d/btjschallenge-crawler-update <<CRON
23 4 * * * root $PY_ROOT $PLUGIN_DIR/crawler_update_worker.py --scheduled >> $ROOT/logs/crawler-update.log 2>&1
CRON
chmod 0644 /etc/cron.d/btjschallenge-crawler-update

chmod 0755 "$PLUGIN_DIR/install.sh" "$PLUGIN_DIR/service.sh" "$PLUGIN_DIR/uninstall.sh" 2>/dev/null || true
/bin/bash "$PLUGIN_DIR/service.sh" start

if "$PY_ROOT" - "$PLUGIN_DIR" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from lib.nginx import auth_request_available
sys.exit(0 if auth_request_available() else 1)
PY
then
  echo "Nginx auth_request 模块可用。仍需在插件界面手动选择站点部署。"
else
  echo "警告：当前 Nginx 未检测到 http_auth_request_module；插件已安装，但不能启用站点挑战。"
fi

echo "安装完成。运行模式：宝塔第三方插件通用模式（root/面板 Python）；安全默认 enabled=false / mode=monitor；未修改网站 vhost；未 reload Nginx。"
