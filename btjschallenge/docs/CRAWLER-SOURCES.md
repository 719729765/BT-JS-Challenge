# Official crawler IP sources

The Spider panel's **official-source selector** is backed by `lib/security.py` and links directly to each provider's own domain. The official links remain the primary sources. Administrator-configured HTTPS mirrors are only fallback sources for feeds that support automatic JSON updates; they do not replace the official links shown in the selector.

## Official source directory

| Provider / crawler | Official address | Handling |
|---|---|---|
| Google | https://developers.google.com/static/crawling/ipranges/common-crawlers.json | Direct JSON; automatic update + manual import |
| Bing | https://www.bing.com/toolbox/bingbot.json | Direct JSON; automatic update + manual import |
| Apple | https://search.developer.apple.com/applebot.json | Direct JSON; automatic update + manual import |
| DuckDuckGo | https://duckduckgo.com/duckduckbot.json | Direct JSON; automatic update + manual import |
| OpenAI GPTBot | https://openai.com/gptbot.json | Direct JSON; automatic update + manual import |
| OpenAI ChatGPT-User | https://openai.com/chatgpt-user.json | Direct JSON; automatic update + manual import |
| OpenAI OAI-SearchBot | https://openai.com/searchbot.json | Direct JSON; automatic update + manual import |
| OpenAI OAI-AdsBot | https://openai.com/adsbot.json | Direct JSON; automatic update + manual import |
| Anthropic / Claude bots | https://claude.com/crawling/bots.json | Shared direct JSON; manual import applies to ClaudeBot, Claude-User and Claude-SearchBot |
| PerplexityBot | https://www.perplexity.ai/perplexitybot.json | Direct JSON; automatic update + manual import |
| Perplexity-User | https://www.perplexity.ai/perplexity-user.json | Direct JSON; automatic update + manual import |
| CCBot / Common Crawl | https://index.commoncrawl.org/ccbot.json | Direct JSON; automatic update + manual import |
| MistralAI-User | https://mistral.ai/mistralai-user-ips.json | Direct JSON; automatic update + manual import |
| Amazonbot | https://developer.amazon.com/amazonbot/ip-addresses/ | Official HTML page; manual JSON extraction/import |
| Amzn-SearchBot | https://developer.amazon.com/amazonbot/searchbot-ip-addresses/ | Official HTML page; manual JSON extraction/import |
| Amzn-User | https://developer.amazon.com/amazonbot/live-ip-addresses/ | Official HTML page; manual JSON extraction/import |

The Amazon URLs are provider-owned documentation pages rather than raw `.json` endpoints. The automatic updater intentionally does not request them as JSON. Open the selected Amazon page, copy its JSON IP-data block into a `.json` file, and then import that file. The importer accepts the `ip_prefix` key used by the Amzn-SearchBot page as well as `ipv4Prefix` / `ipv6Prefix`.

## Manual download and import

1. Open **蜘蛛与爬虫管理 → 官方 IP 名单下载地址** and select the provider/crawler.
2. Use **打开官方地址** or **复制官方地址**. Save direct JSON responses as a `.json` file. For Amazon, copy the JSON IP-data block from the official page and save only the JSON object as a `.json` file.
3. Copy the file to `/www/server/btjschallenge/data/` on the server.
4. Enter the local filename in **手动导入文件名** and click **导入选中的官方 IP 名单**.
5. The importer checks the selected source against the plugin's built-in official-source catalog, accepts only valid globally routable IPv4/IPv6 CIDRs, stores a local snapshot, and restarts the verification service. The runtime request path never fetches provider data.

Anthropic publishes one shared IP JSON feed. A manual import from that source is applied to the three Anthropic crawler identities already classified by the plugin: ClaudeBot, Claude-User and Claude-SearchBot.

## Automatic update behavior

For direct JSON sources, the updater attempts the official HTTPS URL first, then an administrator-configured HTTPS fallback for that crawler. A valid source must contain a supported range field (`prefixes`, `ranges`, `ip_ranges` or `cidrs`) with public IP prefixes. A failed provider update leaves its previous successful snapshot untouched. The Amazon HTML pages are manual-only and are not treated as machine-readable JSON feeds.

Provider files can change independently. Use each JSON file's `creationTime` (when present) to determine when the provider last published its list; a successful HTTP response does not mean the provider refreshed the underlying ranges recently.

## Authentication and trust boundary

A User-Agent match only classifies a request as a **candidate** crawler. It never independently grants trusted status or a bypass. A request becomes verified only when its client IP matches that crawler's locally stored official provider IP ranges, or when the existing provider-specific forward-confirmed reverse DNS (FCrDNS) mechanism succeeds for Googlebot (`googlebot.com` / `geo.googlebot.com`), Bingbot (`search.msn.com`) or Applebot (`applebot.apple.com`). Other crawlers rely on their imported official IP snapshots. An unverified crawler-looking User-Agent remains subject to `unverified_crawler_policy`.

The plugin does not cryptographically authenticate a manually copied provider file. Administrators should download/copy data only from the exact official domain displayed by the selector. Do not treat an IP range as trusted merely because it appears in an arbitrary third-party mirror.

## Geographic classification is separate

The `CN` / `OV` / `ZZ` geographic result is not crawler authentication. An IP classified as overseas is not automatically a trusted Googlebot, Bingbot, OpenAI crawler, AI crawler, or any other bot. A non-China IP must still pass the crawler-specific verification above.
