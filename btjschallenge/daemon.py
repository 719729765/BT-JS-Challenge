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
from lib.security import GeoDatabase, BotVerifier, sign_payload, verify_payload, stable_hash, valid_pow

DEFAULT_CONFIG = '/www/server/btjschallenge/config.json'


def load_config(path):
    with open(path, 'r', encoding='utf-8') as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict) or not cfg.get('secret'):
        raise RuntimeError('配置缺失或 secret 未初始化')
    return cfg


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec='seconds')


class Runtime(object):
    def __init__(self, cfg_path):
        self.cfg_path = cfg_path
        self.cfg = load_config(cfg_path)
        self.geo = GeoDatabase(self.cfg.get('geo_csv', ''))
        self.bot = BotVerifier()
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
                self._init_db()
            else:
                self.cfg = fresh
                if fresh.get('geo_csv') != self.geo.path:
                    self.geo = GeoDatabase(fresh.get('geo_csv', ''))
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
        record = {
            'time': now_iso(), 'ip': ip, 'host': host[:253], 'path': path[:2048],
            'ua': ua[:512], 'country': country, 'bot': bot.get('name', ''),
            'bot_kind': bot.get('kind', ''), 'bot_verified': bool(bot.get('verified')),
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

    def cookie_valid(self, cookie_header, ip, ua):
        name = self.cfg.get('cookie_name', 'btjsc_pass')
        token = ''
        for part in (cookie_header or '').split(';'):
            key, sep, value = part.strip().partition('=')
            if sep and key == name:
                token = value
                break
        payload = verify_payload(token, self.cfg['secret'])
        if not payload or payload.get('typ') != 'pass':
            return False
        if int(payload.get('exp', 0)) < int(time.time()):
            return False
        return (payload.get('ip') == stable_hash(ip) and payload.get('ua') == stable_hash(ua))

    def authorize(self, headers):
        self.reload_config()
        ip, ua, host, path, method, accept, fetch_mode, fetch_dest, scheme = self.client_context(headers)
        cookie = headers.get('X-BTJSC-Cookie', '')
        country = self.ip_country(ip)
        bot = self.bot.classify(ua, ip)
        mode = self.cfg.get('mode', 'monitor')
        if not self.cfg.get('enabled') or mode == 'monitor':
            decision, reason = 'allow', 'monitor_mode'
        elif bot.get('kind') == 'search_candidate' and bot.get('verified') and self.cfg.get('verified_search_bots', True):
            decision, reason = 'allow', 'verified_search_bot'
        else:
            bot_policy = None
            if bot.get('kind') == 'ai':
                bot_policy = self.cfg.get('ai_bot_policy', 'challenge')
            elif bot.get('kind') == 'social_preview':
                bot_policy = self.cfg.get('social_bot_policy', 'monitor')
            if bot_policy == 'block':
                decision, reason = 'deny', bot.get('kind', 'bot') + '_blocked'
            elif bot_policy == 'allow':
                decision, reason = 'allow', bot.get('kind', 'bot') + '_explicit_allow'
            elif bot_policy == 'challenge' and not self.cookie_valid(cookie, ip, ua):
                if self.is_navigation(method, accept, fetch_mode, fetch_dest):
                    decision, reason = 'challenge', bot.get('kind', 'bot') + '_challenge'
                else:
                    decision, reason = 'deny', 'bot_challenge_requires_document'
            elif self.cookie_valid(cookie, ip, ua):
                decision, reason = 'allow', 'valid_pass_cookie'
            elif method in ('GET', 'HEAD') and not self.is_navigation(method, accept, fetch_mode, fetch_dest) and (fetch_dest in ('image', 'style', 'script', 'font') or accept.startswith(('image/', 'text/css', 'font/'))):
                decision, reason = 'allow', 'static_asset_no_challenge'
            elif country == 'ZZ':
                policy = self.cfg.get('unknown_country_policy', 'monitor')
                if policy == 'challenge' and not self.is_navigation(method, accept, fetch_mode, fetch_dest):
                    decision, reason = 'deny', 'unknown_country_challenge_requires_document'
                else:
                    decision, reason = self._policy_decision(policy, 'unknown_country')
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

    @staticmethod
    def _policy_decision(policy, reason):
        if policy == 'allow' or policy == 'monitor':
            return 'allow', reason + '_' + policy
        if policy == 'block':
            return 'deny', reason + '_block'
        return 'challenge', reason + '_challenge'

    def new_challenge(self, ip, ua):
        now = int(time.time())
        payload = {
            'typ': 'challenge', 'jti': secrets.token_hex(16), 'nonce': secrets.token_hex(24),
            'ip': stable_hash(ip), 'ua': stable_hash(ua),
            'iat': now, 'exp': now + int(self.cfg.get('challenge_ttl_seconds', 180)),
            'difficulty': max(8, min(22, int(self.cfg.get('pow_difficulty', 17))))
        }
        return sign_payload(payload, self.cfg['secret']), payload

    def verify_challenge(self, token, counter, ip, ua):
        payload = verify_payload(token, self.cfg['secret'])
        now = int(time.time())
        if not payload or payload.get('typ') != 'challenge':
            return False, 'invalid_challenge'
        if int(payload.get('exp', 0)) < now or int(payload.get('iat', now + 1)) > now + 30:
            return False, 'challenge_expired'
        if payload.get('ip') != stable_hash(ip) or payload.get('ua') != stable_hash(ua):
            return False, 'client_binding_mismatch'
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
            'ip': stable_hash(ip), 'ua': stable_hash(ua)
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
    server_version = 'BTJSChallenge/0.1'

    def log_message(self, fmt, *args):
        # Avoid writing full URLs and user input to stderr; structured audit log is used.
        return

    def _send(self, status, body=b'', content_type='text/plain; charset=utf-8', headers=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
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

    def do_GET(self):
        runtime = self.server.runtime
        if self.path == '/health':
            self._send(200, b'{"ok":true}', 'application/json; charset=utf-8')
            return
        if self.path == '/authorize':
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
        if self.path == '/challenge':
            if not self._authorized_local_proxy():
                self._send(403, b'forbidden')
                return
            ip, ua, host, original, method, accept, fetch_mode, fetch_dest, scheme = runtime.client_context(self.headers)
            if not ip or ip == '0.0.0.0':
                self._send(400, b'bad client ip')
                return
            if not original.startswith('/') or original.startswith('//') or chr(92) in original or any(ord(c) < 32 for c in original):
                original = '/'
            token, challenge = runtime.new_challenge(ip, ua)
            self._serve_challenge(token, challenge, original, host, scheme)
            return
        self._send(404, b'not found')

    def _serve_challenge(self, token, challenge, original, host, scheme):
        script_path = os.path.join(BASE, 'static', 'challenge.js')
        try:
            with open(script_path, 'r', encoding='utf-8') as fh:
                script = fh.read()
        except Exception:
            self._send(500, b'challenge script missing')
            return
        csp_nonce = secrets.token_urlsafe(18)
        runtime = self.server.runtime
        data = json.dumps({'token': token, 'nonce': challenge['nonce'], 'difficulty': challenge['difficulty'],
                           'original': original, 'verify_url': '/__%s/verify' % runtime.cfg.get('route_id', 'btjsc')}, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        html = ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>正在验证浏览器</title><meta name=\"robots\" content=\"noindex,nofollow\">"
                "<style nonce=\"%s\">body{margin:0;background:#f4f6f9;color:#1f2937;font:15px/1.7 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;display:grid;min-height:100vh;place-items:center}.card{width:min(92vw,460px);box-sizing:border-box;background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:30px;box-shadow:0 12px 40px #1111}.shield{font-size:32px}.muted{color:#6b7280}.bar{height:7px;background:#e5e7eb;border-radius:9px;overflow:hidden;margin:18px 0}.bar span{display:block;height:100%%;width:0;background:#2563eb;transition:width .15s}.small{font-size:12px;color:#6b7280}</style></head><body><main class=\"card\"><div class=\"shield\">🛡️</div><h2>正在检查浏览器</h2><p class=\"muted\">此网站正在执行自动安全验证。验证成功后将自动继续访问。</p><div class=\"bar\"><span id=\"progress\"></span></div><p id=\"status\">初始化 JavaScript 验证……</p><p class=\"small\">请保持页面打开，不需要输入密码或下载软件。</p></main>"
                "<script nonce=\"%s\">window.BTJSC_DATA=%s;</script><script nonce=\"%s\">%s</script></body></html>" %
                (csp_nonce, csp_nonce, data, csp_nonce, script))
        headers = {
            'Content-Security-Policy': "default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" % (csp_nonce, csp_nonce),
            'X-Frame-Options': 'DENY'
        }
        self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8', headers)

    def do_POST(self):
        runtime = self.server.runtime
        if self.path == '/verify':
            if not self._authorized_local_proxy():
                self._send(403, b'forbidden')
                return
            try:
                client_ip = str(ipaddress.ip_address(self.headers.get('X-BTJSC-Client-IP', '').strip()))
            except Exception:
                self._send(400, b'bad client ip')
                return
            if not runtime.consume_rate_limit('verify', client_ip,
                                               runtime.cfg.get('verify_rate_max', 240),
                                               runtime.cfg.get('verify_rate_window', 60)):
                self._send(429, b'too many verification attempts')
                return
            origin = self.headers.get('Origin', '')
            host = self.headers.get('X-BTJSC-Host', '')
            parsed = urllib.parse.urlsplit(origin)
            origin_host = (parsed.hostname or '').rstrip('.').lower()
            try:
                req_host = urllib.parse.urlsplit('//' + host).hostname or ''
                req_host = req_host.rstrip('.').lower()
            except Exception:
                req_host = ''
            if not origin or origin_host != req_host or parsed.scheme not in ('http', 'https') or parsed.username or parsed.password:
                self._send(403, b'origin rejected')
                return
            raw = self._read_body()
            if raw is None:
                self._send(413, b'body too large')
                return
            try:
                data = json.loads(raw.decode('utf-8'))
                token = data.get('token', '')
                counter = data.get('counter')
            except Exception:
                self._send(400, b'invalid json')
                return
            ip, ua, host, path, method, accept, fetch_mode, fetch_dest, scheme = runtime.client_context(self.headers)
            ok, result = runtime.verify_challenge(token, counter, ip, ua)
            if not ok:
                self._send(403, json.dumps({'ok': False, 'error': result}).encode('utf-8'), 'application/json; charset=utf-8')
                return
            cookie_name = runtime.cfg.get('cookie_name', 'btjsc_pass')
            ttl = int(runtime.cfg.get('cookie_ttl_seconds', 43200))
            secure = '; Secure' if scheme == 'https' else ''
            cookie = '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s' % (cookie_name, result, ttl, secure)
            runtime.log(ip, host, '/', ua, runtime.ip_country(ip), {'name': 'js_challenge', 'kind': 'challenge', 'verified': False}, 'pass', 'proof_of_work')
            self._send(204, b'', headers={'Set-Cookie': cookie})
            return
        self._send(404, b'not found')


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
