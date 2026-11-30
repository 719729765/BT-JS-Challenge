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
        return ('auth_request /__%s/auth;' % route) in text and ('location = /__%s/verify' % route) in text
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
        '    proxy_pass http://127.0.0.1:%d/challenge;' % port,
        '    proxy_pass_request_headers off;',
        '    proxy_set_header X-BTJSC-Key "%s";' % secret,
        '    proxy_set_header X-BTJSC-Client-IP $remote_addr;',
        '    proxy_set_header X-BTJSC-User-Agent $http_user_agent;',
        '    proxy_set_header X-BTJSC-Host $host;',
        '    proxy_set_header X-BTJSC-URI %s_original_uri;' % var,
        '    proxy_set_header X-BTJSC-Scheme $scheme;',
        '}',
        '',
        'location = %s/verify {' % pfx,
        '    auth_request off;',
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


def _atomic_write(path, text, old_stat=None):
    tmp = path + '.btjsc-tmp-' + str(os.getpid())
    data = text.encode('utf-8')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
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
    if not auth_request_available():
        raise RuntimeError('当前 Nginx 未检测到 http_auth_request_module，不能启用 JS Challenge。')
    if not site_names or not isinstance(site_names, list):
        raise ValueError('请选择至少一个站点。')
    if len(site_names) > 200:
        raise ValueError('一次最多部署 200 个站点。')
    route = cfg.get('route_id', 'btjsc')
    snippet_path = os.path.join(ROOT, 'nginx', 'server-%s.conf' % route)
    os.makedirs(os.path.dirname(snippet_path), mode=0o750, exist_ok=True)
    snippet = build_server_snippet(cfg)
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
    # Validate every target before writing the shared include or any vhost.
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
    if os.path.isfile(snippet_path):
        previous_snippet_stat = os.stat(snippet_path)
        with open(snippet_path, 'rb') as fh:
            previous_snippet = fh.read()
    try:
        # Atomic replace of the common server-scope include. Preserve its prior bytes for rollback.
        old_snippet_stat = previous_snippet_stat
        _atomic_write(snippet_path, snippet, old_snippet_stat)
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
                'reload_output': reload_output, 'note': '已写入并通过 nginx -t；未选择 reload 时需由管理员安排生效。'}
    except Exception:
        for path, pair in backups.items():
            original, stat = pair
            try:
                _atomic_write(path, original, stat)
            except Exception:
                pass
        try:
            if previous_snippet is None:
                if os.path.exists(snippet_path):
                    os.unlink(snippet_path)
            else:
                _atomic_write(snippet_path, previous_snippet.decode('utf-8'), previous_snippet_stat)
        except Exception:
            pass
        nginx_test()
        if reload_after:
            nginx_reload()
        raise


def remove_sites(site_names, cfg, reload_after=False):
    if not site_names or not isinstance(site_names, list):
        raise ValueError('请选择至少一个站点。')
    route = cfg.get('route_id', 'btjsc')
    available = {x['name']: x['path'] for x in list_sites()}
    targets = []
    for name in site_names:
        if name not in available:
            raise ValueError('站点不存在：' + str(name))
        targets.append((name, available[name]))
    backup_dir = os.path.join(ROOT, 'backups', time.strftime('%Y%m%d_%H%M%S') + '_remove_' + str(os.getpid()))
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    backups, changes = {}, []
    try:
        for name, path in targets:
            original = _validate_site_file_for_remove(path)
            updated = remove_our_markers(original, route)
            if updated == original:
                continue
            st = os.stat(path)
            with open(os.path.join(backup_dir, name), 'wb') as fh:
                fh.write(original.encode('utf-8'))
                fh.flush()
                os.fsync(fh.fileno())
            backups[path] = (original, st)
            _atomic_write(path, updated, st)
            changes.append(name)
        ok, output = nginx_test()
        if not ok:
            raise RuntimeError('nginx -t 失败：' + output)
        reloaded, reload_output = (False, '')
        if reload_after:
            reloaded, reload_output = nginx_reload()
            if not reloaded:
                raise RuntimeError('Nginx reload 失败：' + reload_output)
        return {'removed': changes, 'backup_dir': backup_dir, 'nginx_test': output, 'reloaded': reloaded,
                'reload_output': reload_output}
    except Exception:
        for path, pair in backups.items():
            try:
                _atomic_write(path, pair[0], pair[1])
            except Exception:
                pass
        nginx_test()
        if reload_after:
            nginx_reload()
        raise


def _validate_site_file_for_remove(path):
    if os.path.islink(path) or not os.path.isfile(path):
        raise ValueError('不安全站点配置：' + path)
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(VHOST_DIR) + os.sep):
        raise ValueError('站点配置路径越界：' + path)
    with open(path, 'r', encoding='utf-8', errors='strict', newline='') as fh:
        return fh.read()
