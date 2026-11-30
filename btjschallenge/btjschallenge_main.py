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
from lib.security import GeoDatabase, import_geolite_csv
from lib import nginx as nginx_lib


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
        try:
            import pwd, grp
            gid = grp.getgrnam('btjschallenge').gr_gid
            os.chown(CONFIG, 0, gid)
        except Exception:
            pass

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
            'version': '0.1.0-beta1', 'enabled': bool(cfg.get('enabled')), 'mode': cfg.get('mode'),
            'service_running': service_ok, 'geo_db_ready': geo_ready,
            'geo_csv': cfg.get('geo_csv'), 'geo_records': len(geo._table) if geo_ready else 0,
            'nginx_available': bool(nginx_lib.nginx_binary()), 'auth_request_module': module_ok,
            'nginx_test': nginx_lib.nginx_test()[0] if nginx_lib.nginx_binary() else False,
            'sites_total': len(site_list), 'sites_deployed': deployed,
            'nginx_in_memory': nginx_lib.route_loaded(route),
            'cookie_ttl_hours': round(float(cfg.get('cookie_ttl_seconds', 43200)) / 3600, 1),
            'ai_bot_policy': cfg.get('ai_bot_policy'), 'social_bot_policy': cfg.get('social_bot_policy'),
            'challenge_non_cn': cfg.get('challenge_non_cn'), 'excluded_countries': cfg.get('excluded_countries', [])
        }, '状态已读取')

    def GetConfig(self, get):
        cfg = self._load_config()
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
        except Exception:
            return self._resp(False, msg='有效期或挑战难度格式错误')
        if ttl_hours < 1 or ttl_hours > 168:
            return self._resp(False, msg='通行凭证有效期必须为 1–168 小时')
        if difficulty < 12 or difficulty > 22:
            return self._resp(False, msg='计算挑战难度必须为 12–22')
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
            'social_bot_policy': social_policy, 'unknown_country_policy': unknown_policy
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
        raw = self._arg(get, 'sites', '[]')
        try:
            sites = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(sites, list):
                raise ValueError('站点参数必须是数组')
            reload_after = str(self._arg(get, 'reload', '0')) == '1'
            result = nginx_lib.apply_sites(sites, cfg, reload_after=reload_after)
            return self._resp(True, result, '站点配置部署成功' + ('并已 reload' if reload_after else '；尚未 reload'))
        except Exception as exc:
            return self._resp(False, msg='部署失败（已尝试回滚）：' + str(exc))

    def RemoveSites(self, get):
        cfg = self._load_config()
        raw = self._arg(get, 'sites', '[]')
        try:
            sites = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(sites, list):
                raise ValueError('站点参数必须是数组')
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
            path = os.path.realpath(os.path.join(data_dir, name))
            if not path.startswith(data_dir + os.sep) or not os.path.isfile(path):
                return self._resp(False, msg='找不到文件：' + name)
            names.append(path)
        output = os.path.join(data_dir, 'country-cidrs.csv')
        try:
            count = import_geolite_csv(names[:2], names[2], output)
            os.chmod(output, 0o640)
            try:
                import grp
                gid = grp.getgrnam('btjschallenge').gr_gid
                os.chown(output, 0, gid)
            except Exception:
                pass
            cfg = self._load_config()
            cfg['geo_csv'] = output
            self._write_config(cfg)
            self._service_script('restart')
            return self._resp(True, {'records': count, 'path': output}, '地区网段库导入成功')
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
            return self._resp(False, {'ip': ip, 'country': 'ZZ'}, '未加载地区网段库')
        return self._resp(True, {'ip': ip, 'country': geo.lookup(ip)})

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
