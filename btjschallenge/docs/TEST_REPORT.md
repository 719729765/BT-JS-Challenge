# 0.2.5.1 校验身份与缓存隔离回归

本次以 0.2.5 原始源码为基准，仅修改验证身份、挑战初始化、Nginx 缓存控制及原滑块的终点/窄屏坐标问题。

- Python 编译检查：通过（daemon.py、btjschallenge_main.py、lib/security.py、lib/nginx.py）。
- JavaScript 语法检查：通过（static/challenge.js、static/slider.js）。
- 本地 HTTP 服务集成：通过。挑战 HTML 不包含签名 token；挑战初始化通过 POST 返回新 token 和 HttpOnly `btjsc_id`；POST 请求、随机查询参数、Nginx 缓存关闭和响应 no-store 指令共同防止缓存复用。
- IP/UA 变化测试：通过。挑战获取与提交之间更换客户端 IP、UA 后，持有相同浏览器 Cookie 仍可完成 PoW；通行 Cookie 在 IP/UA 变化后仍有效。
- Cookie 绑定测试：通过。缺失或替换浏览器身份 Cookie 会拒绝验证；一次性挑战重放仍会被拒绝。
- 滑块服务端测试：通过。使用标准化轨迹坐标后，模拟窄屏比例位置仍可正确验证；指针抬起终点加入轨迹。
- Nginx 配置检查：通过（`nginx -t`）；验证初始化与验证位置具有 `proxy_cache off`、`proxy_cache_bypass 1`、`proxy_no_cache 1`，并且 `/verify` 转发浏览器 Cookie。
- Nginx → Python 实际 HTTP 链路：通过。经本地 Nginx 请求初始化接口，Set-Cookie 和 Cache-Control 正常到达浏览器；随后经 Nginx 提交 PoW，服务端签发通行 Cookie。

说明：这些是本地自动化测试，不等于在目标宝塔服务器、商业网站加速 5.0、CDN 和真实访客浏览器上的最终实测。升级后需要对原站点重新部署一次插件 Nginx 规则，使新增的 `/challenge/init` 位置生效。

---

# BT JS Challenge 0.2.6 — 离线测试记录

测试日期：2026-11-30

## 0.2.6 官方来源选择与手动导入

- 官方源下拉目录包含 16 项：Google、Bing、Apple、DuckDuckGo、4 个 OpenAI 源、Anthropic、2 个 Perplexity 源、CCBot、MistralAI-User 和 3 个 Amazon 来源。
- Amazon 官方页面标注为手动来源，不进入自动 JSON 更新循环；手动导入解析器兼容 `ip_prefix`、`ipv4Prefix`、`ipv6Prefix` 等字段。
- 手动导入通过内置来源 ID 与官方 URL 对照；只写入有效全球可路由 CIDR。
- 新增 Amzn-SearchBot / Amzn-User 候选分类；仅 UA 匹配仍返回未验证状态。
- Python 模块编译、内嵌 JavaScript 语法检查通过；API 测试覆盖官方来源目录、Amazon `ip_prefix` 手动导入、Anthropic 三身份共享导入和伪造来源 URL 拒绝。


## 中国大陆 IP 专用库重构
- DB-IP CSV.GZ 导入只保留 CN IPv4/IPv6 区间；合成 CN/US 混合数据导入后，US 不写入 SQLite。
- GeoLite2 blocks 导入只保留 CN；未知/缺失国家代码不写入。
- 公网 IP 命中 CN 返回 `CN`；公网 IP 未命中返回 `OV`；私有、环回、保留地址或数据库不可用返回 `ZZ`。
- IPv4-mapped IPv6 归一化查询；IPv6 独立查询。
- 旧全国家 SQLite 一次性迁移仅复制 CN 行，原库在临时库完整性检查成功前不会被替换。
- 地理 IP 分类不会给蜘蛛身份授信；伪造 Googlebot UA 但 IP 未匹配官方快照且 FCrDNS 失败时仍为未验证。
- Python、内嵌 JS、Shell、JSON 和 ZIP 完整性检查通过。
- 真实宝塔服务器的 DB-IP 外网下载、定时任务及 Nginx 部署效果仍需目标环境实测。

# BT JS Challenge 0.2.3 — 离线测试记录

测试日期：2026-11-30

## 0.2.3 备用更新源增量验证

- Python 编译检查通过，覆盖插件入口、守护进程及安全模块。
- 面板内嵌 JavaScript 通过 Node.js `--check`。
- Shell 安装、服务及卸载脚本通过 `bash -n`。
- 模拟官方源连接失败、国内 HTTPS 备用源成功：成功解析 IPv4/IPv6 公网 CIDR，写入本地快照并保留其他蜘蛛原有数据。
- 自定义源保存接口拒绝非 HTTPS、账号密码 URL、未知爬虫 ID 和错误格式。
- 备用源失败时保留上次有效名单；访客请求仍只查询本地快照。
- 国内服务器真实联网情况取决于管理员配置的镜像地址，仍需在目标宝塔服务器验证。

## 0.2.2 通用运行模式与自动更新验证

- Python 源码编译、Shell 语法、前端 JS 语法检查通过。
- 模拟官方 HTTPS JSON 响应，验证一键更新解析 IPv4/IPv6 CIDR、保留其他蜘蛛旧快照、写入时间及原子替换。
- 静态检查确认安装和服务脚本不再创建/切换专用账户，不再调用 runuser。
- 真实宝塔服务器上的插件导入、计划任务执行及各官方源联网状态仍需在目标机器验证。

# BT JS Challenge 0.2.1-beta5 — 离线测试记录

## 0.2.3 备用更新源增量验证

- Python 编译检查通过。
- 前端内嵌 JavaScript 语法检查通过。
- 官方源失败后回退到管理员配置的 HTTPS 备用源；校验 IPv4/IPv6 公网 CIDR 并原子写入快照。
- 自定义 URL 保存接口拒绝非 HTTPS、账号密码 URL、未知爬虫 ID 和错误行格式。
- 备用源也失败时保留旧名单；访客请求仍只读取本地快照。
- 国内服务器实际连通性取决于管理员填写的镜像地址，需在目标宝塔服务器上验证。

测试日期：2026-11-30

## 已完成测试

- Python 源码编译：`compileall` 通过；覆盖插件入口、守护进程及安全/部署模块。
- Shell 语法：`install.sh`、`uninstall.sh`、`service.sh` 通过 `bash -n`。
- 前端 JavaScript：`challenge.js`、`slider.js` 及面板内嵌脚本通过 Node.js 语法检查。
- JSON：`info.json`、`config.default.json`、`data/crawler-ranges.json` 均可解析。
- DB-IP CSV.GZ 导入器：使用合成的 1,000 条 IPv4/IPv6 区间测试导入 SQLite、IPv4/IPv6 查询、IPv4-mapped IPv6 归一化、私有地址返回 `ZZ`，通过。
- 官方蜘蛛 IP 快照：使用 provider `prefixes[]` 格式样本导入多个蜘蛛，确认不同导入不会覆盖先前来源；本机 CIDR 命中后被标记 `official_ip_range`，通过。
- 蜘蛛策略：监控模式不会因蜘蛛限速拒绝；管理员 IP 白名单优先；逐蜘蛛 block 策略生效；统计按蜘蛛聚合，通过。
- 面板 API：蜘蛛策略读取/保存、过宽 CIDR 拒绝、本地 DB-IP 文件导入、多个爬虫 IP 快照导入、统计空态读取，通过。
- robots.txt：预览、写入插件托管标记区块、保留用户原有 Sitemap/规则、移除插件区块并恢复原始文本，通过。
- Nginx 1.26.3：实际启用 `http_auth_request_module`，测试首访挑战页、静态 CSS 正常返回、无凭证首次 POST/API 返回 403，通过。
- Nginx 完整链路：PoW 验证成功、签发通行 Cookie、凭证放行、原站自身 401 保持原样，通过。
- 多站点事务：部署/移除恢复原始 vhost、`nginx -t` 失败回滚、reload 失败回滚，通过。
- 安全边界：挑战速率限制、验证频率限制、异常令牌拒绝、DNS 失败缓存最长 5 分钟，通过。

## 重要限制与部署说明

- 插件包不内嵌 DB-IP Lite 或 GeoLite2 的完整第三方数据库文件。0.2.1-beta1 默认每日检查 DB-IP 新月份数据，也支持面板手动同步；**访客请求时仍只查询本机 SQLite，不调用在线 GeoIP API。**
- DB-IP Lite 为 CC BY 4.0，必须保留 DB-IP 署名和链接。当前管理界面已提供署名链接。数据为 Lite 版本，覆盖/准确度低于商业版。
- 搜索蜘蛛身份：导入官方 IP 前缀快照的爬虫按本机网段校验；内置 FCrDNS 兜底仅覆盖 Googlebot、Bingbot、Applebot。其他候选 UA 不会仅凭 User-Agent 获得可信白名单身份。
- 官方爬虫 IP JSON 需管理员从提供方官方 HTTPS 来源手动下载、复制到 data 目录并导入；访问请求路径不联网。插件不会对外部快照做签名校验，请管理员核对来源域名及官方说明。
- 蜘蛛“并发”是验证服务处理 auth_request 子请求的并发槽位，不代表源站完整响应生命周期的连接并发；需要源站并发控制时另配 Nginx `limit_conn`。
- robots.txt 是自愿遵循的爬虫声明，不是访问控制或真实 IP 封禁。
- Nginx 默认需有 `http_auth_request_module`；缺模块时插件拒绝部署。首版不支持 Apache。
- 默认 `enabled=false`、`mode=monitor`；安装不修改网站 vhost，也不 reload Nginx。实际宝塔面板、第三方 WAF、CDN 真实 IP、特定站点 rewrite/自定义 location 等仍须目标服务器验证。
- JS PoW 和滑块只提高自动化访问成本，不等于 CAPTCHA 或真人身份认证；高级浏览器自动化仍可能通过。

## 0.2.1-beta1 增量验证（2026-11-30）

- 插件私有模块命名空间导入测试：从面板入口加载后可访问 `CRAWLER_CATALOG`，避免使用其他插件的顶层 `lib` 命名空间。
- Python `compileall`、Shell `bash -n`、内嵌 JavaScript `node --check`、JSON 解析检查通过。
- 自动同步使用本地内存模拟 DB-IP 官方 HTTPS 响应，生成 3,500 条合成 IPv4 区间 CSV.GZ，完整执行下载响应读取、GZIP 校验、SQLite 编译、配置写回、服务重启调用、IPv4 归属查询，通过。
- 重复触发同一月份同步会识别为无需重复下载；实际外网下载、目标宝塔 CentOS 7 环境中的 crond 执行情况未在本次离线测试环境实测。
- 自动更新采用 `/etc/cron.d/btjschallenge-geo-update`，每天 04:17 运行 worker；关闭开关后会移除 cron 计划任务，手动同步接口仍可执行。
- 页面改为五个标签页：总览与策略、地理 IP 库、蜘蛛管理、站点部署、robots 与日志。


## 0.2.1-beta3 站点参数修复验证（2026-11-30）

- 复现原始问题：jQuery 对数组参数默认序列化为 `sites[]` 多值字段，而面板 API 入口仅读取 `sites`，导致后端收到空选择。
- 前端部署和移除请求均改为发送 `JSON.stringify(sites)`。
- 后端新增站点参数归一化：兼容 `sites` JSON 数组、`sites[]` 多值字段、单站点旧式字符串；去除空值并去重。
- 使用合成请求覆盖 JSON 数组、`sites[]` 单值/多值、旧式单站点字符串、重复站点、空参数；通过。
- 使用模拟 Nginx 事务函数验证 `ApplySites` 和 `RemoveSites` 均能收到正确站点列表及 reload 参数；通过。
- 目标 CentOS 7.9 宝塔面板上的真实站点配置备份、`nginx -t`、回滚及 reload 尚需在用户服务器上验证。


## 0.2.1-beta4 UI layout checks

- Confirmed .wrap uses full available width and has no 1500px max-width cap.
- Confirmed desktop panes use a two-column CSS grid, with overview, GeoIP, spider stats, site deployment and operations arranged horizontally.
- Confirmed mobile/tablet breakpoints collapse layouts when usable width is insufficient.
- Confirmed original JavaScript element IDs and onclick entry points remain present.


## 0.2.1-beta5 SQLite 兼容性修复（2026-11-30）

- GeoIP 表结构初始化改为先尝试 `WITHOUT ROWID`；遇到 SQLite `near "WITHOUT": syntax error` 时回退为普通 rowid 表。
- 兼容性回退保留 `family/ip_start/prefix_len` 复合主键与查询索引；DB-IP、GeoLite2 和通用 CIDR 导入共用该建表函数。
- 使用包装连接模拟不支持 `WITHOUT ROWID` 的 SQLite，确认回退表创建成功；使用当前 SQLite 实际执行两种 schema 创建路径。
- 生成 1,205 条合成 DB-IP 区间数据，执行 CSV.GZ 导入、SQLite 完整性检查、记录数读取和 IPv4 查询；通过。
- 本地测试环境 SQLite 版本为 3.46.1；通过模拟旧解析器返回 `near "WITHOUT": syntax error` 验证兼容回退。用户服务器实际 SQLite 版本仍需在目标环境确认。


## 0.2.1-beta9 站点移除与悬空 include 回归（2026-11-30）

- 使用与用户报错相同形式的 `server-btjsc_f9cd2b63.conf` 缺失引用，验证移除前根据 vhost 内 marker/include 实际 route_id 自动重建共享 include，移除后 `nginx -t` 通过。
- 将插件当前 `config.json` route_id 故意改成与 vhost marker 不同，验证仍能识别旧 route_id 并移除对应标记。
- 验证双站点共享 include 时只移除选中站点，另一个站点仍引用且 include 文件不被删除。
- 验证引号 include、无 marker 直接 include、回滚恢复 vhost、回滚后重建 include，以及原始异常信息不会丢失。
- 使用模拟 Nginx 配置检查器完成离线事务回归；尚未在用户 CentOS 7.9 宝塔服务器执行真实 `nginx -t`/reload。


## 0.2.1-beta10 安装脚本权限回归（2026-11-30）

- shell 脚本通过 `bash -n`。
- 静态验证 install.sh 与 uninstall.sh 对 service.sh 均使用 `/bin/bash`，不依赖可执行位。
- ZIP 条目为 install.sh/service.sh/uninstall.sh 设置 Unix 0755 权限；即使导入器丢弃权限，调用方式仍可工作。


## 0.2.4 regression checks

- Python source compilation: passed (`compileall`).
- Challenge JavaScript syntax: passed (`node --check`).
- Admin page inline JavaScript syntax: passed (`node --check`).
- Exclusive verification selection: UI and SaveConfig now use only `verification_mode=pow|slider`; daemon challenge selection returns that mode directly. PoW failure does not call slider escalation; legacy `/escalate` endpoint returns 404.
- Spoofed crawler check: a Googlebot User-Agent outside the configured range remains `verified=false`; a client IP inside the configured test range is marked verified. FCrDNS is a second provider-specific verification path, not a User-Agent allowlist.
- FCrDNS scope: Googlebot, Bingbot and Applebot only. Perplexity/OpenAI/Anthropic depend on their official published IP ranges; no undocumented reverse-DNS suffixes are trusted.
- Network diagnostic: updater maps Errno 101 to an outbound-route/firewall/proxy/mirror diagnostic and continues preserving prior valid snapshots when a source cannot be reached.
- Not tested: actual outbound connectivity, configured domestic mirror availability, real provider snapshots, and Nginx integration on the user's server.
