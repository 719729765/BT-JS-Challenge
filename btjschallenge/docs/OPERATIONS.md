# 运维与故障排查

## 检查

```bash
bash /www/server/panel/plugin/btjschallenge/service.sh status
curl -sS http://127.0.0.1:18372/health
nginx -V 2>&1 | grep -E -- '--with-http_auth_request_module|auth_request'
nginx -T 2>&1 | grep -n 'BTJSC\|auth_request /__btjsc_'
nginx -t
```

## 如果挑战页面循环

- 检查浏览器是否允许 Cookie；挑战凭证是 HttpOnly Cookie。
- 确认站点在 TLS 终止处传递的 `$scheme` 与用户实际协议一致。
- 确认 Nginx 传给本地服务的 `$remote_addr` 是真实客户端 IP，而不是 CDN 节点 IP。
- 查看 `/www/server/btjschallenge/logs/access.jsonl` 中的 `reason`。

## 如果搜索蜘蛛被挑战

- 检查日志中的 `bot_kind`、`bot`、`bot_verified`。
- 检查系统 `getent hosts <IP>` 和 `getent ahosts <PTR 主机名>` 是否可用。
- DNS 超时、PTR 后缀不匹配或正向结果不含原 IP 时，必须判定为未验证，不应改成只按 UA 放行。

## 如果 Nginx 部署被拒绝

- 检查是否已有 `error_page 401` 或 `auth_request` 指令。
- 检查 Nginx 是否编译 auth_request 模块。
- 看插件 API 返回的 `nginx -t` 输出。
- 不要手动删改 `# BEGIN BTJSC-...` / `# END BTJSC-...` 标记，使用插件的移除操作。

## 手动关闭保护

在面板点击“关闭海外 JS 验证”。该操作将 `enabled=false` 并重启本地服务，现存 Nginx include 保留，但验证服务将对所有请求返回允许。之后可单独移除站点集成。


## 地理 IP 数据自动更新

- 当前版本仅在本地 SQLite 保存中国大陆（CN）IPv4/IPv6 网段；有效公网 IP 未命中 CN 时归类为海外（OV），香港/澳门/台湾按非 CN 处理。
- 私有/保留/环回/链路本地 IP，或本地库缺失/损坏时归类为未知（ZZ），不会将未知 IP 当作海外。
- DB-IP Lite 原始月度文件仍需完整下载和扫描；插件只将 CN 记录写入 SQLite，因此主要减少本地存储、内存索引及查询数据量，并不减少官方源文件的下载体积。
- 升级后首次打开插件配置页会尝试将旧版全国家 SQLite 一次性压缩为 CN-only；失败时保留原数据库，可查看地理 IP 页的错误状态。

- 在插件「地理 IP 库」中开启/关闭自动更新，默认每日 04:17 检查 DB-IP Lite 当月版本。手动点击「立即检查并同步」不依赖自动更新开关。
- 定时任务文件：`/etc/cron.d/btjschallenge-geo-update`。
- 同步日志：`/www/server/btjschallenge/logs/geo-update.log`。
- 失败状态和最近错误会显示在插件「地理 IP 库」页；可先检查服务器能否访问 `download.db-ip.com`，以及 `crond` 是否运行。
- 自动更新仅针对 DB-IP Lite。导入 GeoLite2 时自动更新会关闭，防止静默切换数据来源。
- 下载后先验证 GZIP，再编译临时 SQLite 并检查完整性/有效记录数；通过后原子替换。下载或导入失败不会用坏文件覆盖当前 SQLite 库。
