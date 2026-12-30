import glob
import json
import os
import re
import select
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

# Exclude playlist / concat demuxers, which can open additional paths.
FORMATS = ('mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpegts,mpeg,asf,rm,ogg,mxf,'
           'mp3,flac,wav,aac,ape,aiff,ac3,eac3,dts,wv,dsf,iff,amr')
VIDEO_RATES = {'2160': '18000k', '1440': '9000k', '1080': '4800k', '720': '2400k', '360': '640k'}
SLOTS = threading.BoundedSemaphore(3)
STOP = threading.Event()
# Do not pass the application's gateway credentials to media decoders.
ENV = {key: os.environ[key] for key in (
    'PATH', 'LD_LIBRARY_PATH', 'LANG', 'LIBVA_DRIVER_NAME', 'LIBVA_DRIVERS_PATH'
) if key in os.environ}


def source(tool, fd, *options):
    binary = shutil.which(tool) or shutil.which(tool, path='/usr/trim/bin:/usr/local/bin:/usr/bin:/usr/trim/lib/mediasrv')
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


def render_nodes():
    return sorted(glob.glob('/dev/dri/renderD[0-9]*'))


def unavailable_reason():
    nodes = render_nodes()
    if nodes:
        return f'{os.path.basename(nodes[0])} 无读写权限'
    if os.path.isdir('/dev/dri') and not os.access('/dev/dri', os.R_OK | os.X_OK):
        return '/dev/dri 无访问权限'
    return '未找到 GPU 设备节点'


def rockchip_node():
    for path in ('/dev/mpp_service', '/dev/mpp-service', '/dev/vpu_service', '/dev/vpu-service'):
        if os.path.exists(path):
            return path
    try:
        if b'rockchip,rk' in Path('/proc/device-tree/compatible').read_bytes():
            return ''
    except OSError:
        pass
    return None


def ffmpeg_binaries(default):
    # fnOS may ship a different FFmpeg build from the first one on PATH.
    candidates = [default, '/usr/trim/lib/mediasrv/ffmpeg', '/usr/trim/bin/ffmpeg',
                  '/usr/bin/ffmpeg', '/usr/local/bin/ffmpeg']
    seen = set()
    for binary in candidates:
        path = os.path.realpath(binary)
        if path in seen:
            continue
        if binary != default and not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
            continue
        seen.add(path)
        yield binary


def rkmpp_binary(default):
    for binary in ffmpeg_binaries(default):
        try:
            result = subprocess.run([binary, '-hide_banner', '-encoders'], env=ENV,
                                    capture_output=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if not result.returncode and b'h264_rkmpp' in result.stdout.split():
            return binary
    return None


def devices():
    # Recheck on each new stream so permission and driver changes take effect.
    node = rockchip_node()
    if node is not None:
        # The Mali render node on these boards does not provide VAAPI.
        yield 'rkmpp', node
        return
    for path in render_nodes():
        if os.access(path, os.R_OK | os.W_OK):
            yield 'vaapi', path
    if os.path.exists('/dev/nvidiactl'):
        yield 'cuda', '0'


def video_commands(fd, quality, start, cpu, software_only=False, auto=False):
    # Limit automatic output to 720p when full hardware acceleration fails.
    full_only = auto and int(quality) > 720
    rate = VIDEO_RATES[quality]
    # Limit the short edge, preserving portrait orientation without upscaling.
    height = f'trunc(min(ih\\,{quality}*ih/min(iw\\,ih))/2)*2'
    common = ['-map', '0:V:0', '-map', '0:a:0?']
    limits = ['-maxrate', rate, '-bufsize', rate, '-force_key_frames', 'expr:gte(t,n_forced*2)']
    if int(quality) >= 1080:
        limits += ['-profile:v', 'main', '-bf', '0', '-refs', '1']
    options = ['-nostdin', '-ss', str(start), '-threads', '2']
    software = source('ffmpeg', fd, *options) + common
    scale = f'scale=-2:{height}'
    candidates = () if cpu or software_only else devices()
    attempted = False
    reason = ''
    for backend, device in candidates:
        attempted = True
        accelerator = (backend, device)
        if backend == 'rkmpp':
            if not device:
                reason = '未找到 RKMPP 设备节点'
                continue
            if not os.access(device, os.R_OK | os.W_OK):
                reason = f'{os.path.basename(device)} 无读写权限'
                continue
            binary = rkmpp_binary(software[0])
            if not binary:
                reason = '未检测到 h264_rkmpp 编码器'
                continue
            reason = 'RKMPP 启动失败'
            encode = ['-c:v', 'h264_rkmpp', '-b:v', rate] + limits
            decode = ['-hwaccel', 'rkmpp', '-hwaccel_output_format', 'drm_prime']
            hardware = [binary, *decode, *software[1:]]
            resize = f'scale_rkrga=w=trunc(iw*oh/ih/2)*2:h={height}:format=nv12'
            yield accelerator, 'RKMPP · 硬解 + RGA 缩放 + 硬编', hardware + ['-vf', resize] + encode
            if full_only:
                continue
            # Keep the VPU encoder even without RGA or a compatible decoder.
            filters = ['-vf', scale + ',format=nv12']
            download = ['-vf', 'hwdownload,format=nv12,' + scale + ',format=nv12']
            yield accelerator, 'RKMPP · 硬解 + CPU 缩放 + 硬编', hardware + download + encode
            yield accelerator, 'RKMPP · CPU 解码 + 硬编', [binary, *software[1:]] + filters + encode
            continue
        vaapi = backend == 'vaapi'
        encoder = 'h264_vaapi' if vaapi else 'h264_nvenc'
        name = 'VAAPI · ' + os.path.basename(device) if vaapi else 'NVIDIA NVENC'
        encode = ['-c:v', encoder, '-b:v', rate] + limits
        if backend == 'cuda':
            encode += ['-gpu', device]
        # Require hardware frames here. A decoder falling back to software must
        # use the explicit upload path below so diagnostics stay accurate.
        decode = ['-hwaccel', backend, '-hwaccel_device', device,
                  '-hwaccel_output_format', backend]
        hardware = source('ffmpeg', fd, *options, *decode) + common
        resize = f'scale_{backend}=w=-2:h={height}:format=nv12'
        yield accelerator, name + ' · 硬解 + 硬编', hardware + ['-vf', resize] + encode
        if full_only:
            continue
        upload = software
        filters = scale + ',format=nv12'
        if vaapi:
            upload = source('ffmpeg', fd, '-vaapi_device', device, *options) + common
            filters += ',hwupload'
        yield accelerator, name + ' · CPU 解码 + 硬编', upload + ['-vf', filters] + encode
    if full_only:
        for device, name, cmd in video_commands(fd, '720', start, cpu, software_only):
            yield device, name + ' · 降至 720P', cmd
        return
    encode = ['-vf', scale, '-pix_fmt', 'yuv420p', '-c:v', 'libx264',
              '-threads', '2', '-preset', 'veryfast', '-crf', '22']
    name = 'CPU · libx264'
    if software_only:
        name += '（手动软解）'
    elif reason:
        name += f'（自动回退 · {reason}）'
    elif cpu:
        name += '（硬件转码中断，CPU 续播）'
    elif attempted:
        name += '（自动回退）'
    else:
        name += f'（{unavailable_reason()}）'
    yield None, name, software + encode + limits


def transcode(fd, quality, start, client, report=None, cpu=False, software=False, auto=False):
    if (quality != 'audio' and quality not in VIDEO_RATES) or not 0 <= start <= 1e8:
        raise ValueError('无效的转码参数')
    if quality == 'audio':
        audio = source('ffmpeg', fd, '-nostdin', '-ss', str(start), '-threads', '2')
        commands = [(None, 'AAC', audio + ['-map', '0:a:0'])]
    else:
        commands = video_commands(fd, quality, start, cpu, software, auto)
    output = ['-c:a', 'aac', '-ac', '2', '-b:a', '128k', '-map_metadata', '-1',
              '-movflags', '+empty_moov+default_base_moof+frag_keyframe',
              '-frag_duration', '1000000', '-f', 'mp4', 'pipe:1']
    with worker():
        deadline = time.monotonic() + 10
        failures = []
        for accelerator, name, cmd in commands:
            vaapi = accelerator and accelerator[0] == 'vaapi'
            binaries = ffmpeg_binaries(cmd[0]) if vaapi else [cmd[0]]
            for binary in binaries:
                if accelerator and time.monotonic() >= deadline:
                    break
                startup_deadline = min(deadline, time.monotonic() + 5) if accelerator else None
                mode = name
                if vaapi and os.path.isabs(binary):
                    mode += f' · {binary}'
                if failures and (not accelerator or (vaapi and '-hwaccel' not in cmd)):
                    mode += ' · ' + '；'.join(dict.fromkeys(failures))
                failure = yield from run_encoder([binary, *cmd[1:], *output], fd, client,
                                                 startup_deadline, mode, report, accelerator)
                if not failure:
                    return
                if vaapi:
                    stage = '硬解转码' if '-hwaccel' in cmd else '上传硬编'
                    failures.append(f'{stage} {binary}：{failure}')


def vaapi_error(stderr):
    # Only fixed labels may leave the server. FFmpeg can include private media
    # paths, metadata and control characters in its diagnostic output.
    message = stderr.decode('utf-8', 'replace').lower()
    for patterns, label in [
        (('permission denied', 'operation not permitted'), '设备或驱动访问被拒绝'),
        (('error while loading shared libraries', 'symbol lookup error'), '动态库加载失败'),
        (("unknown encoder 'h264_vaapi'", 'encoder h264_vaapi not found'), '缺少 h264_vaapi 编码器'),
        (("no such filter: 'scale_vaapi'",), '缺少 scale_vaapi 滤镜'),
        (('unrecognized option', 'unrecognized hwaccel'), 'FFmpeg 不支持硬件参数'),
        (('no va display', 'initialise vaapi', 'initialize vaapi', 'device creation failed',
          'failed to open vaapi', 'libva error'), 'VAAPI 设备或驱动初始化失败'),
        (('rate control', 'rc mode'), '硬编码率控制不兼容'),
        (('no usable encoding', 'no usable entrypoint', 'h264_vaapi'), 'H.264 硬编码失败'),
        (('scale_vaapi', 'hwupload', 'filter network', 'impossible to convert'), '硬件缩放或像素格式转换失败'),
        (('hwaccel', 'hardware accelerator', 'failed setup for format', 'decode'), '硬件解码失败'),
    ]:
        if any(pattern in message for pattern in patterns):
            return label
    return '未输出有效媒体数据'


def has_media(data):
    # Skip complete top-level MP4 boxes. An empty moov alone does not mean
    # the hardware encoder has successfully produced any media.
    pos = 0
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], 'big')
        if size < 8:
            return False
        if data[pos + 4:pos + 8] == b'mdat':
            return size > 8 and len(data) > pos + 8
        pos += size
    return False


def run_encoder(cmd, fd, client, deadline, name, report, accelerator):
    pending = bytearray()
    started = False
    errors = bytearray()
    capture = accelerator and accelerator[0] == 'vaapi'
    try:
        proc = subprocess.Popen(cmd, env=ENV, pass_fds=(fd,), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE if capture else subprocess.DEVNULL)
    except OSError:
        # An optional vendor binary may disappear after capability detection.
        if accelerator:
            return 'FFmpeg 启动失败'
        raise
    with proc:
        readers = [proc.stdout, client]
        if capture:
            readers.append(proc.stderr)
            os.set_blocking(proc.stderr.fileno(), False)

        def drain_errors():
            chunk = proc.stderr.read1(65536)
            if not chunk:
                readers.remove(proc.stderr)
            elif not started:
                errors.extend(chunk[:max(0, 8192 - len(errors))])

        try:
            while not STOP.is_set():
                if deadline and not started and time.monotonic() >= deadline:
                    return '硬件启动超时'
                ready, _, _ = select.select(readers, [], [], 1)
                if client in ready:
                    return False
                if proc.stderr in ready:
                    drain_errors()
                if proc.stdout not in ready:
                    continue
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    if started and deadline and proc.wait() and report:
                        report(name, True, accelerator)
                    if not started and capture:
                        if proc.stderr in readers:
                            drain_errors()
                        return vaapi_error(errors)
                    return not started
                if not started:
                    if deadline:
                        pending.extend(chunk)
                        if len(pending) > 2 ** 20:
                            return '启动缓冲超限'
                        if not has_media(pending):
                            continue
                        chunk = bytes(pending)
                        pending.clear()
                    started = True
                    if report:
                        report(name, False, accelerator)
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
