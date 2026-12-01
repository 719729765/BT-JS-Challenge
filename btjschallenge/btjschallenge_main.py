#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Baota panel plugin entrypoint: btjschallenge_main.py"""
import csv
import glob
import json
import secrets
import os
import re
import shutil
import subprocess
import sys
import time

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = '/www/server/btjschallenge'
CONFIG = os.path.join(ROOT, 'config.json')
DEFAULTS = os.path.join(PLUGIN_DIR, 'config.default.json')
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

# Avoid collisions with other Baota plugins that also import a top-level `lib`
# package.  The panel keeps modules in sys.modules for the lifetime of its worker.
import importlib
import types
_PRIVATE_LIB = 'btjschallenge_plugin_lib'
if _PRIVATE_LIB not in sys.modules:
    _pkg = types.ModuleType(_PRIVATE_LIB)
    _pkg.__path__ = [os.path.join(PLUGIN_DIR, 'lib')]
    sys.modules[_PRIVATE_LIB] = _pkg
_SECURITY_MODULE = _PRIVATE_LIB + '.security'
_SECURITY_ALREADY_LOADED = _SECURITY_MODULE in sys.modules
security_lib = importlib.import_module(_SECURITY_MODULE)
if _SECURITY_ALREADY_LOADED:
    security_lib = importlib.reload(security_lib)
_NGINX_MODULE = _PRIVATE_LIB + '.nginx'
_NGINX_ALREADY_LOADED = _NGINX_MODULE in sys.modules
nginx_lib = importlib.import_module(_NGINX_MODULE)
if _NGINX_ALREADY_LOADED:
    nginx_lib = importlib.reload(nginx_lib)
GeoDatabase = security_lib.GeoDatabase
CRAWLER_CATALOG = security_lib.CRAWLER_CATALOG
import_geolite_csv = security_lib.import_geolite_csv
import_dbip_csv = security_lib.import_dbip_csv
compact_geo_database_cn = security_lib.compact_geo_database_cn
import_crawler_ranges = security_lib.import_crawler_ranges


class btjschallenge_main(object):
    def __init__(self):
        if not os.path.isdir(ROOT):
            os.makedirs(ROOT, mode=0o750, exist_ok=True)
        if not os.path.isfile(CONFIG):
            self._write_config(self._default_config())

    @staticmethod
    def _arg(get, key, default=None):
        if isinstance(get, dict):
            return get.get(key, default)
        return getattr(get, key, default)

    @staticmethod
    def _resp(ok, data=None, msg=''):
        return {'status': bool(ok), 'data': data, 'msg': str(msg or '')}

    def _default_config(self):
        with open(DEFAULTS, 'r', encoding='utf-8') as fh:
            cfg = json.load(fh)
        if not cfg.get('secret'):
            cfg['secret'] = secrets.token_hex(32)
        if not cfg.get('route_id') or cfg.get('route_id') == 'btjsc':
            cfg['route_id'] = 'btjsc_' + secrets.token_hex(4)
        return cfg

    def _load_config(self):
        try:
            with open(CONFIG, 'r', encoding='utf-8') as fh:
                cfg = json.load(fh)
            if not isinstance(cfg, dict):
                raise ValueError('配置格式错误')
            auto_update_was_configured = 'geo_auto_update' in cfg
            try:
                with open(DEFAULTS, 'r', encoding='utf-8') as defaults_fh:
                    defaults = json.load(defaults_fh)
                for key, value in defaults.items():
                    cfg.setdefault(key, value)
            except Exception:
                pass
            # Preserve an existing MaxMind/GeoLite2 choice on upgrade; automatic
            # DB-IP sync should not silently replace a different data provider.
            if not auto_update_was_configured and 'geolite2' in str(cfg.get('geo_source', '')).lower():
                cfg['geo_auto_update'] = False
            return cfg
        except Exception:
            return self._default_config()

    def _write_config(self, cfg):
        os.makedirs(ROOT, mode=0o750, exist_ok=True)
        tmp = CONFIG + '.tmp.' + str(os.getpid())
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, CONFIG)

    def _geo(self, cfg=None):
        cfg = cfg or self._load_config()
        return GeoDatabase(cfg.get('geo_csv', os.path.join(ROOT, 'data', 'country-cidrs.csv')))

    def _service_script(self, action):
        path = os.path.join(PLUGIN_DIR, 'service.sh')
        if action not in ('start', 'stop', 'restart', 'status'):
            raise ValueError('不支持的服务操作')
        p = subprocess.run(['/bin/bash', path, action], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=25, check=False)
        return p.returncode == 0, (p.stdout or '').strip()

    @staticmethod
    def _read_health(port):
        import urllib.request
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/health' % int(port), timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def GetStatus(self, get):
        cfg = self._load_config()
        geo = self._geo(cfg)
        geo_ready = geo.ready()
        site_list = nginx_lib.list_sites()
        route = cfg.get('route_id', 'btjsc')
        deployed = []
        for site in site_list:
            try:
                with open(site['path'], 'r', encoding='utf-8', errors='ignore') as fh:
                    if '# BEGIN BTJSC-%s' % route in fh.read():
                        deployed.append(site['name'])
            except Exception:
                pass
        service_ok = self._read_health(cfg.get('listen_port', 18372))
        module_ok = nginx_lib.auth_request_available()
        return self._resp(True, {
            'version': '0.2.5', 'enabled': bool(cfg.get('enabled')), 'mode': cfg.get('mode'),
            'service_running': service_ok, 'geo_db_ready': geo_ready,
            'geo_csv': cfg.get('geo_csv'), 'geo_records': geo.record_count if geo_ready else 0,
            'geo_release': cfg.get('geo_release', ''), 'geo_source': cfg.get('geo_source', 'local-import'),
            'geo_auto_update': bool(cfg.get('geo_auto_update', True)),
            'geo_last_update': cfg.get('geo_last_update', ''),
            'geo_last_update_status': cfg.get('geo_last_update_status', ''),
            'geo_last_error': cfg.get('geo_last_error', ''),
            'geo_cron_installed': self._ensure_geo_cron(bool(cfg.get('geo_auto_update', True))),
            'crawler_range_counts': security_lib.CrawlerRangeDB(cfg.get('crawler_ranges_path', '')).counts(),
            'nginx_available': bool(nginx_lib.nginx_binary()), 'auth_request_module': module_ok,
            'nginx_test': nginx_lib.nginx_test()[0] if nginx_lib.nginx_binary() else False,
            'sites_total': len(site_list), 'sites_deployed': deployed,
            'nginx_in_memory': nginx_lib.route_loaded(route),
            'cookie_ttl_hours': round(float(cfg.get('cookie_ttl_seconds', 43200)) / 3600, 1),
            'ai_bot_policy': cfg.get('ai_bot_policy'), 'social_bot_policy': cfg.get('social_bot_policy'),
            'challenge_non_cn': cfg.get('challenge_non_cn'), 'excluded_countries': cfg.get('excluded_countries', []),
            'verification_mode': cfg.get('verification_mode', 'pow')
        }, '状态已读取')

    def GetConfig(self, get):
        cfg = self._load_config()
        # One-time, admin-page-triggered migration for existing full-country DBs.
        # Never perform a large database rewrite in the visitor request path.
        if not cfg.get('geo_cn_only_migrated'):
            geo_path = str(cfg.get('geo_csv', '') or '')
            if geo_path and os.path.isfile(geo_path) and geo_path.lower().endswith(('.sqlite', '.sqlite3', '.db')):
                try:
                    retained = compact_geo_database_cn(geo_path)
                    if retained > 0:
                        cfg['geo_cn_only_migrated'] = True
                        cfg['geo_last_update_status'] = '已切换为中国大陆 IP 专用库（保留 %s 条区间）' % retained
                        cfg['geo_last_error'] = ''
                        self._write_config(cfg)
                except Exception as exc:
                    cfg['geo_last_error'] = ('中国大陆 IP 数据库迁移失败：' + str(exc))[:1000]
                    try:
                        self._write_config(cfg)
                    except Exception:
                        pass
        safe = dict(cfg)
        safe['secret'] = '已设置' if cfg.get('secret') else '未设置'
        return self._resp(True, safe)

    def SaveConfig(self, get):
        cfg = self._load_config()
        mode = str(self._arg(get, 'mode', cfg.get('mode', 'monitor')))
        if mode not in ('monitor', 'challenge'):
            return self._resp(False, msg='模式只能是 monitor 或 challenge')
        challenge_non_cn = str(self._arg(get, 'challenge_non_cn', '1' if cfg.get('challenge_non_cn') else '0')) in ('1', 'true', 'True', 'on')
        try:
            ttl_hours = int(self._arg(get, 'cookie_ttl_hours', round(cfg.get('cookie_ttl_seconds', 43200) / 3600)))
            difficulty = int(self._arg(get, 'pow_difficulty', cfg.get('pow_difficulty', 17)))
            verification_mode = str(self._arg(get, 'verification_mode', cfg.get('verification_mode', 'pow'))).strip().lower()
        except Exception:
            return self._resp(False, msg='有效期或挑战难度格式错误')
        if ttl_hours < 1 or ttl_hours > 168:
            return self._resp(False, msg='通行凭证有效期必须为 1–168 小时')
        if difficulty < 12 or difficulty > 22:
            return self._resp(False, msg='计算挑战难度必须为 12–22')
        if verification_mode not in ('pow', 'slider'):
            return self._resp(False, msg='验证模式只能选择无感 JS 或滑块')
        ai_policy = str(self._arg(get, 'ai_bot_policy', cfg.get('ai_bot_policy', 'challenge')))
        social_policy = str(self._arg(get, 'social_bot_policy', cfg.get('social_bot_policy', 'monitor')))
        unknown_policy = str(self._arg(get, 'unknown_country_policy', cfg.get('unknown_country_policy', 'monitor')))
        valid_policies = ('allow', 'monitor', 'challenge', 'block')
        if ai_policy not in valid_policies or social_policy not in valid_policies or unknown_policy not in valid_policies:
            return self._resp(False, msg='爬虫和未知地区策略值不合法')
        excluded_raw = self._arg(get, 'excluded_countries', ','.join(cfg.get('excluded_countries', ['CN'])))
        if isinstance(excluded_raw, (list, tuple)):
            excluded = [str(x).strip().upper() for x in excluded_raw]
        else:
            excluded = [x.strip().upper() for x in str(excluded_raw).split(',') if x.strip()]
        if any(not re.match(r'^[A-Z]{2}$', x) for x in excluded) or len(excluded) > 100:
            return self._resp(False, msg='国家代码必须是两位 ISO 国家代码')
        if mode == 'challenge' and challenge_non_cn and not self._geo(cfg).ready():
            return self._resp(False, msg='未加载有效国家网段库，不能启用海外挑战。请先导入 GeoLite2 Country CSV。')
        cfg.update({
            'mode': mode, 'enabled': (False if mode == 'monitor' else bool(cfg.get('enabled'))), 'challenge_non_cn': challenge_non_cn,
            'excluded_countries': sorted(set(excluded)), 'cookie_ttl_seconds': ttl_hours * 3600,
            'pow_difficulty': difficulty, 'ai_bot_policy': ai_policy,
            'social_bot_policy': social_policy, 'unknown_country_policy': unknown_policy,
            'verification_mode': verification_mode,
            # Legacy flags are forced off so an old adaptive setting cannot
            # silently re-enable mixed PoW-to-slider escalation.
            'adaptive_verification': False,
            'slider_enabled': verification_mode == 'slider'
        })
        try:
            self._write_config(cfg)
            self._service_script('restart')
            return self._resp(True, {'mode': mode, 'geo_db_ready': self._geo(cfg).ready()}, '配置已保存；Nginx 行为仍需明确部署和 reload 后生效。')
        except Exception as exc:
            return self._resp(False, msg='保存失败：' + str(exc))

    def SetProtection(self, get):
        cfg = self._load_config()
        enabled = str(self._arg(get, 'enabled', '0')) == '1'
        if enabled:
            if cfg.get('mode') != 'challenge' or not cfg.get('challenge_non_cn'):
                return self._resp(False, msg='请先保存“海外 JS 挑战”模式及海外地区策略。')
            if not self._geo(cfg).ready():
                return self._resp(False, msg='未加载有效国家网段数据库，拒绝启用。')
            if not nginx_lib.auth_request_available():
                return self._resp(False, msg='当前 Nginx 缺少 http_auth_request_module。')
            route = cfg.get('route_id', 'btjsc')
            deployed = []
            for site in nginx_lib.list_sites():
                try:
                    with open(site['path'], 'r', encoding='utf-8', errors='ignore') as fh:
                        if '# BEGIN BTJSC-%s' % route in fh.read():
                            deployed.append(site['name'])
                except Exception:
                    pass
            if not deployed:
                return self._resp(False, msg='尚未部署任何站点。请先部署至少一个站点并确认 Nginx 已加载配置。')
            if not nginx_lib.route_loaded(route):
                return self._resp(False, msg='站点配置尚未加载到 Nginx 进程。请先单独执行 nginx -t 并 reload，然后再启用保护。')
        cfg['enabled'] = enabled
        try:
            self._write_config(cfg)
            ok, output = self._service_script('restart')
            if not ok:
                return self._resp(False, {'output': output}, '服务重启失败，保护状态可能未更新')
            return self._resp(True, {'enabled': enabled}, '海外 JS 挑战已启用' if enabled else '海外 JS 挑战已关闭（立即放行）')
        except Exception as exc:
            return self._resp(False, msg='设置保护状态失败：' + str(exc))

    def GetSites(self, get):
        return self._resp(True, nginx_lib.list_sites())

    @staticmethod
    def _parse_site_names(get):
        """Read selected sites from Baota form data and normalize to a list.

        jQuery serializes a JavaScript array as repeated ``sites[]`` fields by
        default.  Other callers may send a JSON string under ``sites``.  Accept
        both formats so panel request parsing differences cannot silently turn
        a valid selection into an empty list.
        """
        raw = None

        # Werkzeug-like MultiDict / Baota request wrappers can expose getlist.
        getlist = getattr(get, 'getlist', None)
        if callable(getlist):
            for key in ('sites', 'sites[]'):
                try:
                    values = getlist(key)
                except Exception:
                    values = None
                if values:
                    raw = values if len(values) > 1 else values[0]
                    break

        if raw is None:
            if isinstance(get, dict):
                raw = get.get('sites')
                if raw is None:
                    raw = get.get('sites[]')
            else:
                raw = getattr(get, 'sites', None)
                if raw is None:
                    raw = getattr(get, 'sites[]', None)
                if raw is None:
                    getter = getattr(get, 'get', None)
                    if callable(getter):
                        try:
                            raw = getter('sites', None)
                        except Exception:
                            raw = None
                        if raw is None:
                            try:
                                raw = getter('sites[]', None)
                            except Exception:
                                raw = None

        if raw is None:
            return []
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8', errors='strict')
        if isinstance(raw, str):
            raw = raw.strip()
            if not raw:
                return []
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                # Backward-compatible single-site form value.
                raw = [raw]
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple, set)):
            raise ValueError('站点参数必须是数组或 JSON 数组')

        sites = []
        seen = set()
        for item in raw:
            if not isinstance(item, str):
                raise ValueError('站点名称必须是字符串')
            name = item.strip()
            if not name:
                continue
            if name not in seen:
                seen.add(name)
                sites.append(name)
        return sites

    def PreviewNginx(self, get):
        cfg = self._load_config()
        try:
            snippet = nginx_lib.build_server_snippet(cfg)
            snippet = snippet.replace(cfg.get('secret', ''), '***MASKED***')
            return self._resp(True, {'auth_request_module': nginx_lib.auth_request_available(),
                                     'snippet': snippet, 'nginx_test': nginx_lib.nginx_test()})
        except Exception as exc:
            return self._resp(False, msg=str(exc))

    def ApplySites(self, get):
        cfg = self._load_config()
        if cfg.get('mode') == 'challenge' and cfg.get('challenge_non_cn') and not self._geo(cfg).ready():
            return self._resp(False, msg='未加载地区数据库，拒绝部署海外挑战规则。')
        try:
            sites = self._parse_site_names(get)
            if not sites:
                raise ValueError('请选择至少一个站点（未收到有效的站点选择参数）')
            reload_after = str(self._arg(get, 'reload', '0')) == '1'
            result = nginx_lib.apply_sites(sites, cfg, reload_after=reload_after)
            return self._resp(True, result, '站点配置部署成功' + ('并已 reload' if reload_after else '；尚未 reload'))
        except Exception as exc:
            return self._resp(False, msg='部署失败（已尝试回滚）：' + str(exc))

    def RemoveSites(self, get):
        cfg = self._load_config()
        try:
            sites = self._parse_site_names(get)
            if not sites:
                raise ValueError('请选择至少一个站点（未收到有效的站点选择参数）')
            reload_after = str(self._arg(get, 'reload', '0')) == '1'
            result = nginx_lib.remove_sites(sites, cfg, reload_after=reload_after)
            return self._resp(True, result, '站点集成已移除' + ('并已 reload' if reload_after else '；尚未 reload'))
        except Exception as exc:
            return self._resp(False, msg='移除失败（已尝试回滚）：' + str(exc))

    def ReloadNginx(self, get):
        if str(self._arg(get, 'confirm', '0')) != '1':
            return self._resp(False, msg='请明确确认 reload=1')
        ok, output = nginx_lib.nginx_reload()
        return self._resp(ok, {'output': output}, 'Nginx 已 reload' if ok else 'Nginx reload 失败')

    def SetService(self, get):
        action = str(self._arg(get, 'operation', 'status'))
        ok, output = self._service_script(action)
        return self._resp(ok, {'output': output}, '服务操作完成' if ok else '服务操作失败')

    def ImportGeoLiteCSV(self, get):
        data_dir = os.path.realpath(os.path.join(ROOT, 'data'))
        names = []
        for key in ('blocks4', 'blocks6', 'locations'):
            name = str(self._arg(get, key, '') or '').strip()
            if not name or os.path.basename(name) != name or not name.endswith('.csv'):
                return self._resp(False, msg=key + ' 必须填写 data 目录内的 CSV 文件名')
            candidate = os.path.join(data_dir, name)
            path = os.path.realpath(candidate)
            if os.path.islink(candidate) or not path.startswith(data_dir + os.sep) or not os.path.isfile(path):
                return self._resp(False, msg='找不到文件或拒绝符号链接：' + name)
            names.append(path)
        output = os.path.join(data_dir, 'country-ranges.sqlite3')
        try:
            count = import_geolite_csv(names[:2], names[2], output)
            os.chmod(output, 0o640)
            cfg = self._load_config()
            cfg['geo_csv'] = output
            cfg['geo_source'] = 'GeoLite2 Country (China mainland ranges only)'
            cfg['geo_release'] = ','.join(names)[:500]
            cfg['geo_cn_only_migrated'] = True
            cfg['geo_auto_update'] = False
            self._ensure_geo_cron(False)
            self._write_config(cfg)
            self._service_script('restart')
            return self._resp(True, {'records': count, 'path': output}, '中国大陆 IP 网段库导入成功')
        except Exception as exc:
            return self._resp(False, msg='导入失败：' + str(exc))

    def CheckIP(self, get):
        ip = str(self._arg(get, 'ip', '')).strip()
        try:
            import ipaddress
            ip = str(ipaddress.ip_address(ip))
        except Exception:
            return self._resp(False, msg='IP 地址格式不合法')
        cfg = self._load_config()
        geo = self._geo(cfg)
        if not geo.ready():
            return self._resp(False, {'ip': ip, 'country': 'ZZ', 'label': '未知/未加载地区网段库'}, '未加载地区网段库')
        country = geo.lookup(ip)
        label = {'CN': '中国大陆', 'OV': '海外公网 IP', 'ZZ': '未知/不可识别'}.get(country, country)
        return self._resp(True, {'ip': ip, 'country': country, 'label': label})

    @staticmethod
    def _validate_ip_list(raw, label, limit=1000):
        import ipaddress
        if isinstance(raw, str):
            values = [x.strip() for x in re.split(r'[,\n;]+', raw) if x.strip()]
        elif isinstance(raw, (list, tuple)):
            values = [str(x).strip() for x in raw if str(x).strip()]
        else:
            raise ValueError(label + ' 必须是文本或数组')
        if len(values) > limit:
            raise ValueError(label + ' 条目过多')
        result = []
        for value in values:
            try:
                item = ipaddress.ip_network(value, strict=False)
                min_prefix = 16 if item.version == 4 else 32
                if item.prefixlen < min_prefix:
                    raise ValueError('网络范围过大')
                result.append(str(item))
            except Exception:
                raise ValueError(label + ' 中存在无效 IP/CIDR：' + value[:80])
        return sorted(set(result))

    def GetSpiderConfig(self, get):
        cfg = self._load_config()
        ranges = security_lib.CrawlerRangeDB(cfg.get('crawler_ranges_path', '')).counts()
        rows = []
        policies = cfg.get('crawler_policies') or {}
        rates = cfg.get('crawler_rate_limits') or {}
        concurrency = cfg.get('crawler_concurrency_limits') or {}
        for crawler_id, spec in CRAWLER_CATALOG.items():
            rows.append({
                'id': crawler_id, 'name': spec['name'], 'kind': spec['kind'],
                'source_url': spec.get('url', ''), 'policy': policies.get(crawler_id, 'monitor'),
                'rate_per_minute': int(rates.get(crawler_id, cfg.get('crawler_rate_default_per_minute', 120))),
                'concurrency': int(concurrency.get(crawler_id, cfg.get('crawler_concurrency_default', 12))),
                'official_prefixes': int(ranges.get(crawler_id, 0))
            })
        return self._resp(True, {
            'crawlers': rows,
            'unverified_crawler_policy': cfg.get('unverified_crawler_policy', 'challenge'),
            'crawler_rate_default_per_minute': cfg.get('crawler_rate_default_per_minute', 120),
            'crawler_concurrency_default': cfg.get('crawler_concurrency_default', 12),
            'admin_ips': cfg.get('admin_ips', []), 'monitor_ips': cfg.get('monitor_ips', []),
            'allow_unverified_social': bool(cfg.get('allow_unverified_social', False)),
            'range_path': cfg.get('crawler_ranges_path', ''),
            'auto_update': bool(cfg.get('crawler_auto_update', True)),
            'last_update': cfg.get('crawler_last_update', ''),
            'last_update_status': cfg.get('crawler_last_update_status', '尚未更新'),
            'last_error': cfg.get('crawler_last_error', ''),
            'source_overrides': cfg.get('crawler_source_overrides', {}),
            'source_overrides_text': '\n'.join('%s=%s' % (k, v) for k, v in sorted((cfg.get('crawler_source_overrides') or {}).items())),
            'official_sources': security_lib.OFFICIAL_CRAWLER_SOURCES,
            'cron_installed': self._ensure_crawler_cron(bool(cfg.get('crawler_auto_update', True)))
        })

    def SaveSpiderConfig(self, get):
        cfg = self._load_config()
        policies_raw = self._arg(get, 'crawler_policies', '{}')
        rates_raw = self._arg(get, 'crawler_rate_limits', '{}')
        conc_raw = self._arg(get, 'crawler_concurrency_limits', '{}')
        try:
            policies = json.loads(policies_raw) if isinstance(policies_raw, str) else policies_raw
            rates = json.loads(rates_raw) if isinstance(rates_raw, str) else rates_raw
            concurrency = json.loads(conc_raw) if isinstance(conc_raw, str) else conc_raw
            if not all(isinstance(x, dict) for x in (policies, rates, concurrency)):
                raise ValueError('爬虫策略、速率、并发配置必须是 JSON 对象')
            known = set(CRAWLER_CATALOG)
            if any(k not in known for k in policies) or any(k not in known for k in rates) or any(k not in known for k in concurrency):
                raise ValueError('包含未知爬虫 ID')
            if any(v not in ('allow', 'monitor', 'challenge', 'block') for v in policies.values()):
                raise ValueError('爬虫策略只能是 allow/monitor/challenge/block')
            rates_clean = {k: max(1, min(100000, int(v))) for k, v in rates.items()}
            conc_clean = {k: max(1, min(256, int(v))) for k, v in concurrency.items()}
            default_rate = max(1, min(100000, int(self._arg(get, 'crawler_rate_default_per_minute', cfg.get('crawler_rate_default_per_minute', 120)))))
            default_conc = max(1, min(256, int(self._arg(get, 'crawler_concurrency_default', cfg.get('crawler_concurrency_default', 12)))))
            admin_ips = self._validate_ip_list(self._arg(get, 'admin_ips', cfg.get('admin_ips', [])), '管理员 IP 白名单')
            monitor_ips = self._validate_ip_list(self._arg(get, 'monitor_ips', cfg.get('monitor_ips', [])), '监控服务 IP 白名单')
            unverified = str(self._arg(get, 'unverified_crawler_policy', cfg.get('unverified_crawler_policy', 'challenge')))
            if unverified not in ('monitor', 'challenge', 'block'):
                raise ValueError('未验证蜘蛛策略只能为 monitor/challenge/block')
            allow_social = str(self._arg(get, 'allow_unverified_social', '1' if cfg.get('allow_unverified_social') else '0')) in ('1', 'true', 'True', 'on')
            cfg.update({'crawler_policies': policies, 'crawler_rate_limits': rates_clean,
                        'crawler_concurrency_limits': conc_clean, 'crawler_rate_default_per_minute': default_rate,
                        'crawler_concurrency_default': default_conc, 'admin_ips': admin_ips,
                        'monitor_ips': monitor_ips, 'unverified_crawler_policy': unverified,
                        'allow_unverified_social': allow_social})
            self._write_config(cfg)
            self._service_script('restart')
            return self._resp(True, {'crawler_count': len(CRAWLER_CATALOG)}, '蜘蛛策略与白名单已保存；速率/并发限制对验证子请求生效。')
        except Exception as exc:
            return self._resp(False, msg='保存蜘蛛策略失败：' + str(exc))


    @staticmethod
    def _ensure_geo_cron(enabled=True):
        """Install an idempotent daily scheduler. Worker itself checks the config toggle."""
        cron_file = '/etc/cron.d/btjschallenge-geo-update'
        if os.geteuid() != 0:
            return os.path.isfile(cron_file) if enabled else not os.path.isfile(cron_file)
        if not enabled:
            try:
                if os.path.exists(cron_file):
                    os.unlink(cron_file)
                return True
            except OSError:
                return False
        import shlex
        python_bin = sys.executable or '/usr/bin/python3'
        worker = os.path.join(PLUGIN_DIR, 'geo_update_worker.py')
        log_file = os.path.join(ROOT, 'logs', 'geo-update.log')
        line = '17 4 * * * root %s %s --scheduled >> %s 2>&1\n' % (
            shlex.quote(python_bin), shlex.quote(worker), shlex.quote(log_file))
        try:
            os.makedirs('/etc/cron.d', exist_ok=True)
            os.makedirs(os.path.join(ROOT, 'logs'), mode=0o750, exist_ok=True)
            current = ''
            try:
                with open(cron_file, 'r', encoding='utf-8') as fh:
                    current = fh.read()
            except OSError:
                pass
            if current != line:
                tmp = cron_file + '.tmp.' + str(os.getpid())
                with open(tmp, 'w', encoding='utf-8') as fh:
                    fh.write(line)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp, 0o644)
                os.replace(tmp, cron_file)
            return True
        except Exception:
            return os.path.isfile(cron_file)

    def SaveGeoUpdateSettings(self, get):
        cfg = self._load_config()
        enabled = str(self._arg(get, 'enabled', '1' if cfg.get('geo_auto_update', True) else '0')) in ('1', 'true', 'True', 'on')
        if not self._ensure_geo_cron(enabled):
            return self._resp(False, msg='无法写入 /etc/cron.d/btjschallenge-geo-update；请以 root 运行安装脚本或检查 cron 目录权限。')
        cfg['geo_auto_update'] = enabled
        self._write_config(cfg)
        state = '已开启（每天 04:17 检查一次）' if enabled else '已关闭；手动同步仍可使用'
        return self._resp(True, {'enabled': enabled, 'cron_installed': bool(enabled)}, '地理 IP 自动更新' + state)

    @staticmethod
    def _month_candidates():
        import datetime
        now = datetime.datetime.now()
        year, month = now.year, now.month
        result = []
        for _ in range(3):
            result.append('%04d-%02d' % (year, month))
            month -= 1
            if month == 0:
                year -= 1
                month = 12
        return result

    @staticmethod
    def _release_tuple(value):
        match = re.search(r'(20\d{2})[-_](0[1-9]|1[0-2])', str(value or ''))
        return (int(match.group(1)), int(match.group(2))) if match else None

    def SyncGeoDatabase(self, get):
        """Fetch and atomically compile the newest available monthly DB-IP Lite CSV.GZ."""
        scheduled = str(self._arg(get, 'scheduled', '0')) in ('1', 'true', 'True', 'on')
        cfg = self._load_config()
        if scheduled and not cfg.get('geo_auto_update', True):
            return self._resp(True, {'skipped': True}, '自动更新已关闭，本次定时检查跳过')

        data_dir = os.path.realpath(os.path.join(ROOT, 'data'))
        os.makedirs(data_dir, mode=0o750, exist_ok=True)
        lock_path = os.path.join(ROOT, 'run', 'geo-update.lock')
        os.makedirs(os.path.dirname(lock_path), mode=0o750, exist_ok=True)
        lock_fh = open(lock_path, 'a+')
        try:
            try:
                import fcntl
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (IOError, OSError):
                return self._resp(False, msg='地理 IP 同步任务正在运行，请勿重复触发')

            geo_source = str(cfg.get('geo_source', '') or '').lower()
            current_release = self._release_tuple(cfg.get('geo_release', '')) if 'db-ip' in geo_source else None
            candidates = self._month_candidates()
            if current_release and current_release >= self._release_tuple(candidates[0]) and self._geo(cfg).ready():
                cfg['geo_last_update_status'] = '已是最新'
                cfg['geo_last_error'] = ''
                self._write_config(cfg)
                return self._resp(True, {'release': cfg.get('geo_release', ''), 'records': self._geo(cfg).record_count},
                                  '本机地理 IP 数据库已是当前月份版本，无需重复下载')

            import datetime
            import gzip
            import urllib.error
            import urllib.request
            import grp
            downloaded = None
            selected_release = None
            last_404 = None
            for release in candidates:
                year, month = release.split('-')
                filename = 'dbip-country-lite-%s-%s.csv.gz' % (year, month)
                url = 'https://download.db-ip.com/free/' + filename
                request = urllib.request.Request(url, headers={
                    'User-Agent': 'BT-JS-Challenge/0.2.1 (+local GeoIP database updater)',
                    'Accept': 'application/gzip, application/octet-stream;q=0.9, */*;q=0.5'
                })
                try:
                    response = urllib.request.urlopen(request, timeout=60)
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:
                        last_404 = '未发布 ' + release
                        continue
                    raise RuntimeError('DB-IP 下载返回 HTTP %s' % exc.code)
                except Exception as exc:
                    raise RuntimeError('连接 DB-IP 下载源失败：' + str(exc))

                temp_path = os.path.join(data_dir, filename + '.part')
                final_path = os.path.join(data_dir, filename)
                total = 0
                try:
                    with response, open(temp_path, 'wb') as out:
                        while True:
                            chunk = response.read(1024 * 1024)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > 120 * 1024 * 1024:
                                raise RuntimeError('下载文件超过 120 MB，已中止')
                            out.write(chunk)
                        out.flush()
                        os.fsync(out.fileno())
                    if total < 10000:
                        raise RuntimeError('下载文件过小，疑似不是有效国家数据库')
                    with open(temp_path, 'rb') as check_fh:
                        if check_fh.read(2) != b'\x1f\x8b':
                            raise RuntimeError('下载内容不是有效 GZIP 文件')
                    # Validate the gzip stream before invoking the CSV importer.
                    with gzip.open(temp_path, 'rb') as gz:
                        if not gz.read(256):
                            raise RuntimeError('GZIP 文件内容为空')
                    os.replace(temp_path, final_path)
                    downloaded = final_path
                    selected_release = release
                    break
                finally:
                    try:
                        if os.path.exists(temp_path):
                            os.unlink(temp_path)
                    except OSError:
                        pass
            if not downloaded:
                raise RuntimeError('近三个月均未找到可用 DB-IP Lite 发布文件；' + (last_404 or '请稍后重试'))

            selected_tuple = self._release_tuple(selected_release)
            if current_release and selected_tuple == current_release and self._geo(cfg).ready():
                cfg['geo_last_update_status'] = '已是最新'
                cfg['geo_last_error'] = ''
                self._write_config(cfg)
                return self._resp(True, {'release': selected_release}, 'DB-IP 当前月份尚未发布新文件；本机已是最新可用版本，无需重复导入')
            if current_release and selected_tuple < current_release:
                raise RuntimeError('下载源仅提供较旧版本，拒绝覆盖本机较新的数据库')

            output = os.path.join(data_dir, 'country-ranges.sqlite3')
            count = import_dbip_csv(downloaded, output)
            os.chmod(output, 0o640)
            cfg['geo_csv'] = output
            cfg['geo_source'] = 'DB-IP Lite Country (China mainland ranges only)'
            cfg['geo_release'] = selected_release
            cfg['geo_cn_only_migrated'] = True
            cfg['geo_last_update'] = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
            cfg['geo_last_update_status'] = '成功'
            cfg['geo_last_error'] = ''
            self._write_config(cfg)
            service_ok, service_output = self._service_script('restart')
            message = 'DB-IP Lite %s 同步完成，筛选并保存中国大陆 IP 区间 %s 条；数据库已原子替换。' % (selected_release, count)
            if not service_ok:
                message += ' 但验证服务重启未确认成功：' + (service_output or '请检查 daemon.log')[:300]
            return self._resp(True, {'release': selected_release, 'records': count, 'path': output,
                                     'downloaded_file': os.path.basename(downloaded), 'service_restarted': service_ok}, message)
        except Exception as exc:
            cfg = self._load_config()
            cfg['geo_last_update_status'] = '失败'
            cfg['geo_last_error'] = str(exc)[:1000]
            try:
                self._write_config(cfg)
            except Exception:
                pass
            return self._resp(False, msg='地理 IP 同步失败：' + str(exc))
        finally:
            try:
                lock_fh.close()
            except Exception:
                pass

    def ImportDBIPCSV(self, get):
        data_dir = os.path.realpath(os.path.join(ROOT, 'data'))
        name = str(self._arg(get, 'filename', '') or '').strip()
        if not name or os.path.basename(name) != name or not re.match(r'^[A-Za-z0-9_.-]+\.csv(?:\.gz)?$', name, re.I):
            return self._resp(False, msg='文件名不合法，只接受本地 CSV 或 CSV.GZ')
        candidate = os.path.join(data_dir, name)
        source = os.path.realpath(candidate)
        if os.path.islink(candidate) or not source.startswith(data_dir + os.sep) or not os.path.isfile(source):
            return self._resp(False, msg='找不到本地数据库文件，或文件路径不安全')
        output = os.path.join(data_dir, 'country-ranges.sqlite3')
        try:
            count = import_dbip_csv(source, output)
            cfg = self._load_config()
            cfg['geo_csv'] = output
            cfg['geo_source'] = 'DB-IP Lite Country (China mainland ranges only)'
            cfg['geo_release'] = name
            cfg['geo_cn_only_migrated'] = True
            self._write_config(cfg)
            self._service_script('restart')
            return self._resp(True, {'records': count, 'path': output, 'source': cfg['geo_source']}, '本地 DB-IP 中国大陆 IP 网段库编译成功；其他有效公网 IP 将归类为海外，后续请求仅查询本机 SQLite。')
        except Exception as exc:
            return self._resp(False, msg='DB-IP 本地库导入失败：' + str(exc))

    def ImportCrawlerRanges(self, get):
        """Import a local copy of a catalogued official provider file/page."""
        name = str(self._arg(get, 'filename', '') or '').strip()
        source_id = str(self._arg(get, 'source_id', '') or '').strip()
        legacy_crawler_id = str(self._arg(get, 'crawler_id', '') or '').strip()
        requested_source_url = str(self._arg(get, 'source_url', '') or '').strip()
        source_spec = next((item for item in security_lib.OFFICIAL_CRAWLER_SOURCES
                            if item.get('id') == source_id), None) if source_id else None
        if source_spec is None and legacy_crawler_id:
            source_spec = next((item for item in security_lib.OFFICIAL_CRAWLER_SOURCES
                                if legacy_crawler_id in (item.get('crawler_ids') or [])), None)
        if not source_spec:
            return self._resp(False, msg='该爬虫没有登记的官方 IP 来源，不能导入为可信蜘蛛')
        expected_source_url = str(source_spec.get('url') or '')
        if requested_source_url and requested_source_url != expected_source_url:
            return self._resp(False, msg='来源 URL 与插件内登记的官方来源不一致')
        crawler_ids = list(source_spec.get('crawler_ids') or [])
        if not crawler_ids or any(cid not in CRAWLER_CATALOG for cid in crawler_ids):
            return self._resp(False, msg='官方来源关联的爬虫目录不完整，已拒绝导入')
        data_dir = os.path.realpath(os.path.join(ROOT, 'data'))
        if not name or os.path.basename(name) != name or not re.match(r'^[A-Za-z0-9_.-]+\.json$', name, re.I):
            return self._resp(False, msg='请填写 data 目录内的本地 JSON 文件名')
        candidate = os.path.join(data_dir, name)
        source = os.path.realpath(candidate)
        if os.path.islink(candidate) or not source.startswith(data_dir + os.sep) or not os.path.isfile(source):
            return self._resp(False, msg='找不到本地 JSON 文件或路径不安全')
        output = os.path.join(data_dir, 'crawler-ranges.json')
        try:
            counts = {}
            for crawler_id in crawler_ids:
                counts[crawler_id] = import_crawler_ranges(source, crawler_id, output, expected_source_url)
            os.chmod(output, 0o640)
            self._service_script('restart')
            total = max(counts.values()) if counts else 0
            return self._resp(True, {'source_id': source_spec['id'], 'crawler_ids': crawler_ids,
                                     'prefixes': total, 'counts': counts},
                              '官方来源 IP 网段已导入本地快照；访问判定不会在线请求来源站点。')
        except Exception as exc:
            return self._resp(False, msg='官方爬虫 IP 网段导入失败：' + str(exc))


    @staticmethod
    def _ensure_crawler_cron(enabled=True):
        cron_file = '/etc/cron.d/btjschallenge-crawler-update'
        if os.geteuid() != 0:
            return os.path.isfile(cron_file) if enabled else not os.path.isfile(cron_file)
        if not enabled:
            try:
                if os.path.exists(cron_file): os.unlink(cron_file)
                return True
            except OSError: return False
        import shlex
        py = sys.executable or '/usr/bin/python3'
        try:
            with open(os.path.join(ROOT, 'python.path'), 'r', encoding='utf-8') as fh:
                saved = fh.readline().strip()
                if saved and os.path.isfile(saved): py = saved
        except Exception: pass
        worker = os.path.join(PLUGIN_DIR, 'crawler_update_worker.py')
        log = os.path.join(ROOT, 'logs', 'crawler-update.log')
        line = '23 4 * * * root %s %s --scheduled >> %s 2>&1\\n' % (shlex.quote(py), shlex.quote(worker), shlex.quote(log))
        try:
            os.makedirs('/etc/cron.d', exist_ok=True)
            os.makedirs(os.path.join(ROOT, 'logs'), mode=0o750, exist_ok=True)
            old = ''
            try:
                with open(cron_file, 'r', encoding='utf-8') as fh: old = fh.read()
            except OSError: pass
            if old != line:
                tmp = cron_file + '.tmp.' + str(os.getpid())
                with open(tmp, 'w', encoding='utf-8') as fh:
                    fh.write(line); fh.flush(); os.fsync(fh.fileno())
                os.chmod(tmp, 0o644); os.replace(tmp, cron_file)
            return True
        except Exception: return os.path.isfile(cron_file)

    def SaveCrawlerSourceSettings(self, get):
        """Save administrator-configured HTTPS mirror/fallback URLs per crawler."""
        raw = str(self._arg(get, 'source_overrides', '') or '')
        if len(raw) > 200000:
            return self._resp(False, msg='自定义来源配置过大')
        import urllib.parse
        overrides = {}
        errors = []
        for line_no, line in enumerate(raw.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' not in line:
                errors.append('第 %d 行格式应为 crawler_id=https://地址' % line_no)
                continue
            crawler_id, url = [x.strip() for x in line.split('=', 1)]
            if crawler_id not in CRAWLER_CATALOG:
                errors.append('第 %d 行爬虫 ID 不存在：%s' % (line_no, crawler_id[:80]))
                continue
            try:
                parsed = urllib.parse.urlsplit(url)
                if parsed.scheme.lower() != 'https' or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError()
                if len(url) > 2048 or any(ch.isspace() for ch in url):
                    raise ValueError()
                # Only administrator-supplied HTTPS URLs are accepted; response
                # content still has to parse into valid public CIDR ranges.
                overrides[crawler_id] = url
            except Exception:
                errors.append('第 %d 行必须是有效 HTTPS URL（不允许账号密码或空白字符）' % line_no)
        if errors:
            return self._resp(False, {'errors': errors[:20]}, '自定义更新源未保存：' + '；'.join(errors[:5]))
        cfg = self._load_config()
        cfg['crawler_source_overrides'] = overrides
        self._write_config(cfg)
        return self._resp(True, {'count': len(overrides)}, '已保存 %d 条备用/自定义更新源；更新时官方源优先，失败后尝试自定义源。' % len(overrides))

    def SyncCrawlerRanges(self, get):
        scheduled = str(self._arg(get, 'scheduled', '0')) in ('1', 'true', 'True', 'on')
        cfg = self._load_config()
        if scheduled and not cfg.get('crawler_auto_update', True):
            return self._resp(True, {'skipped': True}, '蜘蛛 IP 自动更新已关闭，本次定时任务跳过')
        lock_path = os.path.join(ROOT, 'run', 'crawler-update.lock')
        os.makedirs(os.path.dirname(lock_path), mode=0o750, exist_ok=True)
        lock = open(lock_path, 'a+')
        try:
            try:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (IOError, OSError):
                return self._resp(False, msg='蜘蛛 IP 更新任务正在运行，请勿重复触发')
            import urllib.request, ipaddress, datetime
            output = cfg.get('crawler_ranges_path') or os.path.join(ROOT, 'data', 'crawler-ranges.json')
            try:
                with open(output, 'r', encoding='utf-8') as fh: target = json.load(fh)
            except Exception: target = {'format': 1, 'crawlers': {}}
            if not isinstance(target, dict) or not isinstance(target.get('crawlers'), dict):
                target = {'format': 1, 'crawlers': {}}
            updated, failed, totals = [], [], {}
            source_overrides = cfg.get('crawler_source_overrides') or {}
            for crawler_id, spec in CRAWLER_CATALOG.items():
                official_url = str(spec.get('url') or '').strip()
                custom_url = str(source_overrides.get(crawler_id) or '').strip()
                urls = []
                if official_url: urls.append(('官方源', official_url))
                if custom_url and custom_url != official_url: urls.append(('备用源', custom_url))
                if not urls: continue
                errors = []
                for source_label, url in urls:
                    try:
                        # HTTPS-only even if config.json was edited outside the UI.
                        from urllib.parse import urlsplit
                        parsed = urlsplit(url)
                        if parsed.scheme.lower() != 'https' or not parsed.hostname or parsed.username or parsed.password:
                            raise ValueError('更新源必须为有效 HTTPS URL')
                        req = urllib.request.Request(url, headers={'User-Agent': 'BT-JS-Challenge-Updater/1.0', 'Accept': 'application/json'})
                        with urllib.request.urlopen(req, timeout=20) as response:
                            if getattr(response, 'status', 200) != 200: raise ValueError('HTTP 状态异常')
                            final_url = getattr(response, 'geturl', lambda: url)()
                            if urlsplit(final_url).scheme.lower() != 'https': raise ValueError('更新源重定向到非 HTTPS 地址，已拒绝')
                            raw = response.read(4 * 1024 * 1024 + 1)
                        if len(raw) > 4 * 1024 * 1024: raise ValueError('JSON 超过 4MB')
                        data = json.loads(raw.decode('utf-8-sig'))
                        if not isinstance(data, dict): raise ValueError('JSON 根节点不是对象')
                        items = data.get('prefixes') or data.get('ranges') or data.get('ip_ranges') or data.get('cidrs') or []
                        if isinstance(items, dict): items = items.get('prefixes') or items.get('ranges') or []
                        prefixes = []
                        for item in items:
                            value = item if isinstance(item, str) else (item.get('ipv4Prefix') or item.get('ipv6Prefix') or item.get('prefix') or item.get('cidr') or item.get('ip_prefix') or '')
                            try:
                                net = ipaddress.ip_network(value, strict=False)
                                if net.network_address.is_global and net.broadcast_address.is_global: prefixes.append(str(net))
                            except Exception: continue
                        prefixes = sorted(set(prefixes))
                        if not prefixes or len(prefixes) > 10000: raise ValueError('未找到有效公网 CIDR')
                        target['crawlers'][crawler_id] = {
                            'source': url, 'source_type': source_label, 'updated_at': int(time.time()),
                            'provider_creation_time': str(data.get('creationTime') or data.get('creation_time') or data.get('last_updated') or '')[:100],
                            'prefixes': prefixes
                        }
                        updated.append(crawler_id); totals[crawler_id] = len(prefixes)
                        break
                    except Exception as exc:
                        detail = str(exc)
                        if 'Network is unreachable' in detail or '[Errno 101]' in detail:
                            detail = '服务器网络不可达（Errno 101）：检查默认路由/出站防火墙；若需代理，请为 BT JS Challenge 服务设置 HTTPS_PROXY/HTTP_PROXY，或配置可访问的 HTTPS 备用镜像'
                        elif 'timed out' in detail.lower() or 'timeout' in detail.lower():
                            detail = '连接超时：检查 DNS、出站防火墙或备用镜像连通性'
                        errors.append('%s：%s' % (source_label, detail[:180]))
                else:
                    failed.append({'id': crawler_id, 'error': '；'.join(errors)[:260]})
            if not updated: raise RuntimeError('没有任何官方来源更新成功；旧蜘蛛 IP 快照保持不变。')
            tmp = output + '.tmp.' + str(os.getpid())
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(target, fh, ensure_ascii=True, separators=(',', ':')); fh.flush(); os.fsync(fh.fileno())
            os.chmod(tmp, 0o640); os.replace(tmp, output)
            cfg['crawler_ranges_path'] = output
            cfg['crawler_last_update'] = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
            cfg['crawler_last_update_status'] = '成功更新 %d 个来源，%d 个来源失败' % (len(updated), len(failed))
            cfg['crawler_last_error'] = '; '.join(x['id'] + ': ' + x['error'] for x in failed)[:1500]
            self._write_config(cfg); self._service_script('restart')
            return self._resp(True, {'updated': updated, 'failed': failed, 'prefixes': totals},
                '蜘蛛 IP 名单更新完成：成功 %d 个来源，失败 %d 个；已按官方源优先、备用源回退执行，失败来源保留上次有效快照。' % (len(updated), len(failed)))
        except Exception as exc:
            cfg['crawler_last_update_status'] = '更新失败'; cfg['crawler_last_error'] = str(exc)[:1500]
            self._write_config(cfg)
            return self._resp(False, msg='蜘蛛 IP 自动更新失败：' + str(exc))
        finally: lock.close()

    def SaveCrawlerUpdateSettings(self, get):
        cfg = self._load_config()
        enabled = str(self._arg(get, 'enabled', '1' if cfg.get('crawler_auto_update', True) else '0')) in ('1', 'true', 'True', 'on')
        if not self._ensure_crawler_cron(enabled):
            return self._resp(False, msg='无法写入 /etc/cron.d/btjschallenge-crawler-update，请检查面板 root 权限及 cron 目录权限。')
        cfg['crawler_auto_update'] = enabled; self._write_config(cfg)
        return self._resp(True, {'enabled': enabled}, '蜘蛛 IP 自动更新' + ('已开启（每天 04:23）' if enabled else '已关闭；仍可手动一键更新'))

    def GetSpiderStats(self, get):
        try:
            days = max(1, min(90, int(self._arg(get, 'days', 7))))
            db_path = os.path.join(ROOT, 'data', 'runtime.sqlite3')
            if not os.path.isfile(db_path):
                return self._resp(True, {'days': days, 'total': 0, 'verified': 0, 'denied': 0,
                                         'by_crawler': [], 'by_country': [], 'by_site': [], 'top_urls': []})
            import sqlite3
            conn = sqlite3.connect('file:' + db_path + '?mode=ro', uri=True, timeout=2)
            try:
                # Schema may not exist until the daemon has started once.
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='access_events'").fetchone():
                    raise RuntimeError('统计表尚未初始化，请重启验证服务')
                since = int(time.time()) - days * 86400
                total = conn.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>''", (since,)).fetchone()[0]
                verified = conn.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' AND verified=1", (since,)).fetchone()[0]
                denied = conn.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' AND decision='deny'", (since,)).fetchone()[0]
                by_crawler = [{'crawler_id': r[0], 'name': r[1], 'kind': r[2], 'requests': r[3], 'verified': r[4] or 0, 'denied': r[5] or 0} for r in conn.execute(
                    "SELECT crawler_id,MAX(crawler_name),MAX(crawler_kind),COUNT(*),SUM(verified),SUM(CASE WHEN decision='deny' THEN 1 ELSE 0 END) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY crawler_id ORDER BY COUNT(*) DESC LIMIT 50", (since,))]
                by_country = [{'country': r[0], 'requests': r[1]} for r in conn.execute("SELECT country,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY country ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
                by_site = [{'host': r[0], 'requests': r[1]} for r in conn.execute("SELECT host,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY host ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
                top_urls = [{'host': r[0], 'path': r[1], 'requests': r[2]} for r in conn.execute("SELECT host,path,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY host,path ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
            finally:
                conn.close()
            return self._resp(True, {'days': days, 'total': total, 'verified': verified, 'denied': denied,
                                     'by_crawler': by_crawler, 'by_country': by_country, 'by_site': by_site, 'top_urls': top_urls})
        except Exception as exc:
            return self._resp(False, msg='读取蜘蛛统计失败：' + str(exc))

    def GetRobotsConfig(self, get):
        cfg = self._load_config()
        return self._resp(True, {'paths': cfg.get('robots_paths', []), 'block_agents': cfg.get('robots_block_agents', [])})

    def PreviewRobots(self, get):
        raw = self._arg(get, 'agents', '')
        if isinstance(raw, str):
            agents = [x.strip() for x in re.split(r'[,\n;]+', raw) if x.strip()]
        else:
            agents = list(raw or [])
        if any(x not in CRAWLER_CATALOG for x in agents):
            return self._resp(False, msg='robots.txt 预览包含未知爬虫 ID')
        return self._resp(True, {'robots_txt_block': self._robots_render('', agents)})

    def SaveRobotsConfig(self, get):
        cfg = self._load_config()
        paths_raw = self._arg(get, 'robots_paths', '')
        if isinstance(paths_raw, str):
            paths = [x.strip() for x in re.split(r'[\r\n]+', paths_raw) if x.strip()]
        elif isinstance(paths_raw, (list, tuple)):
            paths = [str(x).strip() for x in paths_raw if str(x).strip()]
        else:
            return self._resp(False, msg='robots.txt 路径格式错误')
        if len(paths) > 100:
            return self._resp(False, msg='robots.txt 路径最多 100 个')
        clean_paths = []
        for path in paths:
            if not os.path.isabs(path) or os.path.basename(path) != 'robots.txt' or '\x00' in path:
                return self._resp(False, msg='只接受绝对路径且文件名必须是 robots.txt')
            parent = os.path.realpath(os.path.dirname(path))
            allowed = os.path.realpath('/www/wwwroot') + os.sep
            if not parent.startswith(allowed) or os.path.islink(os.path.dirname(path)):
                return self._resp(False, msg='robots.txt 必须位于 /www/wwwroot 下的真实目录')
            clean_paths.append(os.path.join(parent, 'robots.txt'))
        agents_raw = self._arg(get, 'robots_block_agents', '')
        if isinstance(agents_raw, str):
            agents = [x.strip() for x in re.split(r'[,\n;]+', agents_raw) if x.strip()]
        else:
            agents = list(agents_raw or [])
        known = set(CRAWLER_CATALOG)
        if any(x not in known for x in agents):
            return self._resp(False, msg='robots.txt 中包含未知爬虫 ID')
        cfg['robots_paths'] = sorted(set(clean_paths))
        cfg['robots_block_agents'] = sorted(set(agents))
        try:
            self._write_config(cfg)
            return self._resp(True, {'paths': cfg['robots_paths'], 'agents': cfg['robots_block_agents']}, 'robots.txt 管理配置已保存；尚未写入网站文件。')
        except Exception as exc:
            return self._resp(False, msg='保存 robots 配置失败：' + str(exc))

    def _robots_render(self, current, agents):
        start = '# BEGIN BT JS CHALLENGE MANAGED ROBOTS'
        end = '# END BT JS CHALLENGE MANAGED ROBOTS'
        pattern = re.compile(r'(?ms)^' + re.escape(start) + r'\s*\n.*?^' + re.escape(end) + r'\s*\n?')
        base = pattern.sub('', current or '').rstrip()
        if not agents:
            return (base + '\n') if base else ''
        lines = [start, '# Managed by BT JS Challenge. robots.txt is advisory, not an access-control barrier.']
        for crawler_id in sorted(set(agents)):
            spec = CRAWLER_CATALOG[crawler_id]
            agent = spec.get('robots_agent') or (spec['name'] if ' ' not in spec['name'] else spec.get('token', crawler_id))
            lines.extend(['User-agent: ' + agent, 'Disallow: /', ''])
        lines.append(end)
        block = '\n'.join(lines)
        return (base + '\n\n' if base else '') + block + '\n'

    @staticmethod
    def _atomic_text(path, text, mode=0o644):
        tmp = path + '.btjsc-tmp-' + str(os.getpid())
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def ApplyRobots(self, get):
        cfg = self._load_config()
        paths = cfg.get('robots_paths') or []
        agents = cfg.get('robots_block_agents') or []
        if not paths:
            return self._resp(False, msg='请先配置 robots.txt 绝对路径')
        backup_dir = os.path.join(ROOT, 'backups', 'robots_' + time.strftime('%Y%m%d_%H%M%S') + '_' + str(os.getpid()))
        os.makedirs(backup_dir, mode=0o700, exist_ok=True)
        backups, changed = {}, []
        try:
            for idx, path in enumerate(paths):
                parent = os.path.realpath(os.path.dirname(path))
                if not parent.startswith(os.path.realpath('/www/wwwroot') + os.sep) or os.path.basename(path) != 'robots.txt':
                    raise ValueError('robots.txt 路径越界：' + path)
                if os.path.islink(path):
                    raise ValueError('拒绝处理符号链接 robots.txt：' + path)
                exists = os.path.isfile(path)
                if exists and os.path.getsize(path) > 512 * 1024:
                    raise ValueError('robots.txt 超过 512KB：' + path)
                old = ''
                old_stat = None
                if exists:
                    old_stat = os.stat(path)
                    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
                        old = fh.read()
                new = self._robots_render(old, agents)
                backup_file = os.path.join(backup_dir, str(idx) + '_' + os.path.basename(parent) + '.robots.txt')
                if exists:
                    shutil.copy2(path, backup_file)
                else:
                    backup_file += '.MISSING'
                    with open(backup_file, 'w') as fh:
                        fh.write('')
                backups[path] = (old if exists else None, old_stat)
                if new == old:
                    continue
                self._atomic_text(path, new, (old_stat.st_mode & 0o777) if old_stat else 0o644)
                changed.append(path)
            return self._resp(True, {'changed': changed, 'backup_dir': backup_dir, 'agents': agents}, 'robots.txt 已更新；这只是遵循式爬取声明，不会阻止不守规则的爬虫。')
        except Exception as exc:
            rollback_errors = []
            for path, (old, old_stat) in backups.items():
                try:
                    if old is None:
                        if os.path.exists(path):
                            os.unlink(path)
                    else:
                        self._atomic_text(path, old, old_stat.st_mode & 0o777 if old_stat else 0o644)
                except Exception as rb:
                    rollback_errors.append(str(rb))
            return self._resp(False, {'backup_dir': backup_dir, 'rollback_errors': rollback_errors}, 'robots.txt 更新失败，已尝试回滚：' + str(exc))

    def RemoveRobots(self, get):
        cfg = self._load_config()
        original_agents = cfg.get('robots_block_agents') or []
        cfg['robots_block_agents'] = []
        self._write_config(cfg)
        result = self.ApplyRobots(get)
        if result.get('status'):
            return self._resp(True, result.get('data'), '已移除插件管理的 robots.txt 规则，未删除用户原有规则。')
        cfg['robots_block_agents'] = original_agents
        self._write_config(cfg)
        return result

    def GetLogs(self, get):
        path = os.path.join(ROOT, 'logs', 'access.jsonl')
        try:
            limit = max(1, min(500, int(self._arg(get, 'limit', 100) or 100)))
        except (TypeError, ValueError):
            limit = 100
        rows = []
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as fh:
                rows = fh.readlines()[-limit:]
            parsed = []
            for line in rows:
                try:
                    parsed.append(json.loads(line))
                except Exception:
                    pass
            return self._resp(True, parsed)
        except Exception:
            return self._resp(True, [])
