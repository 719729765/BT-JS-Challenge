# BT JS Challenge 0.2.5.1

> 本包以 0.2.5 原始源码为基准，仅包含校验身份 Cookie 与缓存隔离的 bug 修复；其他功能沿用原版。

# BT JS Challenge 0.2.6

## 0.2.5 地理 IP 识别重构

- 默认只维护中国大陆（ISO CN）IPv4/IPv6 网段；有效公网 IP 命中 CN 为国内，未命中即归类为海外（包括香港、澳门、台湾）。
- 私有、保留、环回、链路本地、格式异常及数据库不可用的 IP 归类为未知，不会因为“未命中 CN”就直接视为海外。
- DB-IP Lite / GeoLite2 原始数据导入时只写入 CN 记录，SQLite 不再保存全球国家网段。
- 已有全国家数据库会在首次打开插件配置时尝试一次性压缩为 CN-only；采用临时库、完整性检查和原子替换，失败时保留旧库。
- 地理 IP 识别与蜘蛛身份验证互相独立。海外归类不能证明某个 UA 是 Googlebot；搜索蜘蛛仍必须匹配官方 IP 快照，或由 Googlebot/Bingbot/Applebot 通过反向 DNS + 正向 DNS 双重确认。
- 无感 JS PoW 与滑块保持独立二选一，服务端按管理员选定模式执行。

## 分类约定

| 内部值 | 含义 | 地区策略 |
|---|---|---|
| `CN` | 中国大陆公网 IP | 国内 |
| `OV` | 未命中 CN 的有效公网 IP | 海外 |
| `ZZ` | 非公网、格式错误、数据库不可用或查询失败 | 未知 |

本方案减少的是本地 SQLite 保存和查询的数据量；DB-IP Lite 官方月度文件本身仍是完整 Country Lite 文件，更新时需要下载并扫描原始文件，再只保留 CN 记录。它不会把全球原始下载流量也缩小为 CN-only。

## 0.2.1-beta10 安装脚本权限修复（2026-11-30）

- 宝塔或 ZIP 解包器可能将 `service.sh` 还原为 0644，导致 `install.sh` 第 71 行直接执行时报 `Permission denied`。
- 安装、卸载脚本改为显式使用 `/bin/bash service.sh`，并在安装时规范 shell 脚本权限。
- 若安装脚本此前因权限失败，现有配置、数据库和站点配置无需删除；修复包升级后重新执行安装即可。

# BT JS Challenge 0.2.1-beta10

## 0.2.1-beta7 更新（Layui 弹窗宽屏布局适配）

- 根据用户提供的已验证 Layui 模态框布局脚本，增加插件专属的弹窗定位、尺寸重试、窗口缩放和 MutationObserver 处理。
- 将脚本选择器适配为 `#btjsc-plugin-root`、`.app-shell`、`.sidebar`、`.workspace`，并通过 `!important` 强制主容器使用横向 Flex 布局，避免宿主面板样式覆盖。
- 桌面端优先保持弹窗宽高比至少 2:1（受视口高度、宽度和弹窗最大宽度约束）；窄屏切换为紧凑导航与单列内容。
- 所有弹窗调整只作用于包含本插件根节点的 Layui layer，不修改宝塔核心文件或其他插件弹窗。

## 0.2.1-beta5 更新

- 修复部分 SQLite 运行时不支持 `WITHOUT ROWID` 导致 DB-IP/GeoLite2/CIDR 导入失败的问题；自动回退为普通 rowid 表，保留复合主键、索引和查询行为。
- 临时数据库初始化失败时清理临时文件，不影响已存在的本地 GeoIP 数据库。

## 0.2.1-beta4 更新

- 管理界面改为全宽工作区，移除 1500px 最大宽度限制，桌面端采用双列工作区。
- 总览策略、GeoIP、蜘蛛统计、站点部署、robots 与日志改为横向分栏，站点选择与部署动作左右并排。
- 小屏设备在空间不足时自动折叠为单列，确保表单可读。


独立宝塔 Linux 面板第三方插件：海外访问自适应 JS/滑块验证、**本地离线中国大陆 IP 识别**、DB-IP Lite 自动月更与手动同步、官方蜘蛛 IP 一键更新及国内 HTTPS 镜像备用源、搜索蜘蛛真实性校验、AI 爬虫分策略、爬虫限速与统计、robots.txt 管理。

> Beta 定位：首版仍仅支持 Nginx。默认 `enabled=false`、`mode=monitor`。安装不会修改网站 vhost，也不会 reload Nginx。请求时不调用在线 GeoIP API；地区识别只查询本机 SQLite：中国大陆 IP 命中 CN，其余有效公网 IP 归类为海外。

## 0.2.1-beta3 更新

- 修复站点批量部署和移除的表单参数传递：前端发送 JSON 站点数组，后端兼容宝塔/jQuery 的 `sites[]` 多值格式。
- 对空站点选择和错误参数类型增加明确提示。

## 0.2.1-beta2 更新

- 修复宝塔面板多插件共用顶层 `lib` 包名时可能发生的模块串用；入口与守护进程改用插件私有模块命名空间。
- 新增 DB-IP Lite Country 自动月更：默认每天 04:17 检查当前月份发布文件，支持插件界面手动立即同步。
- 下载后校验 GZIP、限制下载体积、校验 CSV 导入记录数，并通过临时 SQLite 数据库原子替换，失败时保留旧库。
- 新增自动更新开关、数据库版本、最近同步时间及失败原因展示。
- 管理界面重构为左侧固定导航 + 右侧工作区，窄屏自动切换横向滚动菜单。
- 原有五个功能模块、API 操作和数据库更新能力保持不变。

## 0.2.0-beta2 更新

- 本地国家库升级为 SQLite 区间索引，支持 IPv4/IPv6；兼容 DB-IP Lite Country CSV/CSV.GZ 和用户自行取得的 GeoLite2 Country CSV。
- 增加国家库来源、版本、记录数状态；私有/保留地址按未知地区处理。
- 增加蜘蛛目录与逐爬虫策略：搜索、AI 训练、AI 搜索、用户触发访问、社交预览可分别选择 allow/monitor/challenge/block。
- 增加逐爬虫每 IP 每分钟请求限额与验证服务并发槽位配置。并发值限制的是插件 auth_request 验证服务正在处理的子请求，不是源站完整请求连接数。
- 增加本地导入服务商官方 JSON IP 前缀快照；请求时不联网更新 IP 清单。
- 搜索蜘蛛验证支持导入的本地官方 IP 前缀；Googlebot、Bingbot、Applebot 仍支持 FCrDNS 兜底验证。只伪造 UA 不会获得可信搜索蜘蛛待遇。
- 增加按爬虫、国家、网站、URL 聚合统计（保留 90 天）。
- 增加管理员 IP 和监控服务 IP 白名单；优先于爬虫限速、地区挑战及爬虫策略。白名单 CIDR 不允许过宽网段（IPv4 最小 /16，IPv6 最小 /32）。
- 增加 robots.txt 规则预览、备份写入和仅移除插件管理区块；明确 robots.txt 只是遵循式声明，不是访问控制。
- 修复监控模式在限额较低时可能错误拒绝蜘蛛的问题：监控模式只记录，不执行爬虫限速拦截。
- 自适应验证继续支持低风险无感 JS、风险较高时升级滑块。

## 运行条件

1. 宝塔 Linux 面板第三方插件机制。
2. Python 3.7+。按宝塔第三方插件通用模式，由面板/root 环境运行服务，不创建独立系统账户。
3. Nginx 编译启用了 `http_auth_request_module`（常见编译参数 `--with-http_auth_request_module`）。缺少该模块时插件拒绝部署。
4. 需先导入本地中国大陆 IP 网段数据，才能启用地区挑战。插件不在请求期间调用在线 GeoIP API。
5. Linux `getent` 用于 Googlebot、Bingbot、Applebot 的 PTR/正向 DNS 交叉验证。DNS 无法确认时蜘蛛不被视为可信。
6. 由宝塔面板/root 环境安装与管理；本地验证服务只监听 `127.0.0.1`。

## 安装

在宝塔「软件商店 → 第三方应用 → 导入插件」上传本 ZIP。解压后也可由 root 执行：

```bash
bash install.sh
```

安装只创建 `/www/server/btjschallenge/` 数据目录、专用系统用户并启动本地验证服务；**不会改站点 vhost、不会启用挑战、不会 reload Nginx**。

## 海外 IP 本地化数据库

### 推荐：DB-IP Lite Country

下载页：<https://db-ip.com/db/download/ip-to-country-lite>

新版默认开启 DB-IP Lite 自动检查：每天 04:17 检查 DB-IP 当月发布文件，有新版本时自动下载并重建 SQLite。导入 GeoLite2 后会自动关闭 DB-IP 定时更新，以免在用户未确认时切换数据提供方。也可以在插件「地理 IP 库」标签页点击「立即检查并同步」手动触发；关闭自动更新后，手动同步仍可使用。后台会尝试当前月份及最近两个月的官方文件地址。

如需离线导入，也可选 CSV，下载后将 `.csv.gz` 文件复制到：

```text
/www/server/btjschallenge/data/
```

然后在插件页面「地理 IP 库」填写文件名，例如 `dbip-country-lite-2026-11.csv.gz`，点击导入。插件会将原始 CSV 编译为本地 SQLite：

```text
/www/server/btjschallenge/data/country-ranges.sqlite3
```

DB-IP Lite CSV 的列为 `ip_start, ip_end, country`，覆盖 IPv4 与 IPv6。该数据库按月发布、Lite 版本覆盖和准确度低于商业版；国家识别属于 IP 地理归属估计，不保证等于用户真实所在地。

**许可与署名：** DB-IP Lite 使用 CC BY 4.0。后台数据库卡片展示了要求的署名链接：<https://db-ip.com>。如果你复制或重新分发该数据，也必须遵守 CC BY 4.0 的署名要求。许可说明：<https://db-ip.com/db/lite.php>。

插件包不内嵌第三方 IP 数据库原文件。自动同步会从 DB-IP 官方月度下载域名取得 CSV.GZ；手动导入时也可从官方页面下载后复制到服务器 data 目录。数据会编译成带索引的本机 SQLite，导入后每次请求只查本机 SQLite，**不会访问 DB-IP 在线 API**。离线国家库缺失或查询结果未知时，按“未知地区 IP 策略”处理，不会伪造国家归属。

### 可选：GeoLite2 Country

将用户自行取得且获许可的以下三个 CSV 放入同一 `data` 目录：

- `GeoLite2-Country-Blocks-IPv4.csv`
- `GeoLite2-Country-Blocks-IPv6.csv`
- `GeoLite2-Country-Locations-en.csv`

然后在展开的 GeoLite2 导入区填写文件名并导入。请自行遵守 MaxMind 许可条款。

## 启用流程

1. 在「地理 IP 库」点击立即同步（推荐 DB-IP Lite），或导入 GeoLite2 Country CSV，检查状态显示记录数大于 0。
2. 用 8.8.8.8、1.1.1.1、一个 IPv6 地址以及自己的服务器出口 IP 测试归属地；私有/保留 IP 显示 `ZZ`。
3. 先保持监控模式，观察访问日志及蜘蛛统计。
4. 配置各类蜘蛛策略、逐爬虫速率、验证服务并发槽位和管理员/监控 IP 白名单。
5. 在「蜘蛛与爬虫」中点击「立即更新官方蜘蛛 IP 名单」，或开启每天 04:23 自动更新；若官方源网络失败，可通过官方地址下拉选择手动下载并导入，运行时只读取本地快照。
6. 选择一个测试站点部署。部署前会备份 vhost 并运行 `nginx -t`；默认不 reload。
7. 人工检查配置，单独 reload 后确认 Nginx 进程已加载集成，再启用海外挑战。

## 蜘蛛识别与验证

### 信任原则

- User-Agent 只能用来初步分类，**不能单独作为免验证凭据**。
- 若导入的本地官方 IP 前缀匹配，标记为 `official_ip_range`。
- 若无 IP 前缀快照，Googlebot、Bingbot、Applebot 可使用 PTR + 正向 DNS 回查作为兜底。Googlebot PTR 只接受 `googlebot.com` 与 `geo.googlebot.com` 域名后缀。
- 百度、Yandex 等没有内置 FCrDNS 的类型必须通过其官方 IP 快照验证；DuckDuckBot 现支持官方 IP JSON 快照。未导入对应本地可信 IP 快照时，仍按未验证蜘蛛策略处理。
- 官方范围会变化；爬虫官方 IP JSON 快照现支持后台一键手动更新与每日自动更新。请求路径不会联网更新爬虫 IP 清单。

### 官方 IP 来源与手动导入

「蜘蛛与爬虫管理」现在提供官方来源下拉选择。选择厂商／爬虫后会显示官方地址，并可直接打开或复制。官方数据源为主源；对于支持自动更新的 JSON，插件先请求官方地址，失败后才请求管理员配置的 HTTPS 备用源。官方网页型来源（Amazon 三项）不会被错误地当作 JSON 自动抓取。

当前官方来源包括：

- Google：<https://developers.google.com/static/crawling/ipranges/common-crawlers.json>
- Bing：<https://www.bing.com/toolbox/bingbot.json>
- Apple：<https://search.developer.apple.com/applebot.json>
- DuckDuckGo：<https://duckduckgo.com/duckduckbot.json>
- OpenAI GPTBot：<https://openai.com/gptbot.json>
- OpenAI ChatGPT-User：<https://openai.com/chatgpt-user.json>
- OpenAI OAI-SearchBot：<https://openai.com/searchbot.json>
- OpenAI OAI-AdsBot：<https://openai.com/adsbot.json>
- Anthropic（Claude 系列）：<https://claude.com/crawling/bots.json>
- PerplexityBot：<https://www.perplexity.ai/perplexitybot.json>
- Perplexity-User：<https://www.perplexity.ai/perplexity-user.json>
- CCBot：<https://index.commoncrawl.org/ccbot.json>
- MistralAI-User：<https://mistral.ai/mistralai-user-ips.json>
- Amazonbot：<https://developer.amazon.com/amazonbot/ip-addresses/>
- Amzn-SearchBot：<https://developer.amazon.com/amazonbot/searchbot-ip-addresses/>
- Amzn-User：<https://developer.amazon.com/amazonbot/live-ip-addresses/>

自动更新失败时，可从下拉框打开官方地址并手动保存。JSON 直链直接保存为 `.json`；Amazon 是官方 HTML 页面，需要复制页面中的 JSON IP 数据代码块并保存为 `.json`。然后将文件放入服务器 `/www/server/btjschallenge/data/`，在下拉框选中同一来源、填写文件名并点击「导入选中的官方 IP 名单」。Anthropic 的共享名单会一并应用到 ClaudeBot、Claude-User 与 Claude-SearchBot。手动导入同样只接受目录中登记的官方来源，并校验全局可路由 IP/CIDR。

自动更新成功或手动导入后，前缀保存为本地快照；访客请求只查询本地快照，不向厂商站点发起请求。Amazon 官方网页型来源仅支持上述手动导入流程。

信任规则不变：**User-Agent 只是候选分类，不是身份证明。** 爬虫必须命中本地官方 IP 网段，或由 Googlebot、Bingbot、Applebot 通过反向 DNS + 正向 DNS 双重确认，才会获得可信身份。伪造 UA、海外 IP 分类或任意自定义来源均不能单独绕过验证。

## 0.2.4: exclusive challenge mode and crawler authenticity

Choose exactly one challenge mode in the strategy page: `pow` (automatic JS proof-of-work) or `slider` (interactive slider). The server enforces this selection. A failed PoW attempt does not switch to slider.

Crawler User-Agent matching only identifies which verification method to run. It is never proof of identity. The client IP must match the local provider IP snapshot, or pass provider-documented forward-confirmed reverse DNS where supported (Googlebot, Bingbot, Applebot). Perplexity, OpenAI and Anthropic crawlers require their published IP ranges. Unverified spoofed crawler UAs do not receive trusted-crawler exemptions.

On mainland servers, `[Errno 101] Network is unreachable` indicates outbound routing/connectivity trouble. Configure outbound network access, a service-level HTTPS_PROXY, or an administrator-controlled HTTPS mirror. The previous valid IP snapshot is retained if refresh fails.
