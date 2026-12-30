import json
import mimetypes
import os
import signal
import socket
import threading
from collections import OrderedDict
from contextlib import closing, suppress
from weakref import WeakSet
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingUnixStreamServer
from urllib.parse import parse_qs, urlsplit

import gpu
import media
from access import APP, ENTRY, GrantRequired, authorize, opened, playlist

STATIC = {'index.html', 'player.js', 'style.css', 'scope.js', 'picker.js',
          'vendor/trim-web-app.js', 'auth-callback.html', 'cover.svg', 'icon.svg'}

# A video element cannot read response headers. Retain recent results after
# FFmpeg exits because the browser can still be playing buffered fragments.
STREAMS = OrderedDict()
STREAM_LOCK = threading.Lock()


def record_stream(key, mode, failed, accelerator=None):
    with STREAM_LOCK:
        STREAMS[key] = (mode, failed, accelerator)
        STREAMS.move_to_end(key)
        if len(STREAMS) > 512:
            STREAMS.popitem(last=False)


class PlayerServer(ThreadingUnixStreamServer):
    def __init__(self, path):
        self.clients = WeakSet()
        super().__init__(path, Handler)

    def get_request(self):
        client, address = super().get_request()
        self.clients.add(client)
        return client, address

    def server_close(self):
        # Wake idle readers and blocked sendfile calls before joining handlers.
        for client in list(self.clients):
            with suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self, *args):
        pass  # Request URLs contain private paths.

    def headers_for(self, status, mime, length=None, **extra):
        self.sent = True
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'private, no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        if length is not None:
            self.send_header('Content-Length', str(length))
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()

    def reply(self, data, status=200, mime='application/json'):
        if self.sent:
            return
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.headers_for(status, mime, len(data))
        if self.command != 'HEAD':
            self.wfile.write(data)

    def original(self, fd, path):
        size = os.fstat(fd).st_size
        header = self.headers.get('Range')
        try:
            start, end = media.byte_range(header, size)
        except ValueError:
            return self.headers_for(416, 'text/plain', 0, **{'Content-Range': f'bytes */{size}'})
        extra = {'Accept-Ranges': 'bytes', 'X-Accel-Buffering': 'no'}
        if header:
            extra['Content-Range'] = f'bytes {start}-{end}/{size}'
        length = end - start + 1
        mime = mimetypes.guess_type(path)[0] or 'application/octet-stream'
        if path.lower().endswith(('.ts', '.mts', '.m2ts')):
            mime = 'video/mp2t'
        self.headers_for(206 if header else 200, mime, length, **extra)
        if self.command != 'HEAD' and length:
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                self.connection.sendfile(stream, start, length)

    def dispatch(self):
        url = urlsplit(self.path)
        route = url.path.removeprefix(ENTRY['gatewayPrefix']).lstrip('/') or 'index.html'
        if route in STATIC:
            return self.reply((APP / 'www' / route).read_bytes(), mime=mimetypes.guess_type(route)[0])
        if route not in ('list', 'info', 'play', 'status'):
            return self.reply({}, 404)
        uid = self.headers.get('X-Trim-Userid', '')
        if not uid.isdecimal() or len(uid) > 18 or self.headers.get('Sec-Fetch-Site') == 'cross-site':
            raise PermissionError('请从飞牛桌面打开')
        args = parse_qs(url.query, max_num_fields=8)
        stream_id = args.get('stream', [''])[0]
        if len(stream_id) > 64:
            raise ValueError('无效的播放标识')
        key = (uid, stream_id)
        if route == 'status':
            with STREAM_LOCK:
                status = STREAMS.get(key)
            if not status:
                return self.reply({})
            mode, failed, accelerator = status
            data = dict(mode=mode, failed=failed)
            if accelerator:
                data['device'] = gpu.accelerator_name(*accelerator)
            return self.reply(data)
        path = args.get('path', [''])[0]
        authorize(int(uid), path, route == 'list')
        if route == 'list':
            return self.reply(playlist(int(uid), path))
        with opened(path) as fd:
            if route == 'info':
                return self.reply(media.probe(fd))
            quality = args.get('quality', ['original'])[0]
            if quality == 'original':
                return self.original(fd, path)
            start = float(args.get('start', ['0'])[0])
            mime = 'audio/mp4' if quality == 'audio' else 'video/mp4'
            if self.command == 'HEAD':
                return self.headers_for(200, mime)
            def report(mode, failed, accelerator):
                if stream_id:
                    record_stream(key, mode, failed, accelerator)

            cpu = args.get('cpu') == ['1']
            software = args.get('decoder') == ['software']
            auto = args.get('auto') == ['1']
            with closing(media.transcode(fd, quality, start, self.connection, report, cpu, software, auto)) as stream:
                first = next(stream, None)
                if not first:
                    raise ValueError('转码失败，请检查系统编码器')
                self.headers_for(200, mime, **{'X-Accel-Buffering': 'no'})
                self.wfile.write(first)
                for chunk in stream:
                    self.wfile.write(chunk)

    def do_GET(self):
        self.sent = False
        try:
            self.dispatch()
        except GrantRequired as exc:
            self.reply(dict(directory=str(exc), error='请授权媒体所在目录'), 403)
        except PermissionError as exc:
            self.reply(dict(error='读取权限不足' if exc.errno else str(exc)), 403)
        except ValueError as exc:
            self.reply(dict(error=str(exc)), 400)
        except RuntimeError as exc:
            self.reply(dict(error=str(exc)), 503)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            print(type(exc).__name__, flush=True)
            self.reply(dict(error='无法读取，请检查文件及飞牛接口'), 500)

    do_HEAD = do_GET


if __name__ == '__main__':
    path = APP / 'app.sock'
    signal.signal(signal.SIGTERM, lambda *_: media.STOP.set())
    with PlayerServer(str(path)) as server:
        os.chmod(path, 0o666)
        server.timeout = 0.3
        while not media.STOP.is_set():
            server.handle_request()
