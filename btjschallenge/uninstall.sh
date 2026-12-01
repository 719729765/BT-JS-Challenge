#!/bin/bash
set -euo pipefail
PLUGIN_DIR=/www/server/panel/plugin/btjschallenge
ROOT=/www/server/btjschallenge

if [ "$(id -u)" -ne 0 ]; then echo "请以 root 执行。" >&2; exit 1; fi
if [ -f "$PLUGIN_DIR/service.sh" ]; then /bin/bash "$PLUGIN_DIR/service.sh" stop || true; fi
rm -f /etc/cron.d/btjschallenge-geo-update /etc/cron.d/btjschallenge-crawler-update
cat <<EOF
BT JS Challenge 后台服务已停止，地理 IP 与蜘蛛 IP 自动更新计划任务已移除。
为避免误删正在使用的配置，本脚本不会自动删除站点 vhost 注入、日志、数据库或备份。
如需完整卸载：先在面板中对已部署站点执行“移除集成”，运行 nginx -t 并人工确认 reload；
确认无活动 include 后，再手动备份并删除：
  $ROOT
  $PLUGIN_DIR
EOF
