import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/server'))
import access
import media
import server


class PlayerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.track = self.root / '曲目 & #1.MP3'
        self.track.write_bytes(b'0123456789')
        self.allowed = {str(self.root), str(self.track)}
        self.enterContext(patch.dict(os.environ, TRIM_DATA_ACCESSIBLE_PATHS=''))
        self.enterContext(patch.object(access, 'trim_api', self.gateway))

    def gateway(self, method, uid, **data):
        self.assertEqual(uid, 200)
        if method == 'trim.file.getUserAccessibleFolders':
            return {'paths': [str(self.root)]}
        self.assertEqual(method, 'trim.file.checkUserACL')
        return [{'path': p, 'readable': p in self.allowed} for p in data['path']]

    def request(self, route='play', path=None, uid='200', method='GET', span=None, **args):
        url = '/app/MusePlayer/' + route + '?' + urlencode({'path': str(path or self.track), **args})
        headers = f'X-Trim-Userid: {uid}\r\n'
        if span:
            headers += f'Range: bytes={span}\r\n'
        client, service = socket.socketpair()
        with client, service:
            client.sendall(f'{method} {url} HTTP/1.0\r\n{headers}\r\n'.encode())
            server.Handler(service, '', None)
            service.shutdown(socket.SHUT_WR)
            with http.client.HTTPResponse(client, method=method) as response:
                response.begin()
                return response.status, response.headers, response.read()

    def test_shutdown_with_idle_client(self):
        path = str(self.root / 'app.sock')
        service = server.PlayerServer(path)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)
            service.handle_request()
            stop = threading.Thread(target=service.server_close)
            stop.start()
            stop.join(timeout=2)
            self.assertFalse(stop.is_alive(), 'shutdown blocked on an idle request')

    def test_original(self):
        self.assertEqual(self.request()[2], b'0123456789')
        status, headers, body = self.request(span='2-5')
        self.assertEqual((status, headers['Content-Range'], body), (206, 'bytes 2-5/10', b'2345'))
        self.assertEqual(self.request(span='-3')[2], b'789')
        self.assertEqual(self.request(span='8-')[2], b'89')
        self.assertEqual(self.request(span='10-')[0], 416)
        self.assertEqual(self.request(method='HEAD')[2], b'')

    def test_authorization(self):
        self.assertEqual(self.request(uid='')[0], 403)
        other = str(self.root) + '-other'
        status, _, body = self.request('list', other)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)['directory'], other)
        self.assertEqual(self.request(path=self.root / '..' / 'x.mp3')[0], 400)
        self.allowed.clear()
        self.assertEqual(self.request()[0], 403)
        self.assertEqual(self.request('info')[0], 403)

    def test_playlist_and_symlinks(self):
        (self.root / 'private.mp4').touch()
        link = self.root / 'link.wav'
        link.symlink_to(self.track)
        self.allowed.add(str(link))
        self.assertEqual(json.loads(self.request('list', self.root)[2]), [self.track.name])
        with self.assertRaises(OSError), access.opened(str(link)):
            self.fail('link opened')

    def test_stream_status(self):
        self.assertEqual(self.request('status', uid='')[0], 403)
        server.record_stream(('200', 'abc'), 'VAAPI', False)
        self.assertEqual(json.loads(self.request('status', stream='abc')[2]),
                         {'mode': 'VAAPI', 'failed': False})
        self.assertEqual(json.loads(self.request('status', stream='abc', uid='201')[2]), {})
        self.assertEqual(json.loads(self.request('status', stream='def')[2]), {})
        server.record_stream(('200', 'abc'), 'VAAPI', False, ('vaapi', '/dev/dri/renderD129'))
        with patch.object(server.gpu, 'accelerator_name', return_value='AMD Radeon 780M') as identify:
            self.assertEqual(json.loads(self.request('status', stream='abc')[2])['device'], 'AMD Radeon 780M')
            identify.assert_called_once_with('vaapi', '/dev/dri/renderD129')

    def test_gpu_permissions(self):
        config = json.loads((access.APP.parent / 'config/privilege').read_text())
        self.assertEqual(config['defaults']['run-as'], 'package')
        self.assertEqual(set(config['join-groups']), {'render', 'video'})
        node = '/dev/dri/renderD128'
        with patch.object(media, 'rockchip_node', return_value=None), \
                patch.object(media, 'render_nodes', return_value=[node]), \
                patch.object(os.path, 'exists', return_value=False), \
                patch.object(os, 'access', return_value=False) as allowed:
            self.assertEqual(list(media.devices()), [])
            self.assertIn('renderD128 无读写权限', media.unavailable_reason())
            allowed.return_value = True
            self.assertEqual(list(media.devices()), [('vaapi', node)])
        with patch.object(media, 'render_nodes', return_value=[]), \
                patch.object(os.path, 'isdir', return_value=False):
            self.assertIn('未找到', media.unavailable_reason())

    def test_gpu_commands(self):
        with patch.object(media, 'rockchip_node', return_value=None), \
                patch.object(media.glob, 'glob', return_value=['/dev/dri/renderD128']), \
                patch.object(os, 'access', return_value=True), \
                patch.object(os.path, 'exists', return_value=True), \
                patch.object(shutil, 'which', return_value='ffmpeg'):
            commands = list(media.video_commands(7, '1080', 12, False))
        self.assertEqual([cmd[cmd.index('-c:v') + 1] for _, _, cmd in commands],
                         ['h264_vaapi', 'h264_vaapi', 'h264_nvenc', 'h264_nvenc', 'libx264'])
        for hardware, name, cmd in commands:
            self.assertEqual(cmd[cmd.index('-ss') + 1], '12')
            self.assertEqual(cmd[cmd.index('-bf') + 1], '0')
            self.assertEqual(cmd[cmd.index('-i') + 1], '/proc/self/fd/7')
        self.assertIn('hwupload', ' '.join(commands[1][2]))
        self.assertIn('scale_cuda', ' '.join(commands[2][2]))

    def test_auto_high_tiers(self):
        with patch.object(media, 'devices', return_value=[('vaapi', '/dev/dri/renderD128')]), \
                patch.object(shutil, 'which', return_value='ffmpeg'):
            for tier, rate in [('1440', '9000k'), ('2160', '18000k')]:
                commands = list(media.video_commands(7, tier, 12, False, auto=True))
                self.assertEqual(len(commands), 4)
                first = commands[0][2]
                self.assertIn('-hwaccel', first)
                self.assertIn(rate, first)
                self.assertIn(tier, first[first.index('-vf') + 1])
                for _, name, cmd in commands[1:]:
                    self.assertIn('720P', name)
                    self.assertIn('720', cmd[cmd.index('-vf') + 1])
                for cpu, software in [(True, False), (False, True)]:
                    fallback = list(media.video_commands(7, tier, 12, cpu, software, auto=True))
                    self.assertEqual(len(fallback), 1)
                    self.assertIn('720P', fallback[0][1])
                manual = list(media.video_commands(7, tier, 12, False))
                self.assertIn(tier, manual[-1][2][manual[-1][2].index('-vf') + 1])

    def test_rockchip_detection(self):
        with patch.object(os.path, 'exists', side_effect=lambda p: p == '/dev/mpp_service'):
            self.assertEqual(list(media.devices()), [('rkmpp', '/dev/mpp_service')])
        with patch.object(os.path, 'exists', return_value=False), \
                patch.object(Path, 'read_bytes', return_value=b'rockchip,rk3566'):
            self.assertEqual(list(media.devices()), [('rkmpp', '')])

    def test_rockchip_commands(self):
        def probe(cmd, **kwargs):
            encoders = b' V..... h264_rkmpp ' if cmd[0] == '/usr/trim/bin/ffmpeg' else b'libx264'
            return subprocess.CompletedProcess(cmd, 0, encoders)

        with patch.object(media, 'rockchip_node', return_value='/dev/mpp_service'), \
                patch.object(os, 'access', return_value=True), \
                patch.object(os.path, 'isfile', return_value=True), \
                patch.object(shutil, 'which', return_value='/usr/bin/ffmpeg'), \
                patch.object(subprocess, 'run', side_effect=probe):
            commands = list(media.video_commands(5, '720', 12, False))
        self.assertEqual(len(commands), 4)
        for hardware, name, cmd in commands[:3]:
            self.assertTrue(hardware)
            self.assertIn('RKMPP', name)
            self.assertEqual(cmd[0], '/usr/trim/bin/ffmpeg')
            self.assertIn('h264_rkmpp', cmd)
            self.assertIn('/proc/self/fd/5', cmd)
            self.assertEqual(cmd[cmd.index('-ss') + 1], '12')
        self.assertIn('drm_prime', commands[0][2])
        self.assertIn('scale_rkrga', ' '.join(commands[0][2]))
        self.assertIn('hwdownload', ' '.join(commands[1][2]))
        self.assertNotIn('-hwaccel', commands[2][2])
        self.assertEqual(commands[3][2][0], '/usr/bin/ffmpeg')
        self.assertIn('libx264', commands[3][2])

    def test_rockchip_diagnostics(self):
        for node, allowed, reason in [('', True, '未找到 RKMPP'),
                                      ('/dev/mpp_service', False, '无读写权限'),
                                      ('/dev/mpp_service', True, 'h264_rkmpp')]:
            with patch.object(media, 'rockchip_node', return_value=node), \
                    patch.object(shutil, 'which', return_value='ffmpeg'), \
                    patch.object(os, 'access', return_value=allowed), \
                    patch.object(media, 'rkmpp_binary', return_value=None):
                commands = list(media.video_commands(5, '720', 0, False))
                self.assertEqual(len(commands), 1)
                self.assertIn(reason, commands[0][1])
                self.assertIn('libx264', commands[0][2])

    def test_missing_hardware_binary(self):
        commands = [(('rkmpp', '/dev/mpp_service'), 'RKMPP', [str(self.root / 'missing')]),
                    (None, 'CPU', [sys.executable, '-c', 'print("cpu")'])]
        client, service = socket.socketpair()
        with client, service, self.track.open('rb') as stream, \
                patch.object(media, 'video_commands', return_value=commands):
            self.assertEqual(b''.join(media.transcode(stream.fileno(), '720', 0, service)), b'cpu\n')

    def test_vaapi_retry_and_diagnostics(self):
        broken = self.root / 'broken'
        broken.write_text(f'#!{sys.executable}\nimport sys\n'
                          'sys.stderr.write("Unknown encoder \'h264_vaapi\' /private/video" + "x"*200000)\n')
        broken.chmod(0o700)
        device = ('vaapi', '/dev/dri/renderD128')
        fragment = b'\x00\x00\x00\x09mdat1'
        commands = [(device, 'VAAPI', [str(broken), '-c', f'import os; os.write(1, {fragment!r})', '-hwaccel']),
                    (None, 'CPU', [sys.executable, '-c', 'print("cpu")'])]
        for candidates in [[str(broken)], [str(broken), sys.executable]]:
            reports = []
            client, service = socket.socketpair()
            with client, service, self.track.open('rb') as stream, \
                    patch.object(media, 'video_commands', return_value=commands), \
                    patch.object(media, 'ffmpeg_binaries', return_value=candidates):
                data = b''.join(media.transcode(stream.fileno(), '720', 0, service,
                                                lambda *args: reports.append(args)))
            mode, failed, active = reports[0]
            self.assertFalse(failed)
            self.assertNotIn('/private/video', mode)
            for binary in candidates:
                self.assertNotIn(binary, mode)
            if len(candidates) == 1:
                self.assertEqual(data, b'cpu\n')
                self.assertIsNone(active)
                self.assertIn('缺少 h264_vaapi 编码器', mode)
            else:
                self.assertEqual(data, fragment)
                self.assertEqual(active, device)
                self.assertEqual(mode, 'VAAPI')

    def test_encoder_fallback(self):
        header = b'\x00\x00\x00\x0cmoovmdat'
        fragment = header + b'\x00\x00\x00\x09mdat1'
        def encoder(data, code):
            return [sys.executable, '-c', f'import os; os.write(1, {data!r}); exit({code})']

        for payload, code, expected in [(header, 1, 'CPU'),
                                        (fragment, 0, 'GPU'), (fragment, 1, 'GPU')]:
            device = ('vaapi', '/dev/dri/renderD129')
            commands = [(device, 'GPU', encoder(payload, code)), (None, 'CPU', encoder(b'cpu', 0))]
            reports = []
            client, service = socket.socketpair()
            with client, service, self.track.open('rb') as stream, \
                    patch.object(media, 'video_commands', return_value=commands), \
                    patch.object(media, 'ffmpeg_binaries', return_value=[sys.executable]):
                data = b''.join(media.transcode(stream.fileno(), '720', 0, service,
                                                lambda *args: reports.append(args)))
            self.assertEqual(data, fragment if payload == fragment else b'cpu')
            active = device if payload == fragment else None
            self.assertTrue(reports[0][0].startswith(expected))
            self.assertEqual(reports[0][1:], (False, active))
            self.assertEqual(reports[-1][1:], (payload == fragment and code == 1, active))

    @unittest.skipUnless(shutil.which('ffmpeg'), 'requires ffmpeg')
    def test_manual_software(self):
        source = self.root / 'manual.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=320x180',
                        '-t', '1', str(source)], check=True)
        self.allowed.add(str(source))
        with patch.object(media, 'devices') as devices:
            code, _, body = self.request(path=source, quality='720', start='0.2',
                                         decoder='software', stream='manual')
            self.assertEqual(code, 200)
            self.assertTrue(media.has_media(body))
            devices.assert_not_called()
        status = json.loads(self.request('status', stream='manual')[2])
        self.assertEqual(status, {'mode': 'CPU · libx264（手动软解）', 'failed': False})

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg and ffprobe')
    def test_transcode(self):
        source = self.root / 'input.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=800x450',
                        '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '2', str(source)], check=True)
        client, service = socket.socketpair()
        with client, service, source.open('rb') as stream:
            with patch.object(media, 'devices', return_value=[('rkmpp', '/dev/null')]), \
                    patch.object(media, 'rkmpp_binary', return_value=shutil.which('ffmpeg')):
                reports = []
                data = b''.join(media.transcode(stream.fileno(), '720', 0.5, service,
                                                lambda *args: reports.append(args)))
                self.assertTrue(media.has_media(data))
                self.assertIn('RKMPP', reports[0][0])
                self.assertFalse(reports[0][1])
            for quality, height in [('360', 360), ('720', 450), ('1080', 450),
                                    ('1440', 450), ('2160', 450), ('audio', None)]:
                out = self.root / 'output.mp4'
                reports = []
                with patch.object(media, 'devices', return_value=[('vaapi', '/dev/nonexistent')]):
                    out.write_bytes(b''.join(media.transcode(stream.fileno(), quality, 0.5, service,
                                                          lambda *args: reports.append(args))))
                mode = 'AAC' if quality == 'audio' else 'CPU · libx264（自动回退）'
                self.assertEqual(len(reports), 1)
                self.assertTrue(reports[0][0].startswith(mode))
                self.assertEqual(reports[0][1:], (False, None))
                if quality != 'audio':
                    self.assertIn('硬解转码', reports[0][0])
                    self.assertIn('上传硬编', reports[0][0])
                with out.open('rb') as result:
                    info = media.probe(result.fileno())
                self.assertEqual(info['streams'][0].get('height'), height)
                if quality == '1080':
                    self.assertEqual(info['streams'][0]['profile'], 'Main')
                    self.assertEqual(info['streams'][0]['has_b_frames'], 0)
                self.assertEqual(info['streams'][-1]['codec_name'], 'aac')
                self.assertLess(float(info['format']['duration']), 1.9)
