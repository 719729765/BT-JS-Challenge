#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Loopback-only authorization and JavaScript challenge service."""
import argparse
import datetime
import http.server
import ipaddress
import json
import os
import secrets
import sqlite3
import socketserver
import sys
import time
import urllib.parse
from http import HTTPStatus

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
import importlib
import types
_PRIVATE_LIB = 'btjschallenge_plugin_lib'
if _PRIVATE_LIB not in sys.modules:
    _pkg = types.ModuleType(_PRIVATE_LIB)
    _pkg.__path__ = [os.path.join(BASE, 'lib')]
    sys.modules[_PRIVATE_LIB] = _pkg
security_lib = importlib.import_module(_PRIVATE_LIB + '.security')
GeoDatabase = security_lib.GeoDatabase
BotVerifier = security_lib.BotVerifier
CRAWLER_CATALOG = security_lib.CRAWLER_CATALOG
sign_payload = security_lib.sign_payload
verify_payload = security_lib.verify_payload
stable_hash = security_lib.stable_hash
valid_pow = security_lib.valid_pow

DEFAULT_CONFIG = '/www/server/btjschallenge/config.json'


def load_config(path):
    with open(path, 'r', encoding='utf-8') as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict) or not cfg.get('secret'):
        raise RuntimeError('配置缺失或 secret 未初始化')
    try:
        with open(os.path.join(BASE, 'config.default.json'), 'r', encoding='utf-8') as defaults_fh:
            defaults = json.load(defaults_fh)
        for key, value in defaults.items():
            cfg.setdefault(key, value)
    except Exception:
        pass
    return cfg


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec='seconds')


class Runtime(object):
    def __init__(self, cfg_path):
        self.cfg_path = cfg_path
        self.cfg = load_config(cfg_path)
        self.geo = GeoDatabase(self.cfg.get('geo_csv', ''))
        self.bot = BotVerifier(self.cfg.get('crawler_ranges_path', ''))
        import threading
        self._crawler_lock_guard = threading.Lock()
        self._crawler_active = {}
        self.base_dir = os.path.dirname(cfg_path)
        self.db_path = os.path.join(self.base_dir, 'data', 'runtime.sqlite3')
        self.log_path = os.path.join(self.base_dir, 'logs', 'access.jsonl')
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        self._last_rate_prune = 0
        self._init_db()

    def reload_config(self):
        try:
            fresh = load_config(self.cfg_path)
            if fresh.get('secret') != self.cfg.get('secret'):
                self.cfg = fresh
                self.geo = GeoDatabase(self.cfg.get('geo_csv', ''))
                self.bot = BotVerifier(self.cfg.get('crawler_ranges_path', ''))
                self._init_db()
            else:
                self.cfg = fresh
                if fresh.get('geo_csv') != self.geo.path:
                    self.geo = GeoDatabase(fresh.get('geo_csv', ''))
                if fresh.get('crawler_ranges_path') != getattr(self.bot.ranges, 'path', None):
                    self.bot = BotVerifier(fresh.get('crawler_ranges_path', ''))
        except Exception:
            pass

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=2)
        conn.execute('PRAGMA journal_mode=WAL')
        return conn

    def _init_db(self):
        with self._connect() as con:
            con.execute('CREATE TABLE IF NOT EXISTS used_challenges (jti TEXT PRIMARY KEY, used_at INTEGER NOT NULL)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_used_challenges_used_at ON used_challenges(used_at)')
            con.execute('CREATE TABLE IF NOT EXISTS rate_limits (bucket TEXT PRIMARY KEY, window_start INTEGER NOT NULL, count INTEGER NOT NULL)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_rate_limits_window ON rate_limits(window_start)')
            con.execute('CREATE TABLE IF NOT EXISTS access_events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, time_text TEXT NOT NULL, ip TEXT NOT NULL, host TEXT NOT NULL, path TEXT NOT NULL, ua TEXT NOT NULL, country TEXT NOT NULL, crawler_id TEXT NOT NULL, crawler_name TEXT NOT NULL, crawler_kind TEXT NOT NULL, verified INTEGER NOT NULL, verification TEXT NOT NULL, decision TEXT NOT NULL, reason TEXT NOT NULL)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_events_ts ON access_events(ts)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_events_crawler_ts ON access_events(crawler_id, ts)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_events_country_ts ON access_events(country, ts)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_events_host_ts ON access_events(host, ts)')

    def consume_rate_limit(self, scope, identity, maximum, window_seconds):
        # Atomic per-identity rate limiter. DB errors fail closed.
        now = int(time.time())
        maximum = max(1, min(10000, int(maximum)))
        window_seconds = max(1, min(86400, int(window_seconds)))
        bucket = stable_hash(str(scope) + ':' + str(identity))
        try:
            with self._connect() as con:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT window_start, count FROM rate_limits WHERE bucket=?', (bucket,)).fetchone()
                if not row or now - int(row[0]) >= window_seconds or now < int(row[0]):
                    con.execute('INSERT OR REPLACE INTO rate_limits(bucket, window_start, count) VALUES(?, ?, 1)', (bucket, now))
                    allowed = True
                elif int(row[1]) >= maximum:
                    allowed = False
                else:
                    con.execute('UPDATE rate_limits SET count=count+1 WHERE bucket=?', (bucket,))
                    allowed = True
                if now - self._last_rate_prune > 300:
                    con.execute('DELETE FROM rate_limits WHERE window_start < ?', (now - 86400,))
                    self._last_rate_prune = now
                return allowed
        except Exception:
            return False

    def consume_challenge(self, jti):
        now = int(time.time())
        with self._connect() as con:
            con.execute('DELETE FROM used_challenges WHERE used_at < ?', (now - 86400,))
            try:
                con.execute('INSERT INTO used_challenges(jti, used_at) VALUES(?, ?)', (jti, now))
                return True
            except sqlite3.IntegrityError:
                return False

    def log(self, ip, host, path, ua, country, bot, decision, reason):
        bot = bot or {}
        record = {
            'time': now_iso(), 'ip': ip, 'host': host[:253], 'path': path[:2048],
            'ua': ua[:512], 'country': country, 'bot': bot.get('name', ''),
            'bot_id': bot.get('id', ''), 'bot_kind': bot.get('kind', ''),
            'bot_verified': bool(bot.get('verified')), 'verification': bot.get('verification', ''),
            'decision': decision, 'reason': reason
        }
        try:
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > int(self.cfg.get('log_max_mb', 20)) * 1024 * 1024:
                rotated = self.log_path + '.' + time.strftime('%Y%m%d_%H%M%S')
                os.replace(self.log_path, rotated)
            with open(self.log_path, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
        except Exception:
            pass
        try:
            with self._connect() as con:
                con.execute(
                    'INSERT INTO access_events(ts,time_text,ip,host,path,ua,country,crawler_id,crawler_name,crawler_kind,verified,verification,decision,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (int(time.time()), record['time'], ip[:64], host[:253], path[:2048], ua[:512], country[:2],
                     bot.get('id', '')[:64], bot.get('name', '')[:100], bot.get('kind', '')[:40],
                     1 if bot.get('verified') else 0, bot.get('verification', '')[:40], decision[:20], reason[:100])
                )
                con.execute('DELETE FROM access_events WHERE ts < ?', (int(time.time()) - 90 * 86400,))
        except Exception:
            pass

    @staticmethod
    def _ip_in_any(ip, values):
        try:
            address = ipaddress.ip_address(ip)
        except Exception:
            return False
        for raw in values or []:
            try:
                if address in ipaddress.ip_network(raw, strict=False):
                    return True
            except Exception:
                continue
        return False

    def crawler_policy(self, bot):
        crawler_id = (bot or {}).get('id', '')
        kind = (bot or {}).get('kind', '')
        policies = self.cfg.get('crawler_policies') or {}
        if crawler_id and crawler_id in policies:
            return policies[crawler_id]
        if kind in ('ai_training', 'ai_search', 'ai_user'):
            return self.cfg.get('ai_bot_policy', 'challenge')
        if kind == 'social_preview':
            return self.cfg.get('social_bot_policy', 'monitor')
        return 'monitor'

    def _crawler_rate(self, bot_id, ip):
        if not bot_id:
            return True
        custom = self.cfg.get('crawler_rate_limits') or {}
        limit = int(custom.get(bot_id, self.cfg.get('crawler_rate_default_per_minute', 120)))
        limit = max(1, min(100000, limit))
        return self.consume_rate_limit('crawler:' + bot_id, ip, limit, 60)

    def _crawler_slot(self, bot_id):
        if not bot_id:
            return True
        custom = self.cfg.get('crawler_concurrency_limits') or {}
        maximum = int(custom.get(bot_id, self.cfg.get('crawler_concurrency_default', 12)))
        maximum = max(1, min(256, maximum))
        with self._crawler_lock_guard:
            active = self._crawler_active.get(bot_id, 0)
            if active >= maximum:
                return False
            self._crawler_active[bot_id] = active + 1
            return True

    def _release_crawler_slot(self, bot_id):
        if not bot_id:
            return
        with self._crawler_lock_guard:
            active = self._crawler_active.get(bot_id, 0)
            if active <= 1:
                self._crawler_active.pop(bot_id, None)
            else:
                self._crawler_active[bot_id] = active - 1


    def ip_country(self, ip):
        try:
            return self.geo.lookup(ip)
        except Exception:
            return 'ZZ'

    def client_context(self, headers):
        raw_ip = headers.get('X-BTJSC-Client-IP', '')
        try:
            ip = str(ipaddress.ip_address(raw_ip.strip()))
        except Exception:
            ip = '0.0.0.0'
        ua = headers.get('X-BTJSC-User-Agent', '')[:512]
        host = headers.get('X-BTJSC-Host', '')[:253]
        path = headers.get('X-BTJSC-URI', '/')[:2048]
        method = headers.get('X-BTJSC-Method', 'GET').upper()
        accept = headers.get('X-BTJSC-Accept', '')[:512].lower()
        fetch_mode = headers.get('X-BTJSC-Fetch-Mode', '').lower()
        fetch_dest = headers.get('X-BTJSC-Fetch-Dest', '').lower()
        scheme = headers.get('X-BTJSC-Scheme', 'https').lower()
        return ip, ua, host, path, method, accept, fetch_mode, fetch_dest, scheme

    def is_navigation(self, method, accept, fetch_mode, fetch_dest):
        if method != 'GET':
            return False
        if fetch_mode == 'navigate' and fetch_dest in ('document', 'iframe', 'frame', ''):
            return True
        return 'text/html' in accept

    def select_verification_mode(self, ua, method, accept, fetch_mode, fetch_dest):
        """Return the single administrator-selected challenge mode.

        PoW (无感 JS) and slider are mutually exclusive; there is no
        risk-based escalation or fallback between them.
        """
        mode = str(self.cfg.get('verification_mode', 'pow')).strip().lower()
        return ('slider' if mode == 'slider' else 'pow'), 0

    @staticmethod
    def cookie_value(cookie_header, name):
        for part in (cookie_header or '').split(';'):
            key, sep, value = part.strip().partition('=')
            if sep and key == name:
                return value
        return ''

    def browser_identity(self, cookie_header, create=False):
        """Read the dedicated browser cookie; never derive identity from IP or UA."""
        name = self.cfg.get('identity_cookie_name', 'btjsc_id')
        value = self.cookie_value(cookie_header, name)
        allowed = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
        if 40 <= len(value) <= 64 and all(ch in allowed for ch in value):
            return value, False
        if create:
            return secrets.token_urlsafe(32), True
        return '', False

    def cookie_valid(self, cookie_header, ip=None, ua=None):
        identity, _created = self.browser_identity(cookie_header, create=False)
        if not identity:
            return False
        name = self.cfg.get('cookie_name', 'btjsc_pass')
        token = self.cookie_value(cookie_header, name)
        payload = verify_payload(token, self.cfg['secret'])
        if not payload or payload.get('typ') != 'pass':
            return False
        if int(payload.get('exp', 0)) < int(time.time()):
            return False
        return payload.get('browser') == stable_hash(identity)

    def authorize(self, headers):
        self.reload_config()
        ip, ua, host, path, method, accept, fetch_mode, fetch_dest, scheme = self.client_context(headers)
        cookie = headers.get('X-BTJSC-Cookie', '')
        country = self.ip_country(ip)

        # Trusted administrator/monitor addresses are evaluated before crawler
        # identification, DNS verification, rate limits and country challenges.
        # This avoids a crawler-like UA or a crawler quota locking out operators.
        if self._ip_in_any(ip, self.cfg.get('admin_ips', [])):
            bot = {'id': '', 'name': '', 'kind': 'normal', 'verified': False, 'verification': 'none'}
            self.log(ip, host, path, ua, country, bot, 'allow', 'admin_ip_whitelist')
            return 'allow', 'admin_ip_whitelist', (ip, ua, host, path, scheme, country, bot)
        if self._ip_in_any(ip, self.cfg.get('monitor_ips', [])):
            bot = {'id': '', 'name': '', 'kind': 'normal', 'verified': False, 'verification': 'none'}
            self.log(ip, host, path, ua, country, bot, 'allow', 'monitor_service_whitelist')
            return 'allow', 'monitor_service_whitelist', (ip, ua, host, path, scheme, country, bot)

        bot = self.bot.classify(ua, ip)
        bot_id = bot.get('id', '')
        # Monitor mode is strictly non-blocking: it records spider rates but does
        # not deny requests based on crawler quotas or concurrency thresholds.
        if not self.cfg.get('enabled') or self.cfg.get('mode') == 'monitor':
            self.log(ip, host, path, ua, country, bot, 'allow', 'monitor_mode')
            return 'allow', 'monitor_mode', (ip, ua, host, path, scheme, country, bot)

        slot_ok = self._crawler_slot(bot_id)
        try:
            if not slot_ok:
                decision, reason = 'deny', 'crawler_concurrency_limited'
            elif bot_id and not self._crawler_rate(bot_id, ip):
                decision, reason = 'deny', 'crawler_rate_limited'
            elif bot.get('kind') == 'search' and bot.get('verified') and self.cfg.get('verified_search_bots', True):
                decision, reason = 'allow', 'verified_search_crawler'
            else:
                policy = self.crawler_policy(bot) if bot_id else None
                if policy == 'block':
                    decision, reason = 'deny', 'crawler_policy_block'
                elif policy == 'allow':
                    # A spoofed UA never receives an automatic whitelist. Explicit social
                    # previews can only be allowed unverified through a separate opt-in.
                    if bot.get('verified') or (bot.get('kind') == 'social_preview' and self.cfg.get('allow_unverified_social', False)):
                        decision, reason = 'allow', 'crawler_policy_explicit_allow'
                    else:
                        policy = self.cfg.get('unverified_crawler_policy', 'challenge')
                        decision, reason = self._policy_decision(policy, 'unverified_crawler')
                elif policy == 'challenge':
                    if self.cookie_valid(cookie, ip, ua):
                        decision, reason = 'allow', 'valid_pass_cookie'
                    elif self.is_navigation(method, accept, fetch_mode, fetch_dest):
                        decision, reason = 'challenge', 'crawler_policy_challenge'
                    else:
                        decision, reason = 'deny', 'crawler_challenge_requires_document'
                else:
                    # monitor means observe and continue normal country policy; it is not a bypass.
                    if self.cookie_valid(cookie, ip, ua):
                        decision, reason = 'allow', 'valid_pass_cookie'
                    elif method in ('GET', 'HEAD') and not self.is_navigation(method, accept, fetch_mode, fetch_dest) and (fetch_dest in ('image', 'style', 'script', 'font') or accept.startswith(('image/', 'text/css', 'font/'))):
                        decision, reason = 'allow', 'static_asset_no_challenge'
                    elif country == 'ZZ':
                        policy_unknown = self.cfg.get('unknown_country_policy', 'monitor')
                        if policy_unknown == 'challenge' and not self.is_navigation(method, accept, fetch_mode, fetch_dest):
                            decision, reason = 'deny', 'unknown_country_challenge_requires_document'
                        else:
                            decision, reason = self._policy_decision(policy_unknown, 'unknown_country')
                    elif country in (self.cfg.get('excluded_countries') or ['CN']):
                        decision, reason = 'allow', 'excluded_country'
                    elif method == 'HEAD':
                        decision, reason = 'allow', 'head_request_no_challenge'
                    elif self.cfg.get('challenge_non_cn', True):
                        if self.is_navigation(method, accept, fetch_mode, fetch_dest):
                            decision, reason = 'challenge', 'foreign_navigation'
                        else:
                            decision, reason = 'deny', 'challenge_required_for_document_first'
                    else:
                        decision, reason = 'allow', 'no_country_challenge'
            if decision == 'challenge':
                max_challenges = self.cfg.get('challenge_rate_max', 120)
                challenge_window = self.cfg.get('challenge_rate_window', 300)
                if not self.consume_rate_limit('challenge', ip, max_challenges, challenge_window):
                    decision, reason = 'deny', 'challenge_rate_limited'
            self.log(ip, host, path, ua, country, bot, decision, reason)
            return decision, reason, (ip, ua, host, path, scheme, country, bot)
        finally:
            if slot_ok:
                self._release_crawler_slot(bot_id)

    def spider_stats(self, days=7):
        days = max(1, min(90, int(days)))
        since = int(time.time()) - days * 86400
        with self._connect() as con:
            total = con.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>''", (since,)).fetchone()[0]
            verified = con.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' AND verified=1", (since,)).fetchone()[0]
            denied = con.execute("SELECT COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' AND decision='deny'", (since,)).fetchone()[0]
            by_crawler = [{'crawler_id': r[0], 'name': r[1], 'kind': r[2], 'requests': r[3], 'verified': r[4], 'denied': r[5]} for r in con.execute(
                "SELECT crawler_id, MAX(crawler_name), MAX(crawler_kind), COUNT(*), SUM(verified), SUM(CASE WHEN decision='deny' THEN 1 ELSE 0 END) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY crawler_id ORDER BY COUNT(*) DESC LIMIT 50", (since,))]
            by_country = [{'country': r[0], 'requests': r[1]} for r in con.execute(
                "SELECT country,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY country ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
            by_site = [{'host': r[0], 'requests': r[1]} for r in con.execute(
                "SELECT host,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY host ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
            top_urls = [{'host': r[0], 'path': r[1], 'requests': r[2]} for r in con.execute(
                "SELECT host,path,COUNT(*) FROM access_events WHERE ts>=? AND crawler_id<>'' GROUP BY host,path ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
        return {'days': days, 'total': total, 'verified': verified, 'denied': denied,
                'by_crawler': by_crawler, 'by_country': by_country, 'by_site': by_site, 'top_urls': top_urls}

    @staticmethod
    def _policy_decision(policy, reason):
        if policy == 'allow' or policy == 'monitor':
            return 'allow', reason + '_' + policy
        if policy == 'block':
            return 'deny', reason + '_block'
        return 'challenge', reason + '_challenge'

    def new_challenge(self, browser_id, mode='pow'):
        now = int(time.time())
        payload = {
            'typ': 'challenge', 'jti': secrets.token_hex(16), 'nonce': secrets.token_hex(24),
            'browser': stable_hash(browser_id),
            'iat': now, 'exp': now + int(self.cfg.get('challenge_ttl_seconds', 180)),
            'difficulty': max(8, min(22, int(self.cfg.get('pow_difficulty', 17)))),
            'mode': 'slider' if mode == 'slider' else 'pow'
        }
        if payload['mode'] == 'slider':
            payload['target'] = secrets.randbelow(175) + 78
        return sign_payload(payload, self.cfg['secret']), payload

    def verify_challenge(self, token, counter, browser_id):
        payload = verify_payload(token, self.cfg['secret'])
        now = int(time.time())
        if not payload or payload.get('typ') != 'challenge':
            return False, 'invalid_challenge'
        if payload.get('mode', 'pow') != 'pow':
            return False, 'wrong_challenge_mode'
        if int(payload.get('exp', 0)) < now or int(payload.get('iat', now + 1)) > now + 30:
            return False, 'challenge_expired'
        if not browser_id or payload.get('browser') != stable_hash(browser_id):
            return False, 'browser_cookie_mismatch'
        nonce = payload.get('nonce', '')
        if not isinstance(nonce, str) or len(nonce) < 32:
            return False, 'invalid_nonce'
        if not valid_pow(nonce, counter, payload.get('difficulty', 17)):
            return False, 'proof_invalid'
        if not self.consume_challenge(payload.get('jti', '')):
            return False, 'challenge_replayed'
        pass_payload = {
            'typ': 'pass', 'iat': now,
            'exp': now + int(self.cfg.get('cookie_ttl_seconds', 43200)),
            'browser': stable_hash(browser_id)
        }
        return True, sign_payload(pass_payload, self.cfg['secret'])

    def issue_escalation_ticket(self, token, original, ip, ua):
        """Burn the PoW token and issue a short, one-use slider handoff cookie."""
        now = int(time.time())
        payload = verify_payload(token, self.cfg['secret'])
        if not payload or payload.get('typ') != 'challenge' or payload.get('mode', 'pow') != 'pow':
            return None, 'invalid_pow_challenge'
        if int(payload.get('exp', 0)) < now or int(payload.get('iat', now + 1)) > now + 30:
            return None, 'challenge_expired'
        if payload.get('ip') != stable_hash(ip) or payload.get('ua') != stable_hash(ua):
            return None, 'client_binding_mismatch'
        if not self.cfg.get('slider_enabled', True):
            return None, 'slider_disabled'
        if not self.consume_rate_limit('escalate', ip,
                                       self.cfg.get('escalate_rate_max', 5),
                                       self.cfg.get('escalate_rate_window', 600)):
            return None, 'escalation_rate_limited'
        if not self.consume_challenge(payload.get('jti', '')):
            return None, 'challenge_replayed'
        if (not isinstance(original, str) or not original.startswith('/') or original.startswith('//')
                or '\\' in original or any(ord(ch) < 32 for ch in original) or len(original) > 2048):
            original = '/'
        ticket = {
            'typ': 'slider_handoff', 'jti': secrets.token_hex(16),
            'ip': stable_hash(ip), 'ua': stable_hash(ua),
            'iat': now, 'exp': now + 120, 'original': original
        }
        return sign_payload(ticket, self.cfg['secret']), 'ok'

    def consume_escalation_ticket(self, cookie_header, ip, ua):
        name = self.cfg.get('escalate_cookie_name', 'btjsc_escalate')
        token = ''
        for part in (cookie_header or '').split(';'):
            key, sep, value = part.strip().partition('=')
            if sep and key == name:
                token = value
                break
        payload = verify_payload(token, self.cfg['secret'])
        now = int(time.time())
        if (not payload or payload.get('typ') != 'slider_handoff'
                or int(payload.get('exp', 0)) < now
            or payload.get('ip') != stable_hash(ip)
                or payload.get('ua') != stable_hash(ua)):
            return None
        if not self.consume_challenge(payload.get('jti', '')):
            return None
        original = payload.get('original', '/')
        if (not isinstance(original, str) or not original.startswith('/') or original.startswith('//')
                or '\\' in original or any(ord(ch) < 32 for ch in original) or len(original) > 2048):
            return '/'
        return original

    def verify_slider(self, token, distance, trace, duration, browser_id):
        """Validate a short-lived, one-use slider interaction transcript."""
        payload = verify_payload(token, self.cfg['secret'])
        now = int(time.time())
        if not payload or payload.get('typ') != 'challenge' or payload.get('mode') != 'slider':
            return False, 'invalid_slider_challenge'
        if int(payload.get('exp', 0)) < now or int(payload.get('iat', now + 1)) > now + 30:
            return False, 'challenge_expired'
        if not browser_id or payload.get('browser') != stable_hash(browser_id):
            return False, 'browser_cookie_mismatch'
        try:
            distance = float(distance)
            duration = int(duration)
            target = float(payload.get('target'))
            min_ms = max(500, min(5000, int(self.cfg.get('slider_min_ms', 850))))
            max_ms = max(min_ms + 1000, min(30000, int(self.cfg.get('slider_max_ms', 20000))))
            tolerance = max(2, min(12, int(self.cfg.get('slider_tolerance_px', 5))))
        except Exception:
            return False, 'invalid_slider_values'
        if not (0 <= distance <= 300 and abs(distance - target) <= tolerance):
            return False, 'slider_target_mismatch'
        if not isinstance(trace, list) or not (6 <= len(trace) <= 100):
            return False, 'slider_trace_invalid'
        points = []
        try:
            for point in trace:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    return False, 'slider_trace_invalid'
                x, t = float(point[0]), int(point[1])
                if not (0 <= x <= 320 and 0 <= t <= max_ms):
                    return False, 'slider_trace_invalid'
                points.append((x, t))
        except Exception:
            return False, 'slider_trace_invalid'
        if abs(points[0][0]) > 5 or points[0][1] > 150:
            return False, 'slider_trace_invalid'
        if abs(points[-1][0] - distance) > 3:
            return False, 'slider_trace_endpoint_mismatch'
        elapsed = points[-1][1] - points[0][1]
        if elapsed < min_ms or elapsed > max_ms or abs(duration - elapsed) > 500:
            return False, 'slider_timing_invalid'
        positive_steps = 0
        previous_x, previous_t = points[0]
        moving_deltas = []
        for x, t in points[1:]:
            if t <= previous_t or x < previous_x - 3 or x - previous_x > 80:
                return False, 'slider_trace_unrealistic'
            dx = x - previous_x
            if dx > 0.8:
                positive_steps += 1
                moving_deltas.append(dx)
            previous_x, previous_t = x, t
        if positive_steps < 5 or not moving_deltas:
            return False, 'slider_trace_too_short'
        if not self.consume_challenge(payload.get('jti', '')):
            return False, 'challenge_replayed'
        pass_payload = {
            'typ': 'pass', 'iat': now,
            'exp': now + int(self.cfg.get('cookie_ttl_seconds', 43200)),
            'browser': stable_hash(browser_id)
        }
        return True, sign_payload(pass_payload, self.cfg['secret'])


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    max_concurrent = 64

    def __init__(self, server_address, RequestHandlerClass, runtime):
        import threading
        self.runtime = runtime
        self._slots = threading.BoundedSemaphore(self.max_concurrent)
        super(ThreadingHTTPServer, self).__init__(server_address, RequestHandlerClass)

    def process_request(self, request, client_address):
        if not self._slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super(ThreadingHTTPServer, self).process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super(ThreadingHTTPServer, self).process_request_thread(request, client_address)
        finally:
            self._slots.release()


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'BTJSChallenge/0.2'

    def log_message(self, fmt, *args):
        # Avoid writing full URLs and user input to stderr; structured audit log is used.
        return

    def _send(self, status, body=b'', content_type='text/plain; charset=utf-8', headers=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('X-Accel-Expires', '0')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD' and body:
            self.wfile.write(body)

    def _authorized_local_proxy(self):
        cfg = self.server.runtime.cfg
        supplied = self.headers.get('X-BTJSC-Key', '')
        return bool(supplied) and __import__('hmac').compare_digest(supplied, cfg.get('secret', ''))

    def _read_body(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except Exception:
            size = -1
        limit = int(self.server.runtime.cfg.get('max_body_bytes', 8192))
        if size < 0 or size > limit:
            return None
        return self.rfile.read(size) if size else b''

    def _origin_matches_host(self):
        origin = self.headers.get('Origin', '')
        host = self.headers.get('X-BTJSC-Host', '')
        try:
            parsed = urllib.parse.urlsplit(origin)
            origin_host = (parsed.hostname or '').rstrip('.').lower()
            req_host = (urllib.parse.urlsplit('//' + host).hostname or '').rstrip('.').lower()
        except Exception:
            return False
        return bool(origin and origin_host and origin_host == req_host
                    and parsed.scheme in ('http', 'https')
                    and not parsed.username and not parsed.password)

    @staticmethod
    def _safe_original(value):
        if (not isinstance(value, str) or not value.startswith('/') or value.startswith('//')
                or '\\' in value or any(ord(c) < 32 for c in value) or len(value) > 2048):
            return '/'
        return value

    def do_GET(self):
        runtime = self.server.runtime
        path = urllib.parse.urlsplit(self.path).path
        if path == '/health':
            self._send(200, b'{"ok":true}', 'application/json; charset=utf-8')
            return
        if path == '/authorize':
            if not self._authorized_local_proxy():
                self._send(403, b'forbidden')
                return
            decision, reason, context = runtime.authorize(self.headers)
            if decision == 'allow':
                self._send(204, b'', headers={'X-BTJSC-Action': 'allow', 'X-BTJSC-Reason': reason})
            elif decision == 'challenge':
                self._send(401, b'challenge', headers={'X-BTJSC-Action': 'challenge', 'X-BTJSC-Reason': reason})
            else:
                self._send(403, b'challenge required', headers={'X-BTJSC-Action': 'deny', 'X-BTJSC-Reason': reason})
            return
        if path == '/challenge':
            if not self._authorized_local_proxy():
                self._send(403, b'forbidden')
                return
            ip, ua, host, original, method, accept, fetch_mode, fetch_dest, scheme = runtime.client_context(self.headers)
            if not ip or ip == '0.0.0.0':
                self._send(400, b'bad client ip')
                return
            original = self._safe_original(original)
            mode, risk = runtime.select_verification_mode(ua, method, accept, fetch_mode, fetch_dest)
            runtime.log(ip, host, original, ua, runtime.ip_country(ip), {'name': '', 'kind': 'normal', 'verified': False},
                        'challenge', 'selected_mode_%s' % mode)
            # The HTML shell contains no signed challenge. A fresh challenge is
            # fetched through /challenge/init with an explicit no-cache request.
            if mode == 'slider':
                self._serve_slider(original, host, scheme)
            else:
                self._serve_challenge(original, host, scheme)
            return
        if path == '/slider':
            if not self._authorized_local_proxy():
                self._send(403, b'forbidden')
                return
            # Kept as a compatibility endpoint for old internal links. The
            # 0.2.5 flow selects slider directly and does not use escalation.
            self._send(404, b'slider handoff is disabled')
            return
        self._send(404, b'not found')

    def _serve_challenge(self, original, host, scheme):
        script_path = os.path.join(BASE, 'static', 'challenge.js')
        try:
            with open(script_path, 'r', encoding='utf-8') as fh:
                script = fh.read()
        except Exception:
            self._send(500, b'challenge script missing')
            return
        csp_nonce = secrets.token_urlsafe(18)
        runtime = self.server.runtime
        route = runtime.cfg.get('route_id', 'btjsc')
        data = json.dumps({'init_url': '/__%s/challenge/init' % route,
                           'original': original}, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        html = ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>正在验证浏览器</title><meta name=\"robots\" content=\"noindex,nofollow\">"
                "<style nonce=\"%s\">body{margin:0;background:#f4f6f9;color:#1f2937;font:15px/1.7 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;display:grid;min-height:100vh;place-items:center}.card{width:min(92vw,460px);box-sizing:border-box;background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:30px;box-shadow:0 12px 40px #1111}.shield{font-size:32px}.muted{color:#6b7280}.bar{height:7px;background:#e5e7eb;border-radius:9px;overflow:hidden;margin:18px 0}.bar span{display:block;height:100%%;width:0;background:#2563eb;transition:width .15s}.small{font-size:12px;color:#6b7280}</style></head><body><main class=\"card\"><div class=\"shield\">🛡️</div><h2>正在检查浏览器</h2><p class=\"muted\">此网站正在执行自动安全验证。验证成功后将自动继续访问。</p><div class=\"bar\"><span id=\"progress\"></span></div><p id=\"status\">初始化 JavaScript 验证……</p><p class=\"small\">请保持页面打开，不需要输入密码或下载软件。</p></main>"
                "<script nonce=\"%s\">window.BTJSC_DATA=%s;</script><script nonce=\"%s\">%s</script></body></html>" %
                (csp_nonce, csp_nonce, data, csp_nonce, script))
        headers = {
            'Content-Security-Policy': "default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" % (csp_nonce, csp_nonce),
            'X-Frame-Options': 'DENY'
        }
        self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8', headers)

    def _serve_slider(self, original, host, scheme):
        script_path = os.path.join(BASE, 'static', 'slider.js')
        try:
            with open(script_path, 'r', encoding='utf-8') as fh:
                script = fh.read()
        except Exception:
            self._send(500, b'slider script missing')
            return
        csp_nonce = secrets.token_urlsafe(18)
        runtime = self.server.runtime
        route = runtime.cfg.get('route_id', 'btjsc')
        data = json.dumps({
            'init_url': '/__%s/challenge/init' % route,
            'original': original
        }, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        html = ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>请完成安全验证</title><meta name=\"robots\" content=\"noindex,nofollow\">"
                "<style nonce=\"%s\">*{box-sizing:border-box}body{margin:0;background:#f4f6f9;color:#1f2937;font:15px/1.7 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;display:grid;min-height:100vh;place-items:center}.card{width:min(92vw,470px);background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:28px;box-shadow:0 12px 40px #1111}.shield{font-size:30px}.muted{color:#667085}.track{height:48px;position:relative;margin:26px 0 16px;background:#edf1f6;border:1px solid #d5dce6;border-radius:8px;touch-action:none;user-select:none}.target{position:absolute;top:0;bottom:0;width:44px;border:2px dashed #2563eb;background:#dbeafe;border-radius:6px}.thumb{position:absolute;top:-1px;left:0;width:46px;height:48px;border-radius:8px;background:#2563eb;color:white;display:grid;place-items:center;cursor:grab;touch-action:none;box-shadow:0 2px 7px #174ea655}.thumb:active{cursor:grabbing}.status{min-height:28px}.small{font-size:12px;color:#667085}</style></head><body><main class=\"card\"><div class=\"shield\">🛡️</div><h2>完成滑块验证</h2><p class=\"muted\">为确认当前浏览器操作正常，请将滑块拖动到右侧标记位置。</p><div class=\"track\" id=\"track\"><div class=\"target\" id=\"target\"></div><button class=\"thumb\" id=\"thumb\" type=\"button\" aria-label=\"拖动滑块\">➜</button></div><p class=\"status\" id=\"status\">按住滑块并拖动</p><p class=\"small\">本站不会要求输入密码、下载软件或提供支付信息。</p></main>"
                "<script nonce=\"%s\">window.BTJSC_SLIDER=%s;</script><script nonce=\"%s\">%s</script></body></html>" %
                (csp_nonce, csp_nonce, data, csp_nonce, script))
        headers = {
            'Content-Security-Policy': "default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" % (csp_nonce, csp_nonce),
            'X-Frame-Options': 'DENY'
        }
        self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8', headers)

    def do_POST(self):
        runtime = self.server.runtime
        path = urllib.parse.urlsplit(self.path).path
        if path not in ('/verify', '/escalate', '/challenge-init'):
            self._send(404, b'not found')
            return
        if not self._authorized_local_proxy():
            self._send(403, b'forbidden')
            return
        if not self._origin_matches_host():
            self._send(403, b'origin rejected')
            return
        try:
            client_ip = str(ipaddress.ip_address(self.headers.get('X-BTJSC-Client-IP', '').strip()))
        except Exception:
            self._send(400, b'bad client ip')
            return
        ip, ua, host, request_path, method, accept, fetch_mode, fetch_dest, scheme = runtime.client_context(self.headers)
        if path == '/challenge-init':
            init_body = self._read_body()
            if init_body is None:
                self._send(413, b'body too large')
                return
            if init_body.strip() not in (b'', b'{}'):
                self._send(400, b'invalid challenge initialization request')
                return
            if not runtime.consume_rate_limit('challenge_init', client_ip,
                                               runtime.cfg.get('challenge_rate_max', 120),
                                               runtime.cfg.get('challenge_rate_window', 300)):
                self._send(429, b'too many challenge initializations')
                return
            browser_id, created = runtime.browser_identity(self.headers.get('X-BTJSC-Cookie', ''), create=True)
            mode, _risk = runtime.select_verification_mode(ua, method, accept, fetch_mode, fetch_dest)
            token, challenge = runtime.new_challenge(browser_id, mode=mode)
            route = runtime.cfg.get('route_id', 'btjsc')
            response = {
                'token': token,
                'mode': challenge.get('mode', 'pow'),
                'verify_url': '/__%s/verify' % route
            }
            if challenge.get('mode') == 'slider':
                response['target'] = int(challenge.get('target', 160))
                response['tolerance'] = max(2, min(12, int(runtime.cfg.get('slider_tolerance_px', 5))))
            else:
                response.update({'nonce': challenge['nonce'], 'difficulty': challenge['difficulty']})
            headers = {}
            if created:
                cookie_name = runtime.cfg.get('identity_cookie_name', 'btjsc_id')
                identity_ttl = max(3600, min(2592000, int(runtime.cfg.get('identity_cookie_ttl_seconds', 604800))))
                secure = '; Secure' if scheme == 'https' else ''
                headers['Set-Cookie'] = '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s' % (
                    cookie_name, browser_id, identity_ttl, secure)
            self._send(200, json.dumps(response).encode('utf-8'),
                       'application/json; charset=utf-8', headers)
            return
        if not runtime.consume_rate_limit('verify', client_ip,
                                           runtime.cfg.get('verify_rate_max', 240),
                                           runtime.cfg.get('verify_rate_window', 60)):
            self._send(429, b'too many verification attempts')
            return
        raw = self._read_body()
        if raw is None:
            self._send(413, b'body too large')
            return
        try:
            data = json.loads(raw.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('JSON object required')
        except Exception:
            self._send(400, b'invalid json')
            return
        browser_id, _created = runtime.browser_identity(self.headers.get('X-BTJSC-Cookie', ''), create=False)
        if not browser_id:
            self._send(403, json.dumps({'ok': False, 'error': 'browser_cookie_missing'}).encode('utf-8'),
                       'application/json; charset=utf-8')
            return
        if path == '/escalate':
            self._send(404, b'escalation disabled: verification modes are exclusive')
            return

        token = data.get('token', '')
        if 'counter' in data:
            ok, result = runtime.verify_challenge(token, data.get('counter'), browser_id)
            log_reason = 'proof_of_work'
        else:
            ok, result = runtime.verify_slider(token, data.get('distance'), data.get('trace'),
                                               data.get('duration'), browser_id)
            log_reason = 'slider_interaction'
        if not ok:
            self._send(403, json.dumps({'ok': False, 'error': result}).encode('utf-8'),
                       'application/json; charset=utf-8')
            return
        cookie_name = runtime.cfg.get('cookie_name', 'btjsc_pass')
        ttl = int(runtime.cfg.get('cookie_ttl_seconds', 43200))
        secure = '; Secure' if scheme == 'https' else ''
        cookie = '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s' % (cookie_name, result, ttl, secure)
        runtime.log(ip, host, '/', ua, runtime.ip_country(ip),
                    {'name': 'js_challenge', 'kind': 'challenge', 'verified': False},
                    'pass', log_reason)
        self._send(204, b'', headers={'Set-Cookie': cookie})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default=DEFAULT_CONFIG)
    args = parser.parse_args()
    runtime = Runtime(args.config)
    host = runtime.cfg.get('listen_host', '127.0.0.1')
    port = int(runtime.cfg.get('listen_port', 18372))
    if host not in ('127.0.0.1', '::1', 'localhost'):
        raise RuntimeError('安全限制：服务只能监听 loopback 地址')
    server = ThreadingHTTPServer((host, port), Handler, runtime)
    print('BT JS Challenge listening on %s:%d' % (host, port), flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
