# BT JS Challenge 0.1.0-beta1 — 离线测试记录

## 已完成

- Python 源码编译检查：通过（容器 Python 3.13）。
- Shell 脚本语法检查：通过（`install.sh`、`uninstall.sh`、`service.sh`）。
- 前端挑战 JS 与面板内联 JS 语法检查：通过（Node.js 22）。
- 本地验证服务端到端：首次 HTML 导航挑战、PoW 验证、签发 Cookie、凭证放行、挑战令牌重放拒绝，全部通过。
- 真实 Nginx 请求链：在 Nginx 1.26.3（已编译 `http_auth_request_module`）中实测挑战、JS 验证、Cookie 放行，全部通过。
- 请求兼容性：CSS 静态资源正常返回；无凭证的首次 POST/API 返回 403；原站自身 401 不会被错误替换为挑战页面，测试通过。
- 配置事务：多站点注入、移除恢复原始文件、`nginx -t` 失败回滚、reload 失败回滚，测试通过。
- 安全补充：每 IP 挑战频率限制、验证提交频率限制、非法编码签名令牌拒绝，测试通过。

## 测试边界

- 测试是在隔离容器中的 Nginx 1.26.3 完成，不等于已在用户的宝塔服务器或所有宝塔 Nginx 构建上验证。
- 需目标 Nginx 编译或加载 `http_auth_request_module`；缺少该模块时插件会拒绝部署。
- 尚未验证第三方 Nginx WAF、复杂 rewrite/return、特殊 location include、CDN 回源和 TLS 终止组合。请先在单一测试站点验证。
- 本插件第一版只支持 Nginx，不支持 Apache。
- GeoLite2 Country 数据库由用户自行获取并导入；未捆绑或自动下载数据库。
- 内置可信搜索蜘蛛校验目前仅包括 Googlebot、Bingbot、Applebot 的 PTR + 正向 DNS 回查。其他蜘蛛不会仅凭 User-Agent 自动免验证。
- JS Proof-of-Work 不是 CAPTCHA，也不能证明真人身份；能运行浏览器自动化的机器人仍可能通过。
