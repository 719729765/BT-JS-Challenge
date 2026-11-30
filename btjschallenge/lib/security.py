# -*- coding: utf-8 -*-
"""Local, dependency-free security primitives for BT JS Challenge."""
import base64
import csv
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import subprocess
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
    full = bits // 8
    rem = bits % 8
    if digest[:full] != b'\x00' * full:
        return False
    if rem:
        return (digest[full] >> (8 - rem)) == 0
    return True


def valid_pow(nonce, counter, difficulty):
    try:
        counter = int(counter)
        difficulty = int(difficulty)
    except Exception:
        return False
    if counter < 0 or counter > 50000000 or difficulty < 0 or difficulty > 22:
        return False
    digest = hashlib.sha256((nonce + ':' + str(counter)).encode('ascii')).digest()
    return has_leading_zero_bits(digest, difficulty)


class GeoDatabase(object):
    """CIDR CSV lookup. Format: network,country_code; longest prefix wins."""
    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._table = {}
        self._prefixes = {4: [], 6: []}
        self._loaded = False

    def load(self, force=False):
        try:
            st = os.stat(self.path)
            mtime = (st.st_mtime_ns if hasattr(st, 'st_mtime_ns') else st.st_mtime, st.st_size)
        except OSError:
            self._table = {}
            self._prefixes = {4: [], 6: []}
            self._loaded = False
            return False
        if not force and self._loaded and mtime == self._mtime:
            return True
        table = {}
        prefixes = {4: set(), 6: set()}
        with open(self.path, 'r', newline='', encoding='utf-8-sig') as fh:
            reader = csv.reader(fh)
            first = True
            for row in reader:
                if not row or not row[0].strip() or row[0].lstrip().startswith('#'):
                    continue
                if first and row[0].strip().lower() in ('network', 'cidr', 'ip_network'):
                    first = False
                    continue
                first = False
                if len(row) < 2:
                    continue
                try:
                    net = ipaddress.ip_network(row[0].strip(), strict=False)
                    cc = row[1].strip().upper()
                    if not re.match(r'^[A-Z]{2}$', cc):
                        continue
                    table[(net.version, net.prefixlen, int(net.network_address))] = cc
                    prefixes[net.version].add(net.prefixlen)
                except Exception:
                    continue
        self._table = table
        self._prefixes = {4: sorted(prefixes[4], reverse=True), 6: sorted(prefixes[6], reverse=True)}
        self._mtime = mtime
        self._loaded = True
        return True

    def lookup(self, address):
        try:
            ip = ipaddress.ip_address(address)
        except Exception:
            return 'ZZ'
        if not self.load():
            return 'ZZ'
        bits = ip.max_prefixlen
        num = int(ip)
        for prefix in self._prefixes[ip.version]:
            shift = bits - prefix
            network_int = (num >> shift) << shift if shift else num
            found = self._table.get((ip.version, prefix, network_int))
            if found:
                return found
        return 'ZZ'

    def ready(self):
        return self.load() and bool(self._table)


def import_geolite_csv(blocks_files, locations_file, output_file):
    """Compile user-supplied GeoLite2 Country CSV blocks + locations into CIDR CSV."""
    location_map = {}
    with open(locations_file, 'r', newline='', encoding='utf-8-sig') as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            cc = (row.get('country_iso_code') or row.get('registered_country_iso_code') or '').upper()
            if not re.match(r'^[A-Z]{2}$', cc):
                continue
            for key in ('geoname_id', 'country_geoname_id', 'registered_country_geoname_id'):
                value = row.get(key)
                if value and value.isdigit():
                    location_map[value] = cc
    tmp = output_file + '.tmp'
    count = 0
    try:
        with open(tmp, 'w', newline='', encoding='utf-8') as out:
            writer = csv.writer(out)
            writer.writerow(['network', 'country_code'])
            for blocks in blocks_files:
                with open(blocks, 'r', newline='', encoding='utf-8-sig') as fh:
                    reader = csv.DictReader(fh)
                    for row in reader:
                        network = (row.get('network') or '').strip()
                        cc = ''
                        for field in ('geoname_id', 'registered_country_geoname_id', 'represented_country_geoname_id'):
                            ident = (row.get(field) or '').strip()
                            if ident and ident in location_map:
                                cc = location_map[ident]
                                break
                        if not network or not cc:
                            continue
                        try:
                            ipaddress.ip_network(network, strict=False)
                        except Exception:
                            continue
                        writer.writerow([network, cc])
                        count += 1
            out.flush()
            os.fsync(out.fileno())
        if count < 100:
            raise ValueError('导入记录过少（%d），请确认选择了匹配版本的 GeoLite2 Country Blocks 与 Locations CSV。' % count)
        os.replace(tmp, output_file)
        return count
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


BOT_UA = {
    'google': ('googlebot', ('googlebot.com',)),
    'bing': ('bingbot', ('search.msn.com',)),
    'apple': ('applebot', ('applebot.apple.com',))
}
AI_UA = (
    ('GPTBot', 'gptbot'), ('ChatGPT-User', 'chatgpt-user'), ('OAI-SearchBot', 'oai-searchbot'),
    ('ClaudeBot', 'claudebot'), ('Claude-User', 'claude-user'), ('Claude-SearchBot', 'claude-searchbot'),
    ('CCBot', 'ccbot'), ('Bytespider', 'bytespider'), ('Applebot-Extended', 'applebot-extended'),
    ('Amazonbot', 'amazonbot'), ('meta-externalagent', 'meta-externalagent'), ('TikTokSpider', 'tiktokspider')
)
SOCIAL_UA = ('facebookexternalhit', 'facebot', 'twitterbot', 'telegrambot', 'whatsapp', 'discordbot', 'linkedinbot', 'slackbot')


class BotVerifier(object):
    """Only real verified Google/Bing/Apple search crawlers receive bypass."""
    def __init__(self, ttl=21600):
        self.ttl = ttl
        self.cache = {}

    def classify(self, user_agent, ip):
        ua = (user_agent or '').lower()
        for name, spec in BOT_UA.items():
            if spec[0] in ua:
                return {'kind': 'search_candidate', 'name': name, 'verified': self.verify(name, ip, spec[1])}
        for label, token in AI_UA:
            if token in ua:
                return {'kind': 'ai', 'name': label, 'verified': False}
        for token in SOCIAL_UA:
            if token in ua:
                return {'kind': 'social_preview', 'name': token, 'verified': False}
        return {'kind': 'normal', 'name': '', 'verified': False}

    def verify(self, provider, ip, suffixes):
        try:
            address = str(ipaddress.ip_address(ip))
        except Exception:
            return False
        key = provider + ':' + address
        now = time.time()
        cached = self.cache.get(key)
        if cached and cached[0] > now:
            return cached[1]
        result = False
        try:
            # Use bounded getent subprocesses instead of a potentially unbounded resolver call.
            getent = shutil.which('getent')
            if not getent:
                return False
            ptr = subprocess.run([getent, 'hosts', address], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 universal_newlines=True, timeout=1.5, check=False)
            hostnames = []
            for line in (ptr.stdout or '').splitlines():
                parts = line.split()
                if len(parts) > 1 and parts[0] == address:
                    hostnames.extend(parts[1:])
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
        # Successful FCrDNS checks can be cached longer; failures are short-lived
        # so DNS corrections do not leave genuine crawlers blocked for hours.
        cache_ttl = self.ttl if result else min(self.ttl, 300)
        self.cache[key] = (now + cache_ttl, result)
        if len(self.cache) > 10000:
            self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
        return result
