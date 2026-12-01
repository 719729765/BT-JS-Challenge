# -*- coding: utf-8 -*-
"""Offline IP geolocation and challenge primitives for BT JS Challenge."""
import base64
import csv
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _b64d(value):
    value = value.encode('ascii') if isinstance(value, str) else value
    return base64.urlsafe_b64decode(value + b'=' * ((4 - len(value) % 4) % 4))


def stable_hash(value):
    return hashlib.sha256((value or '').encode('utf-8', 'ignore')).hexdigest()


def sign_payload(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    encoded = _b64e(raw)
    mac = hmac.new(secret.encode('utf-8'), encoded.encode('ascii'), hashlib.sha256).digest()
    return encoded + '.' + _b64e(mac)


def verify_payload(token, secret):
    if not isinstance(token, str) or len(token) > 8192 or token.count('.') != 1:
        return None
    encoded, signature = token.split('.', 1)
    if not encoded or not signature or not re.fullmatch(r'[A-Za-z0-9_-]+', encoded) or not re.fullmatch(r'[A-Za-z0-9_-]+', signature):
        return None
    try:
        expected = _b64e(hmac.new(secret.encode('utf-8'), encoded.encode('ascii'), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(_b64d(encoded).decode('utf-8'))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def has_leading_zero_bits(digest, bits):
    if bits <= 0:
        return True
    full, rem = bits // 8, bits % 8
    if digest[:full] != b'\x00' * full:
        return False
    return not rem or (digest[full] >> (8 - rem)) == 0


def valid_pow(nonce, counter, difficulty):
    try:
        counter, difficulty = int(counter), int(difficulty)
    except Exception:
        return False
    if counter < 0 or counter > 50000000 or difficulty < 0 or difficulty > 22:
        return False
    digest = hashlib.sha256((nonce + ':' + str(counter)).encode('ascii')).digest()
    return has_leading_zero_bits(digest, difficulty)


def _open_csv(path):
    if str(path).lower().endswith('.gz'):
        return gzip.open(path, 'rt', newline='', encoding='utf-8-sig')
    return open(path, 'r', newline='', encoding='utf-8-sig')


class GeoDatabase(object):
    """Local-only country DB. Supports legacy CIDR CSV or indexed SQLite ranges."""
    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._table = {}
        self._prefixes = {4: [], 6: []}
        self._loaded = False
        self._conn = None
        self._lock = threading.RLock()
        self._count = 0
        self._sqlite_mode = str(path).lower().endswith(('.sqlite', '.sqlite3', '.db'))

    @property
    def record_count(self):
        self.load()
        return self._count

    def _stat_key(self):
        st = os.stat(self.path)
        return (getattr(st, 'st_mtime_ns', st.st_mtime), st.st_size)

    def load(self, force=False):
        with self._lock:
            try:
                mtime = self._stat_key()
            except OSError:
                self._close_conn()
                self._table, self._prefixes, self._count = {}, {4: [], 6: []}, 0
                self._loaded = False
                return False
            if not force and self._loaded and mtime == self._mtime:
                return True
            if self._sqlite_mode:
                self._close_conn()
                try:
                    uri = 'file:' + self.path + '?mode=ro'
                    conn = sqlite3.connect(uri, uri=True, timeout=3, check_same_thread=False)
                    conn.execute('PRAGMA query_only=ON')
                    result = conn.execute('PRAGMA quick_check').fetchone()
                    if not result or result[0] != 'ok':
                        conn.close()
                        raise ValueError('国家数据库 SQLite 完整性检查失败')
                    row = conn.execute('SELECT COUNT(*) FROM ip_ranges').fetchone()
                    self._count = int(row[0]) if row else 0
                    self._conn = conn
                except Exception:
                    self._close_conn()
                    self._count = 0
                    self._loaded = False
                    return False
                self._table, self._prefixes = {}, {4: [], 6: []}
            else:
                table, prefixes = {}, {4: set(), 6: set()}
                try:
                    with open(self.path, 'r', newline='', encoding='utf-8-sig') as fh:
                        reader = csv.reader(fh)
                        for row in reader:
                            if not row or not row[0].strip() or row[0].lstrip().startswith('#'):
                                continue
                            if row[0].strip().lower() in ('network', 'cidr', 'ip_network'):
                                continue
                            if len(row) < 2:
                                continue
                            try:
                                net = ipaddress.ip_network(row[0].strip(), strict=False)
                                cc = row[1].strip().upper()
                                if not re.fullmatch(r'[A-Z]{2}', cc):
                                    continue
                                table[(net.version, net.prefixlen, int(net.network_address))] = cc
                                prefixes[net.version].add(net.prefixlen)
                            except Exception:
                                continue
                except Exception:
                    self._loaded = False
                    return False
                self._table = table
                self._prefixes = {4: sorted(prefixes[4], reverse=True), 6: sorted(prefixes[6], reverse=True)}
                self._count = len(table)
            self._mtime = mtime
            self._loaded = True
            return True

    def _close_conn(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def lookup(self, address):
        try:
            ip = ipaddress.ip_address(address)
            if getattr(ip, 'ipv4_mapped', None) is not None:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                return 'ZZ'
        except Exception:
            return 'ZZ'
        if not self.load():
            return 'ZZ'
        if self._sqlite_mode:
            with self._lock:
                try:
                    row = self._conn.execute(
                        'SELECT ip_end, country_code FROM ip_ranges '
                        'WHERE family=? AND ip_start<=? AND ip_end>=? '
                        'ORDER BY prefix_len DESC, ip_start DESC LIMIT 1',
                        (ip.version, sqlite3.Binary(ip.packed), sqlite3.Binary(ip.packed))
                    ).fetchone()
                    # New databases contain only mainland China ranges. Older
                    # full-country databases remain compatible during upgrade.
                    # A public IP not found in the CN-only database is overseas.
                    return 'CN' if row and row[1] == 'CN' else 'OV'
                except Exception:
                    return 'ZZ'
        bits, num = ip.max_prefixlen, int(ip)
        for prefix in self._prefixes[ip.version]:
            shift = bits - prefix
            network_int = (num >> shift) << shift if shift else num
            found = self._table.get((ip.version, prefix, network_int))
            if found:
                return 'CN' if found == 'CN' else 'OV'
        return 'OV'

    def ready(self):
        return self.load() and self._count > 0


def _create_ip_ranges_schema(conn):
    """Create the GeoIP table, falling back for SQLite engines without WITHOUT ROWID."""
    table_sql = (
        'CREATE TABLE ip_ranges ('
        'family INTEGER NOT NULL, '
        'ip_start BLOB NOT NULL, '
        'ip_end BLOB NOT NULL, '
        'country_code TEXT NOT NULL, '
        'prefix_len INTEGER NOT NULL DEFAULT 0, '
        'PRIMARY KEY (family, ip_start, prefix_len))'
    )
    try:
        conn.execute(table_sql + ' WITHOUT ROWID')
    except sqlite3.OperationalError as exc:
        # WITHOUT ROWID was added in SQLite 3.8.2. Some panel-managed Python
        # builds on older systems may link against an older SQLite runtime.
        # A normal rowid table has the same columns and constraints, so it is
        # a safe compatibility fallback; lookup behavior remains unchanged.
        message = str(exc).lower()
        if 'without' not in message or 'syntax' not in message:
            raise
        conn.execute(table_sql)
    conn.execute('CREATE INDEX idx_ip_ranges_lookup ON ip_ranges(family, ip_start, prefix_len)')


def _new_geo_db(path):
    tmp = path + '.tmp.' + str(os.getpid())
    conn = None
    try:
        if os.path.exists(tmp):
            os.unlink(tmp)
        conn = sqlite3.connect(tmp)
        conn.execute('PRAGMA journal_mode=DELETE')
        conn.execute('PRAGMA synchronous=FULL')
        _create_ip_ranges_schema(conn)
        return tmp, conn
    except Exception:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def _commit_geo_db(tmp, conn, output_path, count, minimum=1000):
    try:
        conn.commit()
        check = conn.execute('PRAGMA integrity_check').fetchone()
        if not check or check[0] != 'ok':
            raise ValueError('本地地区数据库完整性检查失败')
        actual = int(conn.execute('SELECT COUNT(*) FROM ip_ranges').fetchone()[0])
        conn.close()
        if actual < minimum:
            raise ValueError('有效地区记录过少：%d' % actual)
        os.replace(tmp, output_path)
        try:
            os.chmod(output_path, 0o640)
        except OSError:
            pass
        return actual
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def compact_geo_database_cn(database_path):
    """One-time migration: compact an older all-country SQLite DB to CN-only ranges.

    Returns the number of retained mainland-China ranges. The old database is
    left untouched unless the replacement passes integrity checks.
    """
    if not os.path.isfile(database_path) or not str(database_path).lower().endswith(('.sqlite', '.sqlite3', '.db')):
        return 0
    lock_path = database_path + '.cn-compact.lock'
    lock_fh = open(lock_path, 'a+')
    source = None
    try:
        try:
            import fcntl
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        source = sqlite3.connect('file:' + database_path + '?mode=ro', uri=True, timeout=5)
        total_row = source.execute('SELECT COUNT(*) FROM ip_ranges').fetchone()
        cn_row = source.execute("SELECT COUNT(*) FROM ip_ranges WHERE country_code='CN'").fetchone()
        total = int(total_row[0] if total_row else 0)
        cn_count = int(cn_row[0] if cn_row else 0)
        if total == cn_count:
            return cn_count
        if cn_count < 1:
            raise ValueError('旧数据库中没有中国大陆 IP 记录，保留原库以避免数据丢失')
        tmp, target = _new_geo_db(database_path)
        try:
            cursor = source.execute(
                "SELECT family,ip_start,ip_end,'CN',prefix_len FROM ip_ranges WHERE country_code='CN'"
            )
            batch = []
            copied = 0
            for row in cursor:
                batch.append(row)
                copied += 1
                if len(batch) >= 5000:
                    target.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
                    batch = []
            if batch:
                target.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
            _commit_geo_db(tmp, target, database_path, copied, minimum=1)
            return copied
        except Exception:
            try:
                target.close()
            except Exception:
                pass
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        if source is not None:
            source.close()
        try:
            import fcntl
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fh.close()


def import_dbip_csv(source_file, output_file):
    """Compile DB-IP Lite CSV (ip_start,ip_end,country) into local SQLite."""
    tmp, conn = _new_geo_db(output_file)
    count, batch = 0, []
    try:
        with _open_csv(source_file) as fh:
            reader = csv.reader(fh)
            first = True
            for row in reader:
                if not row or len(row) < 3:
                    continue
                if first and row[0].strip().lower() in ('ip_start', 'start_ip', 'first_ip'):
                    first = False
                    continue
                first = False
                try:
                    start = ipaddress.ip_address(row[0].strip())
                    end = ipaddress.ip_address(row[1].strip())
                    cc = row[2].strip().upper()
                    if start.version != end.version or int(start) > int(end) or cc != 'CN':
                        continue
                    batch.append((start.version, sqlite3.Binary(start.packed), sqlite3.Binary(end.packed), 'CN', 0))
                    count += 1
                    if len(batch) >= 5000:
                        conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
                        batch = []
                except Exception:
                    continue
        if batch:
            conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
        return _commit_geo_db(tmp, conn, output_file, count, minimum=1000)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def import_geolite_csv(blocks_files, locations_file, output_file):
    """Compile user-supplied GeoLite2 Country blocks + locations CSV into SQLite."""
    location_map = {}
    with _open_csv(locations_file) as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            cc = (row.get('country_iso_code') or row.get('registered_country_iso_code') or '').upper()
            if not re.fullmatch(r'[A-Z]{2}', cc):
                continue
            for key in ('geoname_id', 'country_geoname_id', 'registered_country_geoname_id'):
                value = row.get(key)
                if value and value.isdigit():
                    location_map[value] = cc
    tmp, conn = _new_geo_db(output_file)
    count, batch = 0, []
    try:
        for blocks in blocks_files:
            with _open_csv(blocks) as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    network = (row.get('network') or '').strip()
                    cc = ''
                    for field in ('geoname_id', 'registered_country_geoname_id', 'represented_country_geoname_id'):
                        ident = (row.get(field) or '').strip()
                        if ident and ident in location_map:
                            cc = location_map[ident]
                            break
                    if not network or cc != 'CN':
                        continue
                    try:
                        net = ipaddress.ip_network(network, strict=False)
                        batch.append((net.version, sqlite3.Binary(net.network_address.packed), sqlite3.Binary(net.broadcast_address.packed), 'CN', net.prefixlen))
                        count += 1
                        if len(batch) >= 5000:
                            conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
                            batch = []
                    except Exception:
                        continue
        if batch:
            conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
        return _commit_geo_db(tmp, conn, output_file, count, minimum=1000)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def import_cidr_csv(source_file, output_file):
    """Import a generic local CIDR,country_code CSV into SQLite."""
    tmp, conn = _new_geo_db(output_file)
    count, batch = 0, []
    try:
        with _open_csv(source_file) as fh:
            reader = csv.reader(fh)
            for row in reader:
                if not row or len(row) < 2 or row[0].lstrip().startswith('#'):
                    continue
                if row[0].strip().lower() in ('network', 'cidr', 'ip_network'):
                    continue
                try:
                    net = ipaddress.ip_network(row[0].strip(), strict=False)
                    cc = row[1].strip().upper()
                    if cc != 'CN':
                        continue
                    batch.append((net.version, sqlite3.Binary(net.network_address.packed), sqlite3.Binary(net.broadcast_address.packed), 'CN', net.prefixlen))
                    count += 1
                    if len(batch) >= 5000:
                        conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
                        batch = []
                except Exception:
                    continue
        if batch:
            conn.executemany('INSERT OR REPLACE INTO ip_ranges VALUES(?,?,?,?,?)', batch)
        return _commit_geo_db(tmp, conn, output_file, count, minimum=100)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


BOT_UA = {
    'googlebot': ('googlebot', ('googlebot.com', 'geo.googlebot.com')),
    'bingbot': ('bingbot', ('search.msn.com',)),
    'applebot': ('applebot', ('applebot.apple.com',)),
}
AI_UA = (
    ('GPTBot', 'gptbot'), ('ChatGPT-User', 'chatgpt-user'), ('OAI-SearchBot', 'oai-searchbot'),
    ('OAI-AdsBot', 'oai-adsbot'), ('ClaudeBot', 'claudebot'), ('Claude-User', 'claude-user'),
    ('Claude-SearchBot', 'claude-searchbot'), ('Claude-Agent', 'claude-agent'), ('CCBot', 'ccbot'),
    ('Bytespider', 'bytespider'),
    ('meta-externalagent', 'meta-externalagent'), ('TikTokSpider', 'tiktokspider'),
    ('PerplexityBot', 'perplexitybot'), ('Perplexity-User', 'perplexity-user'), ('MistralAI-User', 'mistralai-user'),
    ('Amzn-SearchBot', 'amzn-searchbot'), ('Amzn-User', 'amzn-user')
)
SOCIAL_UA = (
    ('facebookexternalhit', 'facebookexternalhit'), ('facebot', 'facebot'), ('twitterbot', 'twitterbot'),
    ('telegrambot', 'telegrambot'), ('whatsapp', 'whatsapp'), ('discordbot', 'discordbot'),
    ('linkedinbot', 'linkedinbot'), ('slackbot', 'slackbot')
)


class CrawlerRangeDB(object):
    """Offline imported official crawler CIDR snapshots; never fetches from request path."""
    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.ranges = {}
        self.lock = threading.RLock()

    def load(self, force=False):
        with self.lock:
            try:
                st = os.stat(self.path)
                stamp = (getattr(st, 'st_mtime_ns', st.st_mtime), st.st_size)
            except OSError:
                self.ranges, self.mtime = {}, None
                return False
            if not force and stamp == self.mtime:
                return True
            try:
                with open(self.path, 'r', encoding='utf-8') as fh:
                    data = json.load(fh)
                new = {}
                for crawler_id, spec in (data.get('crawlers') or {}).items():
                    nets = []
                    for value in spec.get('prefixes', []):
                        try:
                            net = ipaddress.ip_network(value, strict=False)
                            if net.network_address.is_global and net.broadcast_address.is_global:
                                nets.append(net)
                        except Exception:
                            continue
                    if nets:
                        new[crawler_id] = nets
                self.ranges, self.mtime = new, stamp
                return True
            except Exception:
                return False

    def matches(self, crawler_id, ip):
        self.load()
        try:
            address = ipaddress.ip_address(ip)
        except Exception:
            return False
        with self.lock:
            return any(address in net for net in self.ranges.get(crawler_id, []))

    def counts(self):
        self.load()
        with self.lock:
            return {key: len(value) for key, value in self.ranges.items()}


CRAWLER_CATALOG = {
    'googlebot': {'name': 'Googlebot', 'kind': 'search', 'token': 'googlebot', 'url': 'https://developers.google.com/static/crawling/ipranges/common-crawlers.json'},
    'bingbot': {'name': 'Bingbot', 'kind': 'search', 'token': 'bingbot', 'url': 'https://www.bing.com/toolbox/bingbot.json'},
    'applebot': {'name': 'Applebot', 'kind': 'search', 'token': 'applebot', 'url': 'https://search.developer.apple.com/applebot.json'},
    'baiduspider': {'name': 'Baiduspider', 'kind': 'search', 'token': 'baiduspider', 'url': ''},
    'yandexbot': {'name': 'YandexBot', 'kind': 'search', 'token': 'yandexbot', 'url': ''},
    'duckduckbot': {'name': 'DuckDuckBot', 'kind': 'search', 'token': 'duckduckbot', 'url': 'https://duckduckgo.com/duckduckbot.json'},
    'gptbot': {'name': 'GPTBot', 'kind': 'ai_training', 'token': 'gptbot', 'url': 'https://openai.com/gptbot.json'},
    'chatgpt-user': {'name': 'ChatGPT-User', 'kind': 'ai_user', 'token': 'chatgpt-user', 'url': 'https://openai.com/chatgpt-user.json'},
    'oai-searchbot': {'name': 'OAI-SearchBot', 'kind': 'ai_search', 'token': 'oai-searchbot', 'url': 'https://openai.com/searchbot.json'},
    'oai-adsbot': {'name': 'OAI-AdsBot', 'kind': 'ai_user', 'token': 'oai-adsbot', 'url': 'https://openai.com/adsbot.json'},
    'claudebot': {'name': 'ClaudeBot', 'kind': 'ai_training', 'token': 'claudebot', 'url': 'https://claude.com/crawling/bots.json'},
    'claude-user': {'name': 'Claude-User', 'kind': 'ai_user', 'token': 'claude-user', 'url': 'https://claude.com/crawling/bots.json'},
    'claude-searchbot': {'name': 'Claude-SearchBot', 'kind': 'ai_search', 'token': 'claude-searchbot', 'url': 'https://claude.com/crawling/bots.json'},
    'claude-agent': {'name': 'Claude-Agent', 'kind': 'ai_user', 'token': 'claude-agent', 'url': ''},
    'ccbot': {'name': 'CCBot', 'kind': 'ai_training', 'token': 'ccbot', 'url': 'https://index.commoncrawl.org/ccbot.json'},
    'bytespider': {'name': 'Bytespider', 'kind': 'ai_training', 'token': 'bytespider', 'url': ''},
    'applebot-extended': {'name': 'Applebot-Extended', 'kind': 'robots_only', 'token': 'applebot-extended', 'robots_agent': 'Applebot-Extended', 'url': ''},
    'google-extended': {'name': 'Google-Extended', 'kind': 'robots_only', 'token': 'google-extended', 'robots_agent': 'Google-Extended', 'url': ''},
    'amazonbot': {'name': 'Amazonbot', 'kind': 'ai_training', 'token': 'amazonbot', 'url': ''},
    'amzn-searchbot': {'name': 'Amzn-SearchBot', 'kind': 'search', 'token': 'amzn-searchbot', 'url': ''},
    'amzn-user': {'name': 'Amzn-User', 'kind': 'ai_user', 'token': 'amzn-user', 'url': ''},
    'meta-externalagent': {'name': 'Meta-ExternalAgent', 'kind': 'ai_training', 'token': 'meta-externalagent', 'url': ''},
    'tiktokspider': {'name': 'TikTokSpider', 'kind': 'ai_training', 'token': 'tiktokspider', 'url': ''},
    'perplexitybot': {'name': 'PerplexityBot', 'kind': 'ai_search', 'token': 'perplexitybot', 'url': 'https://www.perplexity.ai/perplexitybot.json'},
    'perplexity-user': {'name': 'Perplexity-User', 'kind': 'ai_user', 'token': 'perplexity-user', 'url': 'https://www.perplexity.ai/perplexity-user.json'},
    'mistralai-user': {'name': 'MistralAI-User', 'kind': 'ai_user', 'token': 'mistralai-user', 'url': 'https://mistral.ai/mistralai-user-ips.json'},
    'facebookexternalhit': {'name': 'Facebook Preview', 'kind': 'social_preview', 'token': 'facebookexternalhit', 'url': ''},
    'facebot': {'name': 'Facebot', 'kind': 'social_preview', 'token': 'facebot', 'url': ''},
    'twitterbot': {'name': 'Twitterbot', 'kind': 'social_preview', 'token': 'twitterbot', 'url': ''},
    'telegrambot': {'name': 'TelegramBot', 'kind': 'social_preview', 'token': 'telegrambot', 'url': ''},
    'whatsapp': {'name': 'WhatsApp Preview', 'kind': 'social_preview', 'token': 'whatsapp', 'url': ''},
    'discordbot': {'name': 'Discordbot', 'kind': 'social_preview', 'token': 'discordbot', 'url': ''},
    'linkedinbot': {'name': 'LinkedInBot', 'kind': 'social_preview', 'token': 'linkedinbot', 'url': ''},
    'slackbot': {'name': 'Slackbot', 'kind': 'social_preview', 'token': 'slackbot', 'url': ''}
}


# Canonical provider-owned crawler IP sources shown in the Spider UI. The Amazon
# sources are official HTML documentation pages containing a JSON code block,
# not raw JSON endpoints; they are therefore manual-import only.
OFFICIAL_CRAWLER_SOURCES = [
    {'id': 'googlebot', 'label': 'Google', 'url': 'https://developers.google.com/static/crawling/ipranges/common-crawlers.json', 'mode': 'json', 'crawler_ids': ['googlebot'], 'note': 'Google 官方 Common Crawlers JSON；下载后保存为 JSON 文件。'},
    {'id': 'bingbot', 'label': 'Bing', 'url': 'https://www.bing.com/toolbox/bingbot.json', 'mode': 'json', 'crawler_ids': ['bingbot'], 'note': 'Bing 官方 Bingbot JSON。'},
    {'id': 'applebot', 'label': 'Apple', 'url': 'https://search.developer.apple.com/applebot.json', 'mode': 'json', 'crawler_ids': ['applebot'], 'note': 'Apple 官方 Applebot JSON。'},
    {'id': 'duckduckbot', 'label': 'DuckDuckGo', 'url': 'https://duckduckgo.com/duckduckbot.json', 'mode': 'json', 'crawler_ids': ['duckduckbot'], 'note': 'DuckDuckGo 官方 DuckDuckBot JSON。'},
    {'id': 'gptbot', 'label': 'OpenAI GPTBot', 'url': 'https://openai.com/gptbot.json', 'mode': 'json', 'crawler_ids': ['gptbot'], 'note': 'OpenAI 官方 GPTBot IP JSON。'},
    {'id': 'chatgpt-user', 'label': 'OpenAI ChatGPT-User', 'url': 'https://openai.com/chatgpt-user.json', 'mode': 'json', 'crawler_ids': ['chatgpt-user'], 'note': 'OpenAI 官方 ChatGPT-User IP JSON。'},
    {'id': 'oai-searchbot', 'label': 'OpenAI OAI-SearchBot', 'url': 'https://openai.com/searchbot.json', 'mode': 'json', 'crawler_ids': ['oai-searchbot'], 'note': 'OpenAI 官方 OAI-SearchBot IP JSON。'},
    {'id': 'oai-adsbot', 'label': 'OpenAI OAI-AdsBot', 'url': 'https://openai.com/adsbot.json', 'mode': 'json', 'crawler_ids': ['oai-adsbot'], 'note': 'OpenAI 官方 OAI-AdsBot IP JSON。'},
    {'id': 'anthropic', 'label': 'Anthropic（Claude 系列）', 'url': 'https://claude.com/crawling/bots.json', 'mode': 'json', 'crawler_ids': ['claudebot', 'claude-user', 'claude-searchbot'], 'note': 'Anthropic 官方共享 IP JSON；手动导入时同步用于 ClaudeBot、Claude-User、Claude-SearchBot。'},
    {'id': 'perplexitybot', 'label': 'PerplexityBot', 'url': 'https://www.perplexity.ai/perplexitybot.json', 'mode': 'json', 'crawler_ids': ['perplexitybot'], 'note': 'Perplexity 官方 PerplexityBot JSON。'},
    {'id': 'perplexity-user', 'label': 'Perplexity-User', 'url': 'https://www.perplexity.ai/perplexity-user.json', 'mode': 'json', 'crawler_ids': ['perplexity-user'], 'note': 'Perplexity 官方 Perplexity-User JSON。'},
    {'id': 'ccbot', 'label': 'CCBot（Common Crawl）', 'url': 'https://index.commoncrawl.org/ccbot.json', 'mode': 'json', 'crawler_ids': ['ccbot'], 'note': 'Common Crawl 官方 CCBot JSON。'},
    {'id': 'mistralai-user', 'label': 'MistralAI-User', 'url': 'https://mistral.ai/mistralai-user-ips.json', 'mode': 'json', 'crawler_ids': ['mistralai-user'], 'note': 'Mistral 官方 MistralAI-User IP JSON。'},
    {'id': 'amazonbot', 'label': 'Amazonbot', 'url': 'https://developer.amazon.com/amazonbot/ip-addresses/', 'mode': 'page', 'crawler_ids': ['amazonbot'], 'note': 'Amazon 官方网页（不是裸 JSON）；打开网页后复制 IP JSON 代码块，保存为 .json 再导入。'},
    {'id': 'amzn-searchbot', 'label': 'Amzn-SearchBot', 'url': 'https://developer.amazon.com/amazonbot/searchbot-ip-addresses/', 'mode': 'page', 'crawler_ids': ['amzn-searchbot'], 'note': 'Amazon 官方网页（不是裸 JSON）；复制页面 JSON 代码块保存为 .json。解析器兼容 ip_prefix 字段。'},
    {'id': 'amzn-user', 'label': 'Amzn-User', 'url': 'https://developer.amazon.com/amazonbot/live-ip-addresses/', 'mode': 'page', 'crawler_ids': ['amzn-user'], 'note': 'Amazon 官方网页（不是裸 JSON）；复制页面 JSON 代码块保存为 .json 再导入。'},
]


def classify_crawler(user_agent):
    ua = (user_agent or '').lower()
    # Longest tokens first to avoid ChatGPT-User being confused with generic GPT agents.
    for crawler_id, spec in sorted(CRAWLER_CATALOG.items(), key=lambda item: len(item[1]['token']), reverse=True):
        if spec['token'] in ua:
            return {'id': crawler_id, 'name': spec['name'], 'kind': spec['kind'], 'verified': False, 'verification': 'unverified'}
    return {'id': '', 'name': '', 'kind': 'normal', 'verified': False, 'verification': 'none'}


class BotVerifier(object):
    """Verify search crawlers with local official ranges or bounded FCrDNS."""
    def __init__(self, range_path='', ttl=21600):
        self.ttl = ttl
        self.cache = {}
        self.ranges = CrawlerRangeDB(range_path) if range_path else None

    def classify(self, user_agent, ip):
        bot = classify_crawler(user_agent)
        if bot['kind'] == 'normal':
            return bot
        crawler_id = bot['id']
        if self.ranges and self.ranges.matches(crawler_id, ip):
            bot.update({'verified': True, 'verification': 'official_ip_range'})
            return bot
        spec = BOT_UA.get(crawler_id)
        if spec:
            verified = self.verify(crawler_id, ip, spec[1])
            bot.update({'verified': verified, 'verification': 'forward_confirmed_dns' if verified else 'failed'})
        return bot

    def verify(self, provider, ip, suffixes):
        try:
            address = str(ipaddress.ip_address(ip))
        except Exception:
            return False
        key, now = provider + ':' + address, time.time()
        cached = self.cache.get(key)
        if cached and cached[0] > now:
            return cached[1]
        result = False
        try:
            getent = shutil.which('getent')
            if not getent:
                return False
            ptr = subprocess.run([getent, 'hosts', address], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 universal_newlines=True, timeout=1.5, check=False)
            hostnames = []
            for line in (ptr.stdout or '').splitlines():
                parts = line.split()
                if len(parts) > 1:
                    try:
                        if str(ipaddress.ip_address(parts[0])) == address:
                            hostnames.extend(parts[1:])
                    except Exception:
                        continue
            for host in hostnames:
                host = host.rstrip('.').lower()
                if not any(host == suffix or host.endswith('.' + suffix) for suffix in suffixes):
                    continue
                fwd = subprocess.run([getent, 'ahosts', host], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     universal_newlines=True, timeout=1.5, check=False)
                for line in (fwd.stdout or '').splitlines():
                    parts = line.split()
                    if parts:
                        try:
                            if str(ipaddress.ip_address(parts[0])) == address:
                                result = True
                                break
                        except Exception:
                            pass
                if result:
                    break
        except Exception:
            result = False
        self.cache[key] = (now + (self.ttl if result else min(self.ttl, 300)), result)
        if len(self.cache) > 10000:
            self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
        return result

    def range_counts(self):
        return self.ranges.counts() if self.ranges else {}


def import_crawler_ranges(input_file, crawler_id, output_file, source_url=''):
    """Import a provider-published JSON snapshot to a local no-network request-time map."""
    if crawler_id not in CRAWLER_CATALOG:
        raise ValueError('未知爬虫 ID')
    if os.path.getsize(input_file) > 4 * 1024 * 1024:
        raise ValueError('爬虫 IP JSON 超过 4MB 上限')
    with open(input_file, 'r', encoding='utf-8-sig') as fh:
        data = json.load(fh)
    raw = data.get('prefixes') or data.get('ranges') or []
    prefixes = []
    for item in raw:
        value = item if isinstance(item, str) else (item.get('ipv4Prefix') or item.get('ipv6Prefix') or item.get('prefix') or item.get('cidr') or item.get('ip_prefix') or item.get('ipPrefix') or '')
        try:
            net = ipaddress.ip_network(value, strict=False)
            if net.network_address.is_global and net.broadcast_address.is_global:
                prefixes.append(str(net))
        except Exception:
            continue
    prefixes = sorted(set(prefixes))
    if not prefixes or len(prefixes) > 10000:
        raise ValueError('JSON 没有有效公网 CIDR，或网段数量超出上限')
    try:
        with open(output_file, 'r', encoding='utf-8') as fh:
            target = json.load(fh)
    except Exception:
        target = {'format': 1, 'crawlers': {}}
    if not isinstance(target, dict) or not isinstance(target.get('crawlers', {}), dict):
        target = {'format': 1, 'crawlers': {}}
    target.setdefault('crawlers', {})[crawler_id] = {
        'source': source_url[:500], 'updated_at': int(time.time()),
        'provider_creation_time': str(data.get('creationTime') or data.get('creation_time') or '')[:100],
        'prefixes': prefixes
    }
    tmp = output_file + '.tmp.' + str(os.getpid())
    try:
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(target, fh, ensure_ascii=True, separators=(',', ':'))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, output_file)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
    return len(prefixes)
