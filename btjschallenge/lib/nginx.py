# -*- coding: utf-8 -*-
"""Transactional Nginx vhost integration for BT JS Challenge."""
import glob
import os
import re
import shutil
import subprocess
import time

VHOST_DIR = '/www/server/panel/vhost/nginx'
ROOT = '/www/server/btjschallenge'


def nginx_binary():
    return shutil.which('nginx') or ('/www/server/nginx/sbin/nginx' if os.path.isfile('/www/server/nginx/sbin/nginx') else '')


def nginx_version_output():
    binary = nginx_binary()
    if not binary:
        return ''
    try:
        p = subprocess.run([binary, '-V'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=10, check=False)
        return (p.stdout or '') + '\n' + (p.stderr or '')
    except Exception:
        return ''


def auth_request_available():
    out = nginx_version_output()
    if '--with-http_auth_request_module' in out:
        return True
    # Some installations load the module dynamically.
    try:
        binary = nginx_binary()
        p = subprocess.run([binary, '-T'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=15, check=False)
        text = (p.stdout or '') + '\n' + (p.stderr or '')
        return 'ngx_http_auth_request_module' in text
    except Exception:
        return False


def route_loaded(route):
    binary = nginx_binary()
    if not binary:
        return False
    try:
        p = subprocess.run([binary, '-T'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=20, check=False)
        text = (p.stdout or '') + '\n' + (p.stderr or '')
        return (('auth_request /__%s/auth;' % route) in text
                and ('location = /__%s/verify' % route) in text
                and ('location = /__%s/challenge/init' % route) in text)
    except Exception:
        return False


def nginx_test():
    binary = nginx_binary()
    if not binary:
        return False, '未找到 Nginx 可执行文件'
    try:
        p = subprocess.run([binary, '-t'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=30, check=False)
        out = ((p.stdout or '') + '\n' + (p.stderr or '')).strip()
        return p.returncode == 0, out[-6000:]
    except Exception as exc:
        return False, str(exc)


def nginx_reload():
    ok, output = nginx_test()
    if not ok:
        return False, 'nginx -t 失败，未 reload：' + output
    init = '/etc/init.d/nginx'
    if os.path.isfile(init):
        try:
            p = subprocess.run([init, 'reload'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=30, check=False)
            if p.returncode == 0:
                return True, ((p.stdout or '') + (p.stderr or '')).strip()
            first = ((p.stdout or '') + (p.stderr or '')).strip()
        except Exception as exc:
            first = str(exc)
    else:
        first = 'init 脚本不存在'
    binary = nginx_binary()
    try:
        p = subprocess.run([binary, '-s', 'reload'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=30, check=False)
        if p.returncode == 0:
            return True, ((p.stdout or '') + (p.stderr or '')).strip()
        return False, first + '; nginx -s reload: ' + ((p.stdout or '') + (p.stderr or '')).strip()
    except Exception as exc:
        return False, first + '; nginx -s reload: ' + str(exc)


def list_sites():
    result = []
    for path in sorted(glob.glob(os.path.join(VHOST_DIR, '*.conf'))):
        name = os.path.basename(path)
        if not re.match(r'^[A-Za-z0-9_.-]+\.conf$', name):
            continue
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            st = os.stat(path)
            result.append({'name': name, 'path': path, 'size': st.st_size, 'mtime': int(st.st_mtime)})
        except OSError:
            continue
    return result


def _sanitize_nginx(text):
    chars = list(text)
    i, n = 0, len(chars)
    quote = None
    while i < n:
        ch = chars[i]
        if quote:
            if ch == '\\':
                chars[i] = ' '
                if i + 1 < n:
                    if chars[i + 1] != '\n':
                        chars[i + 1] = ' '
                    i += 1
            elif ch == quote:
                chars[i] = ' '
                quote = None
            elif ch != '\n':
                chars[i] = ' '
        else:
            if ch in ('"', "'"):
                quote = ch
                chars[i] = ' '
            elif ch == '#':
                while i < n and chars[i] != '\n':
                    chars[i] = ' '
                    i += 1
            elif ch == '\\' and i + 1 < n:
                chars[i] = ' '
                if chars[i + 1] != '\n':
                    chars[i + 1] = ' '
                i += 1
        i += 1
    return ''.join(chars)


def find_server_blocks(text):
    clean = _sanitize_nginx(text)
    starts = []
    for m in re.finditer(r'(?<![A-Za-z0-9_])server\s*\{', clean):
        opening = clean.find('{', m.start(), m.end())
        depth = 1
        i = opening + 1
        while i < len(clean) and depth:
            if clean[i] == '{':
                depth += 1
            elif clean[i] == '}':
                depth -= 1
            i += 1
        if depth == 0:
            starts.append((opening, i - 1))
    # De-duplicate nested or overlapping results.
    out = []
    last_end = -1
    for item in starts:
        if item[0] > last_end:
            out.append(item)
            last_end = item[1]
    return out


def build_server_snippet(cfg):
    route = cfg.get('route_id', 'btjsc')
    if not re.match(r'^[a-zA-Z0-9_]{3,32}$', route):
        raise ValueError('route_id 格式不合法')
    secret = cfg.get('secret', '')
    if not re.match(r'^[a-f0-9]{64,128}$', secret):
        raise ValueError('服务密钥格式不合法')
    port = int(cfg.get('listen_port', 18372))
    if port < 1024 or port > 65535:
        raise ValueError('服务端口超出允许范围')
    pfx = '/__' + route
    var = '$' + route
    lines = [
        '# Generated by BT JS Challenge. Do not edit this block manually.',
        'auth_request %s/auth;' % pfx,
        'auth_request_set %s_action $upstream_http_x_btjsc_action;' % var,
        'auth_request_set %s_original_uri $request_uri;' % var,
        'error_page 401 = @%s_auth_error;' % route,
        '',
        'location = %s/auth {' % pfx,
        '    internal;',
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/authorize;' % port,
        '    proxy_pass_request_body off;',
        '    proxy_pass_request_headers off;',
        '    proxy_set_header Content-Length "";',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-URI $request_uri;',
        '    proxy_set_header X-BTJSC-Cookie $http_cookie;',
        '    proxy_set_header X-BTJSC-Method $request_method;',
        '    proxy_set_header X-BTJSC-Accept $http_accept;',
        '    proxy_set_header X-BTJSC-Fetch-Mode $http_sec_fetch_mode;',
        '    proxy_set_header X-BTJSC-Fetch-Dest $http_sec_fetch_dest;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location @%s_auth_error {' % route,
        '    auth_request off;',
        '    if (%s_action = challenge) {' % var,
        '        rewrite ^ %s/challenge last;' % pfx,
        '    }',
        '    return 401;',
        '}',
        '',
        'location = %s/challenge {' % pfx,
        '    internal;',
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/challenge;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-URI %s_original_uri;' % var,
        '    proxy_set_header X-BTJSC-Cookie $http_cookie;',
        '    proxy_set_header X-BTJSC-Method $request_method;',
        '    proxy_set_header X-BTJSC-Accept $http_accept;',
        '    proxy_set_header X-BTJSC-Fetch-Mode $http_sec_fetch_mode;',
        '    proxy_set_header X-BTJSC-Fetch-Dest $http_sec_fetch_dest;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location = %s/challenge/init {' % pfx,
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/challenge-init;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header Content-Type $content_type;',
        '    proxy_set_header Content-Length $content_length;',
        '    proxy_set_header Origin $http_origin;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-Cookie $http_cookie;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location = %s/escalate {' % pfx,
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/escalate;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header Content-Type $content_type;',
        '    proxy_set_header Content-Length $content_length;',
        '    proxy_set_header Origin $http_origin;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location = %s/slider {' % pfx,
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/slider;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-Cookie $http_cookie;',
        '    proxy_set_header X-BTJSC-URI $request_uri;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location = %s/verify {' % pfx,
        '    auth_request off;',
        '    proxy_cache off;',
        '    proxy_cache_bypass 1;',
        '    proxy_no_cache 1;',
        '    proxy_pass http://127.0.0.1:%d/verify;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header Host $host;',
        '    proxy_set_header Origin $http_origin;',
        '    proxy_set_header Content-Type $content_type;',
        '    proxy_set_header Content-Length $content_length;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-Cookie $http_cookie;',
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '# End BT JS Challenge block.'
    ]
    return '\n'.join(lines) + '\n'


def marker_block(route, include_path):
    return ('\n    # BEGIN BTJSC-%s\n    include %s;\n    # END BTJSC-%s\n' % (route, include_path, route))


def remove_our_markers(text, route):
    pattern = re.compile(r'(?m)\r?\n[ \t]*# BEGIN BTJSC-' + re.escape(route) + r'\r?\n.*?^[ \t]*# END BTJSC-' + re.escape(route) + r'\r?\n?', re.S)
    return pattern.sub('', text)


def _atomic_write(path, text, old_stat=None, new_mode=0o640):
    """Atomically write UTF-8 text, preserving existing vhost metadata when supplied."""
    tmp = path + '.btjsc-tmp-' + str(os.getpid())
    data = text.encode('utf-8')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, new_mode)
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if old_stat:
            os.chmod(tmp, old_stat.st_mode & 0o777)
            try:
                os.chown(tmp, old_stat.st_uid, old_stat.st_gid)
            except Exception:
                pass
        else:
            os.chmod(tmp, new_mode)
        os.replace(tmp, path)
        # Persist the directory entry too; this matters when nginx -t is run immediately.
        try:
            dfd = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except Exception:
            pass
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _managed_snippet_path(cfg):
    return _managed_snippet_path_for_route(cfg.get('route_id', 'btjsc'))


def _ensure_managed_snippet(cfg):
    """Create/repair the shared include before any vhost can reference it."""
    path = _managed_snippet_path(cfg)
    snippet = build_server_snippet(cfg)
    old_stat = os.stat(path) if os.path.isfile(path) and not os.path.islink(path) else None
    current = None
    if old_stat:
        try:
            with open(path, 'r', encoding='utf-8', errors='strict') as fh:
                current = fh.read()
        except Exception:
            current = None
    if current != snippet:
        _atomic_write(path, snippet, old_stat, new_mode=0o640)
    try:
        import grp
        gid = grp.getgrnam('btjschallenge').gr_gid
        os.chown(path, 0, gid)
    except Exception:
        pass
    os.chmod(path, 0o640)
    with open(path, 'r', encoding='utf-8', errors='strict') as fh:
        written = fh.read()
    if written != snippet or not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise RuntimeError('公共 Nginx include 文件写入后校验失败：' + path)
    return path, snippet


def _has_include_reference(include_path):
    """Detect exact include references across all panel vhosts, with or without quotes."""
    target = os.path.normpath(include_path)
    for path in _iter_vhost_config_paths():
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as fh:
                for line in fh:
                    if _parse_include_line(line) == target:
                        return True
        except OSError:
            continue
    return False


def _iter_vhost_config_paths():
    """Enumerate vhost files without relying on list_sites' UI filtering."""
    root = os.path.realpath(VHOST_DIR)
    for path in sorted(glob.glob(os.path.join(VHOST_DIR, '*.conf'))):
        try:
            if not os.path.isfile(path):
                continue
            real = os.path.realpath(path)
            if not real.startswith(root + os.sep):
                continue
            yield path
        except OSError:
            continue


def _parse_include_line(line):
    """Parse a single-line Nginx include directive; return its literal path."""
    clean = line.split('#', 1)[0].strip()
    match = re.match(r'^include\s+(.+?)\s*;\s*$', clean)
    if not match:
        return None
    value = match.group(1).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        value = value[1:-1]
    # Only literal paths are relevant. We never expand variables or wildcard globs.
    if not value or '$' in value or '*' in value or '?' in value:
        return None
    return os.path.normpath(value)


def _managed_route_from_path(path):
    """Accept only this plugin's managed shared include filename and directory."""
    normalized = os.path.normpath(path)
    expected_dir = os.path.normpath(os.path.join(ROOT, 'nginx'))
    if os.path.dirname(normalized) != expected_dir:
        return None
    match = re.fullmatch(r'server-([A-Za-z0-9_]{3,32})\.conf', os.path.basename(normalized))
    return match.group(1) if match else None


def _managed_refs_in_text(text):
    """Return route=>path references in a vhost, including markerless managed includes."""
    refs = {}
    active_route = None
    marker_routes = set()
    for line in text.splitlines():
        begin = re.match(r'^\s*#\s*BEGIN\s+BTJSC-([A-Za-z0-9_]{3,32})\s*$', line)
        end = re.match(r'^\s*#\s*END\s+BTJSC-([A-Za-z0-9_]{3,32})\s*$', line)
        if begin:
            active_route = begin.group(1)
            marker_routes.add(active_route)
            continue
        if end:
            if active_route == end.group(1):
                active_route = None
            continue
        include_path = _parse_include_line(line)
        if include_path:
            route = _managed_route_from_path(include_path)
            if route:
                refs[route] = include_path
            elif active_route:
                # Preserve a managed marker's route, even if an older package wrote
                # a relative/nonstandard include spelling. It will be normalized to
                # this plugin's canonical managed path during repair.
                refs.setdefault(active_route, _managed_snippet_path_for_route(active_route))
    for route in marker_routes:
        refs.setdefault(route, _managed_snippet_path_for_route(route))
    return refs


def _managed_snippet_path_for_route(route):
    route = str(route or '')
    if not re.fullmatch(r'[A-Za-z0-9_]{3,32}', route):
        raise ValueError('route_id 格式不合法：' + route)
    nginx_dir = os.path.join(ROOT, 'nginx')
    if os.path.islink(ROOT) or os.path.islink(nginx_dir):
        raise ValueError('BT JS Challenge Nginx 配置目录不能是符号链接')
    os.makedirs(nginx_dir, mode=0o750, exist_ok=True)
    try:
        os.chmod(nginx_dir, 0o750)
    except OSError:
        pass
    return os.path.join(nginx_dir, 'server-%s.conf' % route)


def _all_managed_include_references():
    """Scan all panel vhosts for plugin-managed include references."""
    refs = {}
    for path in _iter_vhost_config_paths():
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as fh:
                refs.update(_managed_refs_in_text(fh.read()))
        except OSError:
            continue
    return refs


def _ensure_snippet_for_route(cfg, route):
    effective = dict(cfg)
    effective['route_id'] = route
    expected_path = _managed_snippet_path_for_route(route)
    written_path, _ = _ensure_managed_snippet(effective)
    if os.path.normpath(written_path) != os.path.normpath(expected_path):
        raise RuntimeError('公共 Nginx include 路径校验失败：' + written_path)
    return written_path


def _repair_missing_managed_includes(cfg):
    """Recreate missing BTJSC includes referenced by any vhost, route ID included."""
    repaired = []
    for route, path in sorted(_all_managed_include_references().items()):
        if os.path.isfile(path) and not os.path.islink(path):
            continue
        written = _ensure_snippet_for_route(cfg, route)
        if not os.path.isfile(written) or os.path.getsize(written) <= 0:
            raise RuntimeError('公共 Nginx include 文件仍不可用：' + written)
        repaired.append(written)
    return repaired


def _remove_managed_integrations(text):
    """Remove BTJSC marker blocks for any route plus standalone BTJSC include lines."""
    marker_pattern = re.compile(
        r'(?m)^[ \t]*#\s*BEGIN\s+BTJSC-([A-Za-z0-9_]{3,32})[ \t]*\r?\n'
        r'.*?^[ \t]*#\s*END\s+BTJSC-\1[ \t]*(?:\r?\n|$)', re.S
    )
    updated = marker_pattern.sub('', text)
    kept = []
    for line in updated.splitlines(True):
        include_path = _parse_include_line(line)
        if include_path and _managed_route_from_path(include_path):
            continue
        kept.append(line)
    return ''.join(kept)


def _restore_or_keep_new_snippet(path, previous_snippet, previous_stat):
    """Rollback the shared include without leaving dangling vhost include statements."""
    if previous_snippet is not None:
        _atomic_write(path, previous_snippet.decode('utf-8'), previous_stat, new_mode=0o640)
        return
    if _has_include_reference(path):
        # A vhost may have resisted rollback or may have been deployed before this run.
        # Keep a valid include rather than deleting the file it still references.
        return
    try:
        if os.path.exists(path) and not os.path.islink(path):
            os.unlink(path)
    except OSError:
        pass


def _validate_site_file(path, route):
    if os.path.islink(path) or not os.path.isfile(path):
        raise ValueError('站点配置不是普通文件或为符号链接：' + path)
    real = os.path.realpath(path)
    root = os.path.realpath(VHOST_DIR) + os.sep
    if not real.startswith(root):
        raise ValueError('站点配置路径越界：' + path)
    with open(path, 'r', encoding='utf-8', errors='strict', newline='') as fh:
        text = fh.read()
    check_text = remove_our_markers(text, route)
    clean = _sanitize_nginx(check_text)
    if re.search(r'\berror_page\s+401\b', clean):
        raise ValueError('检测到站点自定义 error_page 401，可能与挑战页冲突；请先人工检查：' + os.path.basename(path))
    if re.search(r'\bauth_request\b', clean):
        raise ValueError('检测到已有 auth_request 指令，为避免覆盖现有认证，请先人工整合：' + os.path.basename(path))
    if re.search(r'(?m)^\s*location\s+(?:=\s*)?[' + '"' + ']?/__' + re.escape(route), clean):
        raise ValueError('检测到路由前缀冲突：' + route)
    return text


def _apply_to_text(text, route, include_path):
    text = remove_our_markers(text, route)
    blocks = find_server_blocks(text)
    if not blocks:
        raise ValueError('配置中没有可识别的 server {} 块')
    injection = marker_block(route, include_path)
    # Insert from right to left so offsets remain stable.
    for opening, closing in reversed(blocks):
        text = text[:closing] + injection + text[closing:]
    return text, len(blocks)


def apply_sites(site_names, cfg, reload_after=False):
    if not site_names or not isinstance(site_names, list):
        raise ValueError('请选择至少一个站点。')
    if len(site_names) > 200:
        raise ValueError('一次最多部署 200 个站点。')
    route = cfg.get('route_id', 'btjsc')
    snippet_path = _managed_snippet_path(cfg)
    available = {x['name']: x['path'] for x in list_sites()}
    targets = []
    seen_names = set()
    for name in site_names:
        if name in seen_names:
            continue
        seen_names.add(name)
        if not re.match(r'^[A-Za-z0-9_.-]+\.conf$', str(name)):
            raise ValueError('站点名称不合法：' + str(name))
        if name not in available:
            raise ValueError('站点不存在或不可访问：' + name)
        targets.append((name, available[name]))
    # Validate every target before touching any shared config or vhost.
    originals = {}
    for name, path in targets:
        originals[path] = _validate_site_file(path, route)

    backups = {}
    changes = []
    timestamp = time.strftime('%Y%m%d_%H%M%S')
    backup_dir = os.path.join(ROOT, 'backups', timestamp + '_' + str(os.getpid()))
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    previous_snippet = None
    previous_snippet_stat = None
    if os.path.isfile(snippet_path) and not os.path.islink(snippet_path):
        previous_snippet_stat = os.stat(snippet_path)
        with open(snippet_path, 'rb') as fh:
            previous_snippet = fh.read()

    # Repair a stale/missing shared include BEFORE nginx -t or vhost mutation.
    # A previous beta6 rollback could have restored a vhost imperfectly and then
    # removed its include file, leaving exactly the ENOENT error reported by users.
    try:
        snippet_path, snippet = _ensure_managed_snippet(cfg)
        # Also heal older routes still referenced by other vhosts before the baseline test.
        _repair_missing_managed_includes(cfg)
        # Repair the known missing-include condition before probing modules with nginx -T;
        # otherwise a broken config can make a dynamically loaded auth_request module
        # look unavailable and prevent the repair from running.
        if not auth_request_available():
            _restore_or_keep_new_snippet(snippet_path, previous_snippet, previous_snippet_stat)
            raise RuntimeError('当前 Nginx 未检测到 http_auth_request_module，不能启用 JS Challenge。')
        baseline_ok, baseline_output = nginx_test()
        if not baseline_ok:
            _restore_or_keep_new_snippet(snippet_path, previous_snippet, previous_snippet_stat)
            raise RuntimeError('部署前现有 Nginx 配置未通过 nginx -t，尚未修改站点：' + baseline_output)
    except Exception:
        if previous_snippet is None and not _has_include_reference(snippet_path):
            try:
                if os.path.isfile(snippet_path) and not os.path.islink(snippet_path):
                    os.unlink(snippet_path)
            except OSError:
                pass
        raise

    try:
        for name, path in targets:
            original = originals[path]
            # Detect concurrent edits between initial validation and write.
            with open(path, 'r', encoding='utf-8', errors='strict', newline='') as current_fh:
                current_text = current_fh.read()
            if current_text != original:
                raise RuntimeError('站点配置在部署期间发生变化，已停止事务：' + name)
            stat = os.stat(path)
            updated, count = _apply_to_text(original, route, snippet_path)
            if updated == original:
                continue
            backup = os.path.join(backup_dir, name)
            with open(backup, 'wb') as fh:
                fh.write(original.encode('utf-8'))
                fh.flush()
                os.fsync(fh.fileno())
            backups[path] = (original, stat)
            _atomic_write(path, updated, stat)
            changes.append({'site': name, 'server_blocks': count})
        # Verify the referenced shared file still exists and matches the current config.
        with open(snippet_path, 'r', encoding='utf-8', errors='strict') as fh:
            if fh.read() != snippet:
                raise RuntimeError('公共 Nginx include 文件在部署期间发生变化：' + snippet_path)
        ok, output = nginx_test()
        if not ok:
            raise RuntimeError('nginx -t 失败：' + output)
        reloaded = False
        reload_output = ''
        if reload_after:
            reloaded, reload_output = nginx_reload()
            if not reloaded:
                raise RuntimeError('Nginx reload 失败：' + reload_output)
        return {'ok': changes, 'backup_dir': backup_dir, 'nginx_test': output, 'reloaded': reloaded,
                'reload_output': reload_output, 'include_file': snippet_path,
                'note': '公共 include 已先写入并校验；站点配置通过 nginx -t。未选择 reload 时需由管理员安排生效。'}
    except Exception as exc:
        rollback_errors = []
        for path, pair in backups.items():
            original, stat = pair
            try:
                _atomic_write(path, original, stat)
            except Exception as rollback_exc:
                rollback_errors.append(os.path.basename(path) + ': ' + str(rollback_exc))
        try:
            _restore_or_keep_new_snippet(snippet_path, previous_snippet, previous_snippet_stat)
        except Exception as rollback_exc:
            rollback_errors.append('公共 include: ' + str(rollback_exc))
        # If any vhost still references the current include, recreate it rather than
        # leaving nginx permanently broken after rollback.
        if _has_include_reference(snippet_path):
            try:
                _ensure_managed_snippet(cfg)
            except Exception as repair_exc:
                rollback_errors.append('修复公共 include 失败: ' + str(repair_exc))
        _, rollback_test_output = nginx_test()
        if reload_after and not rollback_errors:
            nginx_reload()
        suffix = ('；回滚附加信息：' + '；'.join(rollback_errors)) if rollback_errors else ''
        if rollback_test_output:
            suffix += '；回滚后 nginx -t：' + rollback_test_output
        raise RuntimeError(str(exc) + suffix)


def remove_sites(site_names, cfg, reload_after=False):
    if not site_names or not isinstance(site_names, list):
        raise ValueError('请选择至少一个站点。')
    if len(site_names) > 200:
        raise ValueError('一次最多移除 200 个站点。')
    available = {x['name']: x['path'] for x in list_sites()}
    targets = []
    seen = set()
    for name in site_names:
        if name in seen:
            continue
        seen.add(name)
        if not re.match(r'^[A-Za-z0-9_.-]+\.conf$', str(name)):
            raise ValueError('站点名称不合法：' + str(name))
        if name not in available:
            raise ValueError('站点不存在：' + str(name))
        targets.append((name, available[name]))

    # Snapshot every selected vhost before any repair or mutation.
    originals, stats = {}, {}
    for name, path in targets:
        originals[path] = _validate_site_file_for_remove(path)
        stats[path] = os.stat(path)

    # A prior beta6/beta8 attempt may have left a dangling include. Discover it
    # by the marker/path actually written in vhosts, not only the current config's
    # route_id. This handles old config IDs and files whose marker route differs.
    repaired_before = _repair_missing_managed_includes(cfg)
    baseline_ok, baseline_output = nginx_test()
    if not baseline_ok:
        raise RuntimeError('移除前现有 Nginx 配置仍未通过 nginx -t，未修改所选站点：' + baseline_output)

    backup_dir = os.path.join(ROOT, 'backups', time.strftime('%Y%m%d_%H%M%S') + '_remove_' + str(os.getpid()))
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    backups, changes = {}, []
    try:
        for name, path in targets:
            original = originals[path]
            updated = _remove_managed_integrations(original)
            if updated == original:
                continue
            backup = os.path.join(backup_dir, name)
            with open(backup, 'wb') as fh:
                fh.write(original.encode('utf-8'))
                fh.flush()
                os.fsync(fh.fileno())
            backups[path] = (original, stats[path])
            # Detect concurrent panel/admin edits immediately before replacement.
            with open(path, 'r', encoding='utf-8', errors='strict', newline='') as fh:
                if fh.read() != original:
                    raise RuntimeError('站点配置在移除期间发生变化，已停止事务：' + name)
            _atomic_write(path, updated, stats[path])
            changes.append(name)

        # Any unselected vhost that still references a managed include must keep
        # a valid file. We never delete shared include files during site removal;
        # leaving a small orphan is safer than creating a dangling Nginx reference.
        _repair_missing_managed_includes(cfg)
        ok, output = nginx_test()
        if not ok:
            raise RuntimeError('nginx -t 失败：' + output)
        reloaded, reload_output = (False, '')
        if reload_after:
            reloaded, reload_output = nginx_reload()
            if not reloaded:
                raise RuntimeError('Nginx reload 失败：' + reload_output)
        return {
            'removed': changes,
            'backup_dir': backup_dir,
            'nginx_test': output,
            'reloaded': reloaded,
            'reload_output': reload_output,
            'repaired_includes': repaired_before,
            'note': '已移除所选站点的插件标记；共享 include 不在站点移除时删除，避免其他站点出现悬空引用。'
        }
    except Exception as exc:
        rollback_errors = []
        # Restore vhosts first. Never delete shared include files during rollback.
        for path, pair in backups.items():
            try:
                _atomic_write(path, pair[0], pair[1])
            except Exception as rollback_exc:
                rollback_errors.append(os.path.basename(path) + ': ' + str(rollback_exc))
        try:
            repaired_after = _repair_missing_managed_includes(cfg)
        except Exception as repair_exc:
            repaired_after = []
            rollback_errors.append('修复公共 include 失败: ' + str(repair_exc))
        _, rollback_test_output = nginx_test()
        if reload_after and not rollback_errors:
            nginx_reload()
        suffix = ('；回滚附加信息：' + '；'.join(rollback_errors)) if rollback_errors else ''
        if rollback_test_output:
            suffix += '；回滚后 nginx -t：' + rollback_test_output
        detail = str(exc).strip() or exc.__class__.__name__
        raise RuntimeError(detail + suffix)


def _validate_site_file_for_remove(path):
    if os.path.islink(path) or not os.path.isfile(path):
        raise ValueError('不安全站点配置：' + path)
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(VHOST_DIR) + os.sep):
        raise ValueError('站点配置路径越界：' + path)
    with open(path, 'r', encoding='utf-8', errors='strict', newline='') as fh:
        return fh.read()
