import http.client
import json
import os
import socket
import stat
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
ENTRY = json.loads((APP / 'ui/config').read_text())['.url']['MusePlayer.Application']
TYPES = tuple('.' + ext for ext in ENTRY['fileTypes'])


def trim_api(method, **params):
    data = dict(reqId=uuid.uuid4().hex, req=method, appName='MusePlayer', data=params)
    with closing(http.client.HTTPConnection('localhost')) as conn:
        conn.sock = socket.socket(socket.AF_UNIX)
        conn.sock.settimeout(5)
        conn.sock.connect('/var/run/trim_open_gateway_apiscope.socket')
        conn.request('POST', '/api/v1/trimapp', json.dumps(data), {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + os.environ['TRIM_API_TOKEN']})
        response = conn.getresponse()
        if response.status != 200:
            raise PermissionError(f'飞牛接口 {method} 请求失败（HTTP {response.status}）')
        payload = json.load(response)
        if payload.get('code') != 0:
            raise PermissionError(f"飞牛接口 {method} 返回错误码 {payload.get('code')}")
        return payload.get('data')


def check_acl(uid, paths):
    result = {}
    for i in range(0, len(paths), 200):
        entries = trim_api('trim.file.checkUserACL', uid=uid, path=paths[i:i + 200])
        if isinstance(entries, dict):
            entries = entries.get('result')
        if not isinstance(entries, list):
            raise PermissionError('飞牛未返回有效的文件权限列表')
        for item in entries:
            if isinstance(item, dict) and isinstance(item.get('path'), str):
                result[item['path'].rstrip('/') or '/'] = item
    return result


def user_roots(uid):
    data = trim_api('trim.file.getUserAccessibleFolders', uid=uid)
    paths = data.get('paths', data.get('result')) if isinstance(data, dict) else data
    if not isinstance(paths, list):
        return []
    roots = []
    for entry in paths:
        path = entry.get('path') if isinstance(entry, dict) else entry
        if isinstance(path, str) and path.startswith('/') and not path.startswith('//') and '..' not in path.split('/'):
            path = os.path.normpath(path)
            if path != '/':
                roots.append(path)
    return roots


class GrantRequired(PermissionError):
    """The client may request a personal grant for this directory."""


def authorize(uid, path, folder):
    if (not path.startswith('/') or '\0' in path
            or any(p in ('', '.', '..') for p in path.split('/')[1:])):
        raise ValueError('请选择有效的绝对路径')
    if not folder and not path.lower().endswith(TYPES):
        raise ValueError('不支持的文件类型')
    roots = user_roots(uid)
    roots.extend(p.rstrip('/') for p in os.getenv('TRIM_DATA_ACCESSIBLE_PATHS', '').split(':')
                 if p.startswith('/') and p.strip('/'))
    directory = path if folder else os.path.dirname(path)
    if not any(directory == root or directory.startswith(root + '/') for root in roots):
        raise GrantRequired(directory)
    if check_acl(uid, [path]).get(path, {}).get('readable') is not True:
        raise PermissionError('当前用户没有读取权限')


@contextmanager
def opened(path, folder=False):
    # Resolve each component relative to a pinned parent. Never follow a symlink.
    fd = os.open('/', os.O_PATH)
    try:
        parts = path.split('/')[1:]
        for component in parts[:-1]:
            child = os.open(component, os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if folder:
            flags |= os.O_DIRECTORY
        with closing_fd(os.open(parts[-1], flags, dir_fd=fd)) as target:
            if not folder and not stat.S_ISREG(os.fstat(target).st_mode):
                raise PermissionError('仅支持普通文件')
            yield target
    finally:
        os.close(fd)


@contextmanager
def closing_fd(fd):
    try:
        yield fd
    finally:
        os.close(fd)


def playlist(uid, directory):
    with opened(directory, True) as fd, os.scandir(fd) as entries:
        names = [e.name for e in entries if e.name.lower().endswith(TYPES)
                 and e.is_file(follow_symlinks=False) and os.fsencode(e.name).decode(errors='ignore') == e.name]
    paths = [os.path.join(directory, name) for name in names]
    rights = check_acl(uid, paths)
    return sorted((os.path.basename(p) for p in paths if rights.get(p, {}).get('readable') is True),
                  key=str.casefold)
