import json
import os
import re
import select
import shutil
import subprocess
import threading
from contextlib import contextmanager

# Exclude playlist / concat demuxers, which can open additional paths.
FORMATS = ('mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpegts,mpeg,asf,rm,ogg,mxf,'
           'mp3,flac,wav,aac,ape,aiff,ac3,eac3,dts,wv,dsf,iff,amr')
VIDEO_RATES = {'1080': '4800k', '720': '2400k', '360': '640k'}
SLOTS = threading.BoundedSemaphore(3)
STOP = threading.Event()
# Do not pass the application's gateway credentials to media decoders.
ENV = {key: os.environ[key] for key in ('PATH', 'LD_LIBRARY_PATH', 'LANG') if key in os.environ}


def source(tool, fd, *options):
    binary = shutil.which(tool) or shutil.which(tool, path='/usr/trim/bin:/usr/local/bin:/usr/bin')
    if not binary:
        raise RuntimeError(f'系统未安装 {tool}')
    return [binary, '-v', 'error', *options, '-protocol_whitelist', 'file',
            '-format_whitelist', FORMATS, '-i', f'/proc/self/fd/{fd}']


@contextmanager
def worker():
    if not SLOTS.acquire(timeout=2):
        raise RuntimeError('分析或转码繁忙，请稍后重试')
    try:
        yield
    finally:
        SLOTS.release()


def probe(fd):
    cmd = source('ffprobe', fd) + ['-show_streams', '-show_format', '-of', 'json']
    with worker():
        result = subprocess.run(cmd, env=ENV, pass_fds=(fd,), capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError('无法识别媒体格式')
    info = json.loads(result.stdout)
    info['format'].pop('filename', None)
    return info


def transcode(fd, quality, start, client):
    if (quality != 'audio' and quality not in VIDEO_RATES) or not 0 <= start <= 1e8:
        raise ValueError('无效的转码参数')
    cmd = source('ffmpeg', fd, '-nostdin', '-ss', str(start), '-threads', '2')
    if quality == 'audio':
        cmd += ['-map', '0:a:0']
    else:
        rate = VIDEO_RATES[quality]
        cmd += ['-map', '0:V:0', '-map', '0:a:0?', '-vf',
                f"scale=-2:trunc(min(ih\\,{quality})/2)*2", '-pix_fmt', 'yuv420p',
                '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '22',
                '-maxrate', rate, '-bufsize', rate, '-force_key_frames', 'expr:gte(t,n_forced*2)']
        if quality == '1080':
            # Avoid B-frame reordering and limit reference frames in compatibility mode.
            cmd += ['-profile:v', 'main', '-bf', '0', '-refs', '1']
    cmd += ['-c:a', 'aac', '-ac', '2', '-b:a', '128k', '-map_metadata', '-1',
            '-movflags', '+empty_moov+default_base_moof+frag_keyframe',
            '-frag_duration', '1000000', '-f', 'mp4', 'pipe:1']
    with worker(), subprocess.Popen(cmd, env=ENV, pass_fds=(fd,), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL) as proc:
        try:
            while not STOP.is_set():
                ready, _, _ = select.select([proc.stdout, client], [], [], 1)
                if client in ready:
                    break
                if proc.stdout in ready:
                    chunk = proc.stdout.read1(65536)
                    if not chunk:
                        break
                    yield chunk
        finally:
            if proc.poll() is None:
                proc.kill()


def byte_range(header, size):
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})', header)
    if not match or not any(match.groups()):
        raise ValueError
    first, last = match.groups()
    start = int(first) if first else max(0, size - int(last))
    end = min(size - 1, int(last)) if first and last else size - 1
    if start > end:
        raise ValueError
    return start, end
