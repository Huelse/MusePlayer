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

    def request(self, route='play', path=None, uid='200', method='GET', span=None):
        url = '/app/MusePlayer/' + route + '?' + urlencode({'path': str(path or self.track)})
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

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg and ffprobe')
    def test_transcode(self):
        source = self.root / 'input.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=800x450',
                        '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '2', str(source)], check=True)
        client, service = socket.socketpair()
        with client, service, source.open('rb') as stream:
            for quality, height in [('360', 360), ('720', 450), ('1080', 450), ('audio', None)]:
                out = self.root / 'output.mp4'
                out.write_bytes(b''.join(media.transcode(stream.fileno(), quality, 0.5, service)))
                with out.open('rb') as result:
                    info = media.probe(result.fileno())
                self.assertEqual(info['streams'][0].get('height'), height)
                if quality == '1080':
                    self.assertEqual(info['streams'][0]['profile'], 'Main')
                    self.assertEqual(info['streams'][0]['has_b_frames'], 0)
                self.assertEqual(info['streams'][-1]['codec_name'], 'aac')
                self.assertLess(float(info['format']['duration']), 1.9)
