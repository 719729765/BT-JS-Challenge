# BT JS Challenge 智能海外访问验证与反爬防护插件

##  警告！宝塔面板的页面缓存插件堡塔网站加速等这类缓存插件会导致JS校验死循环！
##  建议：安装堡垒网站加速插件 务必关闭每个网站的独立配置的中 空Cookie 关闭！
##  且添加宝塔网站加速的“不缓存地址”：/__你的route_id/
##  宝塔网站加速插件 「网站加速 -网站 → 不缓存地址」：/__你的route_id/
/__你的route_id/一般在/www/server/panel/vhost/nginx内的具体你的网站.conf内的最后面查看比如这类的
    # BEGIN BTJSC-btjsc_b123456
    include /www/server/btjschallenge/nginx/server-btjsc_b123456.conf;
    # END BTJSC-btjsc_b123456

    那么/__你的route_id/就是/__btjsc_b123456/

# 关于访问日志清理问题：宝塔面板 - 计划任务 -shell脚本 - 新建清理 btjschallenge插件 访问日志

root执行

脚本内容

```bash
#!/bin/bash

LOG_FILE="/www/server/btjschallenge/logs/access.jsonl"

if [ -f "$LOG_FILE" ]; then
    truncate -s 0 "$LOG_FILE"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] 已清空 $LOG_FILE"
else
    echo "日志文件不存在"
fi
```

<img width="1733" height="813" alt="image" src="https://github.com/user-attachments/assets/cd72091e-2488-4890-85ba-5443d1504ea3" />


面向中国大陆网站的轻量访问安全系统。

三个核心原则：
1. 国内 IP 正常访问，境外 IP 强制验证，白名单除外。
2. 无感 JS 和滑块验证严格二选一。
3. 可信搜索蜘蛛经过身份验证后免挑战，不能单凭 UA 放行。

独立宝塔 Linux 面板第三方插件：海外访问 JavaScript 挑战、真实搜索蜘蛛识别、AI 爬虫策略与访问日志。

> Beta 定位：首版仅支持 Nginx；不修改宝塔面板核心文件。默认 `enabled=false`、`mode=monitor`。安装不会修改任何网站 vhost，也不会 reload Nginx。

## 功能

- 仅对启用后的海外/指定地区 HTML 顶层导航执行浏览器 JavaScript 计算挑战。
- 服务端使用 HMAC-SHA256 签名挑战令牌和通行 Cookie；挑战令牌绑定客户端 IP、User-Agent、过期时间，并通过 SQLite 一次性消费表阻止重复提交。
- 验证成功设置 HttpOnly、SameSite=Lax Cookie，默认有效期 12 小时。
- 静态图片、CSS、JS、字体资源不会返回 HTML 挑战页。
- 没有通行 Cookie 的首次 POST/API 请求返回 403，不会尝试重放用户请求。
- Googlebot、Bingbot、Applebot 需先按 User-Agent 分类，再完成 PTR 反向 DNS + 正向 DNS 回查，才获得搜索蜘蛛免挑战待遇。仅伪造 UA 不会免验证。
- AI 爬虫和社交预览爬虫策略可单独设置：allow / monitor / challenge / block。monitor 表示记录后继续执行国家地区策略；若海外社交预览需要直接读取分享卡片，可显式选择 allow（注意 UA 可伪造）。
- 可从用户自行取得的 GeoLite2 Country CSV 编译 IPv4、IPv6 CIDR 国家网段库；不捆绑 MaxMind 数据库。
- 站点配置部署带文件备份、原子写入、`nginx -t`、失败回滚；默认不 reload，只有用户显式勾选才 reload。

## 运行条件

1. 宝塔 Linux 面板第三方插件机制。
2. Python 3.7+（安装脚本优先使用 `/www/server/panel/pyenv/bin/python3`）。
3. Nginx 编译启用了 `http_auth_request_module`（常见编译参数为 `--with-http_auth_request_module`）。该模块不是 Nginx 默认必定编译的模块，安装脚本会检测；缺少时不能部署。
4. GeoLite2 国家数据库 CSV（Blocks IPv4、Blocks IPv6、Locations-en）需要用户自行取得并遵守 MaxMind 许可。插件不提供、不代下载、不再分发数据库。
5. Linux 有 `getent`，用于真实搜索蜘蛛的 PTR/正向 DNS 交叉验证。DNS 超时或无法验证时，蜘蛛不会被视为可信。
6. root 安装，用于创建独立 `btjschallenge` 系统用户；守护进程以该无登录系统账户运行，只监听 127.0.0.1。

## 安装

在宝塔「软件商店 → 第三方应用 → 导入插件」上传本 ZIP。安装脚本也可在解压插件目录后由 root 运行：

```bash
bash install.sh
```

安装只会创建 `/www/server/btjschallenge/` 数据目录、专用系统用户并启动本机验证服务；**不会改站点 vhost、不会启用挑战、不会 reload Nginx**。

## 启用流程

1. 在插件界面将 GeoLite2 Country 的 Blocks IPv4、Blocks IPv6、Locations-en CSV 放入：`/www/server/btjschallenge/data/`。
2. 输入三个文件名并导入。插件会将数据编译为 `country-cidrs.csv`。
3. 选择监控/海外挑战模式，设置国家白名单、Cookie 有效期、AI 爬虫和社交预览策略，然后保存。
4. 确认 Nginx 可用 `auth_request` 模块。
5. 选择一个测试站点，点击「部署到所选站点」。默认只改 vhost 并运行 `nginx -t`，不会 reload。
6. 检查变更和备份，手动点击「单独测试并 reload Nginx」，或在部署时明确勾选 reload。
7. 状态显示 Nginx 进程已加载集成后，点击「启用海外 JS 验证」。插件只有此时才将 `enabled` 设为 true。

## 地区策略

- 默认 `excluded_countries=["CN"]`，即中国大陆直通；港澳台默认按非 CN 处理，可在白名单中添加 `HK,MO,TW`。
- `challenge_non_cn=true` 时对其余国家触发挑战。
- 没有国家网段库时国家返回 `ZZ`；默认未知地区 `monitor` 放行并记录。启用挑战前必须加载有效网段库。
- 国家识别基于客户端 IP。若站点位于 Cloudflare/CDN/反向代理后，必须先在 Nginx 中正确配置**可信代理 IP**与真实 IP 恢复；本插件不会擅自信任 `X-Forwarded-For`、`CF-Connecting-IP` 等客户端可伪造请求头。

## 爬虫策略

- Googlebot、Bingbot、Applebot：UA 命中后执行 PTR + forward-confirmed DNS 验证；DNS 无法确认时不免挑战。当前仅这三类有内置 FCrDNS 可信验证；百度、Yandex、DuckDuckBot 等其他蜘蛛不会仅凭 UA 自动免验证，会按地区策略处理。成功验证结果在守护进程内缓存 6 小时；DNS 未通过的结果最多缓存 5 分钟。
- Googlebot 验证只接受 `googlebot.com` 域名后缀，避免把任意 Google Cloud 主机或通用 `google.com` PTR 错当作搜索蜘蛛。
- AI 爬虫：GPTBot、ChatGPT-User、OAI-SearchBot、ClaudeBot、Claude-User、Claude-SearchBot、CCBot、Bytespider、Applebot-Extended、Amazonbot、meta-externalagent、TikTokSpider。默认 `challenge`。
- 社交预览：Facebook、Twitter/X、Telegram、WhatsApp、Discord、LinkedIn、Slack。默认 `monitor`，含义是继续遵循地区策略，不是自动免挑战。若需要海外分享卡片，可显式设为 `allow`，但 User-Agent 可伪造；更严格应配置服务商官方 IP 范围。
- 目前未对所有爬虫提供官方 IP 段自动更新。不要仅凭 UA 放行搜索蜘蛛。

## JavaScript 挑战是什么 / 不是什么

当前使用浏览器 SHA-256 计算挑战（Proof of Work），不是 CAPTCHA，也不是“真人证明”。它能要求访问方执行 JavaScript 并承担少量计算成本，但具备真实浏览器环境的自动化机器人仍可能通过。需要更强的人机识别时应接入合规 CAPTCHA/Turnstile 等外部服务（本插件当前不内置）。

## 请求行为与兼容性边界

- 仅挑战看起来是顶层 HTML 导航的 `GET` 请求；`HEAD` 请求直接放行，不返回挑战页面。
- 图片、CSS、JS、字体等静态子资源不返回挑战 HTML，避免资源 MIME 错乱。
- 首次 POST、API/fetch/XHR 若没有通行 Cookie，会返回 403，浏览器应先完成站点页面访问。
- 每个客户端 IP 默认最多申请 120 次挑战/5 分钟、提交 240 次验证/分钟；超出后拒绝，数据库异常时按失败关闭处理。插件不缓存、不重放 POST 请求体，避免支付和表单重复提交。
- 原有站点显式配置 `error_page 401` 或 `auth_request` 时，插件拒绝自动注入，避免破坏现有认证/错误页。
- `location` 级自定义错误页、第三方 include 或特殊反向代理结构仍需在测试站点验证。
- 站点若使用 Rewrite 阶段的 `return`、复杂 `rewrite` 或特殊内部跳转，可能在访问阶段认证前改变请求流程，必须逐站点测试。
- Apache 暂不支持。

## 管理与卸载

后台服务脚本：

```bash
bash /www/server/panel/plugin/btjschallenge/service.sh status
bash /www/server/panel/plugin/btjschallenge/service.sh restart
bash /www/server/panel/plugin/btjschallenge/service.sh stop
```

卸载前在插件界面选择站点，点击「移除所选站点集成」，检查 `nginx -t` 并 reload。`uninstall.sh` 默认只停止服务，**不会自动删除 vhost、日志、数据库或备份**，以避免误删仍在使用的配置。

## 关键路径

- 插件：`/www/server/panel/plugin/btjschallenge/`
- 配置：`/www/server/btjschallenge/config.json`
- 地区网段库：`/www/server/btjschallenge/data/country-cidrs.csv`
- 运行数据库：`/www/server/btjschallenge/data/runtime.sqlite3`
- 日志：`/www/server/btjschallenge/logs/access.jsonl`
- Nginx include：`/www/server/btjschallenge/nginx/server-<route_id>.conf`
- vhost 备份：`/www/server/btjschallenge/backups/`

## 安全说明

该版本为首个 Beta 实现。已对 Python、JavaScript、Shell 语法及本地挑战流程做测试，但未在真实宝塔/Nginx 环境验证所有站点模板。生产启用前先在单一测试站点部署，确认 `nginx -T`、`nginx -t`、TLS、静态资源、AJAX/API、搜索引擎收录和 CDN 真实 IP 识别。

## 测试记录

本 Beta 的离线测试范围及未验证边界见 [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md)。容器内 Nginx 实测不代表所有宝塔 Nginx 构建和第三方 WAF 已兼容；生产启用前必须先在一个测试站点完成验证。
