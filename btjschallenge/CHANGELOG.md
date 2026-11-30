# Changelog

## 0.1.0-beta1

- 初始独立宝塔插件。
- Nginx auth_request 接入，安装默认仅监控且不改动站点配置。
- 海外 HTML 导航 JS Proof-of-Work 挑战。
- HMAC 签名挑战 token / pass cookie，challenge jti 单次消费。
- GeoLite2 Country CSV 编译为本地 IPv4/IPv6 CIDR 数据。
- Googlebot、Bingbot、Applebot 的 FCrDNS 真实性检查。
- AI crawler 与 social preview UA 分类策略和访问日志。
- 站点批量配置备份、nginx -t、失败回滚；reload 需显式确认。

- 增加每 IP 挑战签发与验证提交速率限制；令牌校验拒绝非法编码；DNS 失败缓存缩短；修正社交预览 monitor 文案，明确其继续遵循地区策略。
