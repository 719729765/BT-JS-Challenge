# BT JS Challenge 0.2.5.1（仅校验身份与缓存问题修复）

- 以 0.2.5 原始源码为基准，仅修复验证身份绑定和挑战响应被缓存导致的过期/重复校验问题。
- 新增专用 HttpOnly 浏览器身份 Cookie（`btjsc_id`）；挑战凭证和通行凭证仅绑定该 Cookie，不再硬性绑定 IP 与 User-Agent。
- 挑战 HTML 改为不包含签名挑战令牌的静态外壳；每次由浏览器通过带随机查询参数的 POST 请求动态挑战初始化接口，并设置 `fetch(cache: no-store)`。
- 对 `/challenge/init`、`/verify` 及插件内部验证代理位置明确关闭 Nginx proxy cache，并返回 `Cache-Control: no-store`、`Pragma: no-cache`、`Expires: 0`、`X-Accel-Expires: 0`。
- 修复 Nginx `/verify` 位置未向 Python 服务转发浏览器 Cookie 的问题。
- 保留 IP 维度的频率限制、签名挑战、有效期、一次性使用、防重放、GeoIP、蜘蛛池、区域策略和原有管理界面；不引入后续版本的成语验证或缓存刷新功能。

## 0.2.6（官方蜘蛛 IP 来源与手动导入）

- 蜘蛛管理页新增官方 IP 来源下拉选择，选择后显示官方链接，并可直接打开或复制官方地址。
- 增补 DuckDuckGo、Perplexity-User、CCBot、MistralAI-User 官方 JSON 数据源；官方 JSON 仍作为自动更新主源。
- 新增 Amazonbot、Amzn-SearchBot、Amzn-User 官方入口；Amazon 官方网页标记为手动来源，不会被自动更新器误当成 JSON。
- 新增本地官方名单手动导入入口；校验来源必须匹配内置官方 URL，支持 Anthropic 共享名单和 Amazon 页面 JSON 的 `ip_prefix` 字段。
- 新增 Amzn-SearchBot、Amzn-User 候选 UA 分类；UA 命中仍不会单独获得可信身份。
- 保留官方 IP 快照校验及 Googlebot/Bingbot/Applebot 的 FCrDNS 机制；请求路径不联网拉取名单。

## 0.2.5

- 地理 IP 识别重构为中国大陆优先：本地数据库只保存 CN IPv4/IPv6 网段；命中 CN 为国内，未命中且属于有效公网 IP 则归类为海外（含港澳台）。
- 私有、环回、链路本地、保留地址及数据库不可用时仍归类为未知，不会误判为海外。
- DB-IP Lite、GeoLite2 导入器只写入 CN 网段，避免将全球国家网段全部保存在本地 SQLite。
- 首次打开插件配置时，对旧版全国家 SQLite 执行一次性原子压缩迁移；迁移失败保留原库，不影响现有数据。
- IP 测试结果显示“中国大陆 / 海外公网 IP / 未知”，请求日志内部使用 CN/OV/ZZ 三种状态。
- 蜘蛛真实性验证与地理 IP 判断保持独立；UA 仅用于候选分类，官方 IP 快照或适用爬虫的 FCrDNS 验证仍是获得可信身份的必要条件。
- 无感 JS PoW 与滑块仍为独立二选一模式，不自动升级或互相回退。

## 0.2.4
- 无感 JS PoW 与滑块校验改为互斥独立模式；不再自适应升级、自动回退或混合显示。
- 服务端强制读取 `verification_mode`，旧版自适应配置不再影响挑战选择。
- 禁用旧的 PoW→滑块升级接口，避免客户端绕过模式选择。
- 蜘蛛识别坚持 IP 真实性验证：优先匹配本地官方 IP 网段；仅 Googlebot、Bingbot、Applebot 使用正反向 DNS 双重确认；PerplexityBot、OpenAI、Anthropic 等仅按官方 IP 网段验证。
- User-Agent 命中仅用于识别待验证对象，未验证请求不会获得可信蜘蛛豁免。
- 更新器对 Errno 101 / 网络超时给出可操作诊断；说明服务环境代理变量和备用 HTTPS 镜像要求。

# Changelog

## 0.2.3
- Added administrator-configurable HTTPS mirror/custom JSON sources per crawler.
- Spider updates now try each registered official source first, then its configured fallback URL when the official source fails.
- Added validation for HTTPS URLs and parsed public IPv4/IPv6 CIDR data; failed sources keep the last known-good local snapshot.
- Added a Spider-panel editor for fallback URLs, preserving offline visitor-request verification.

# CHANGELOG

## 0.2.2

- 移除 `btjschallenge` 专用 Linux 用户、用户组、runuser 与 ACL 修复流程，改为宝塔第三方插件通用运行模式。
- 本地验证守护进程由面板/Python 环境直接启动；安装、升级和服务重启不再创建专用账户。
- 新增官方蜘蛛 IP 名单一键更新：从插件登记的官方 HTTPS JSON 来源获取有效公网 CIDR，更新后写入本地 `crawler-ranges.json`。
- 新增每日 04:23 自动更新开关、最近更新状态和失败详情；可随时手动更新。
- 更新采用单次快照原子替换；某个来源更新失败时保留该蜘蛛上次有效数据，不会因单源失败清空旧快照。
- 访客请求阶段仍只读取本地蜘蛛 IP 快照，不联网请求官方站点；不再要求管理员逐个下载、上传和导入文件。

# CHANGELOG

## 0.2.1-beta11

- 修复服务进程误选 root-only 的宝塔 pyenv：安装和启动阶段均以 `btjschallenge` 服务账户实际执行 Python 3.7+ 探测，而不是只用 root 的 `-x` 判断。
- 新增 `repair-python-access.sh`，可选择性地为服务账户授予宝塔 Python 运行时的只读/执行 ACL，不授予写权限、不改属主和传统 mode。
- 安装时在创建计划任务和启动守护进程前验证 Python、SQLite、标准库及插件模块可由服务账户导入；没有可用解释器时明确中止并给出修复命令。
- 保存服务解释器路径到 `/www/server/btjschallenge/python.path`；每次启动重新验证，必要时回退探测其他系统 Python 3.7+。
- 不再因为 root 能访问 `/www/server/panel/pyenv` 就假定专用服务账户也能访问。

## 0.2.1-beta10

- 修复宝塔 ZIP 解包可能丢失 shell 脚本可执行权限的问题。
- install.sh 与 uninstall.sh 均通过 /bin/bash 显式调用 service.sh，不再依赖文件的 +x 权限。
- 安装时自动规范 install.sh、service.sh、uninstall.sh 权限，兼容面板导入与手工解包。

## 0.2.1-beta9

- 修复站点移除/回滚时的悬空 Nginx include：按站点内实际 marker 和 include 路径发现 route_id，不再只依赖当前配置。
- 移除操作前自动修复所有站点中缺失的插件公共 include。
- 移除操作兼容不同 route_id、引号 include 和 markerless managed include。
- 站点移除后不再删除共享 include 文件，避免其他站点仍引用时产生 ENOENT。
- 回滚先恢复 vhost，再修复所有剩余引用的 include；保留原始失败原因，不再出现空错误信息。

## 0.2.1-beta7
- 适配用户提供的 Layui 插件专属模态框布局逻辑，增加延迟重试、Resize、MutationObserver。
- 针对 BT JS Challenge 实际 DOM 类名强制横向 Flex 布局，修复宿主样式覆盖导致的竖长显示。
- 桌面端按可用视口计算弹窗尺寸，优先保证宽高比至少 2:1；窄屏切换紧凑布局。

## 0.2.1-beta6
- 宝塔插件模板片段适配，CSS 改为插件根节点隔离，避免宿主全局样式冲突。
- 增加当前插件 Layui 弹窗宽屏自适应，优先充分利用面板可用宽度。

# Changelog

## 0.2.1-beta5

- 修复部分宝塔/Python 环境导入 DB-IP 时 SQLite 报 `near "WITHOUT": syntax error`：创建 IP 区间表时先尝试 `WITHOUT ROWID`，若 SQLite 引擎不支持则自动回退到普通 rowid 表。
- 回退表保留相同字段、复合主键和查询索引；GeoIP 的 IPv4/IPv6 区间存储、查询与原子替换流程不变。
- 创建临时数据库失败时明确关闭连接并清理临时文件，避免残留不完整数据库。

## 0.2.1-beta4

- 重构管理界面为全宽横向布局，桌面端双列展示，取消 1500px 内容宽度上限。
- GeoIP 状态与导入工具、站点选择与部署操作左右分栏；蜘蛛统计表格采用 2×2 布局。
- 按可用空间自适应，小屏幕保留可读性并自动切换单列。

## 0.2.1-beta3

- 修复站点部署/移除时所选站点未传入后端的问题：前端将站点数组显式 JSON 序列化，后端兼容 `sites` JSON、`sites[]` 多值表单和单站点旧格式。
- 增加空选择和异常参数的明确校验，避免误将参数解析失败表现为“没有选择站点”。
- 保留 beta2 左侧导航、GeoIP 自动更新、模块私有命名空间和原有 Nginx 事务回滚逻辑。

## 0.2.1-beta2

- 将管理界面重构为左侧固定功能导航 + 右侧内容工作区，保留原有五个功能模块与全部操作入口。
- 增加当前页面标题与说明，导航激活状态同步更新；窄屏自动切换为横向滚动导航。
- 统一卡片、表单、按钮、统计块和表格的间距与视觉层级，降低长页面的视觉负担。
- 保留 0.2.1-beta1 的插件私有模块命名空间、地理 IP 自动更新与手动同步逻辑。

## 0.2.1-beta1

- 修复宝塔面板多插件共用顶层 `lib` 包名时可能出现的模块错配；面板入口与守护进程改用插件私有模块命名空间。
- 新增 DB-IP Lite Country 每日检查月度版本、面板手动立即同步、更新状态和错误展示。
- 下载后校验 GZIP 并限制文件大小；SQLite 临时构建、完整性和最小记录数校验通过后原子替换，避免坏数据覆盖旧库。
- 默认每日 04:17 检查；自动更新可关闭，手动同步仍保留。
- 前端改为顶部扁平标签导航，压缩页面纵向长度。

## 0.2.0-beta2

- 将本地国家识别数据库改为 SQLite IP 区间索引，支持 DB-IP Lite Country CSV/CSV.GZ 与 GeoLite2 Country CSV，支持 IPv4/IPv6。
- 不再在 GeoIP 请求路径调用在线 API；导入后只读取本机 SQLite。
- 增加本地官方爬虫 JSON 前缀快照导入与按爬虫计数。
- 增加逐爬虫策略、每 IP 每分钟速率和验证服务并发槽位配置。
- 增加管理员/监控服务 IP 白名单，优先于爬虫和地区规则；限制过宽 CIDR。
- 增加爬虫统计：按类型、国家、站点、URL 聚合，保留 90 天。
- 增加 robots.txt 预览、备份、写入、按标记移除；保留用户手工内容。
- 将 Google-Extended、Applebot-Extended 标记为 robots-only 控制项，不再作为独立 HTTP 蜘蛛。
- 只有登记官方 JSON 来源的爬虫可导入可信 IP 前缀；无官方来源的候选 UA 不允许通过任意本地文件获取可信身份。
- 修正监控模式严格不拦截蜘蛛限额；Googlebot FCrDNS 后缀收紧。
- 扩展宝塔面板 UI，展示本地数据导入、蜘蛛策略、统计和 robots 管理；无官方范围源的爬虫会禁用可信 IP 快照导入。

## 0.1.0-beta1

- 初始独立宝塔插件。
- Nginx auth_request 接入，安装默认仅监控且不改动站点配置。
- 海外 HTML 导航 JS Proof-of-Work 挑战与自适应滑块升级。
- HMAC 签名挑战 token / pass cookie，challenge jti 单次消费。
- GeoLite2 Country CSV 编译为本地 IPv4/IPv6 国家网段数据。
- Googlebot、Bingbot、Applebot 的 FCrDNS 真实性检查。
- AI crawler 与 social preview UA 分类策略和访问日志。
- 站点批量配置备份、nginx -t、失败回滚；reload 需显式确认。
