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
