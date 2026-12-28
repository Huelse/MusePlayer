"""Resolve only the accelerator that produced the current video stream."""
import re
import subprocess
from functools import lru_cache
from pathlib import Path

DRM = Path('/sys/class/drm')
COMPATIBLE = Path('/proc/device-tree/compatible')
PCI_IDS = (Path('/usr/share/misc/pci.ids'), Path('/usr/share/hwdata/pci.ids'))
AMD_IDS = Path('/usr/share/libdrm/amdgpu.ids')
VENDORS = {'8086': 'Intel', '1002': 'AMD', '10de': 'NVIDIA'}


def read(path):
    try:
        return path.read_text(errors='replace').strip()
    except OSError:
        return ''


@lru_cache(maxsize=64)
def pci_model(vendor, device, revision):
    if vendor == '1002' and revision:
        for line in read(AMD_IDS).splitlines():
            fields = line.split(',', 2)
            if len(fields) == 3 and [s.strip().lower() for s in fields[:2]] == [device, revision]:
                return fields[2].strip()
    for path in PCI_IDS:
        section = False
        for line in read(path).splitlines():
            if not line or line.startswith('#'):
                continue
            if not line.startswith('\t'):
                if section:
                    break
                section = line.startswith(vendor + ' ')
            elif section and line.startswith('\t' + device + ' '):
                model = line.split(None, 1)[-1]
                # PCI names often include a chip codename before the retail model.
                match = re.search(r'\[((?:UHD|HD|Iris|Arc|Radeon|GeForce) [^]]+)\]$', model)
                return match[1] if match else model
    # Minimal fnOS installations may omit the PCI database.
    if (vendor, device) == ('8086', '3185'):
        return 'UHD Graphics 600'
    return ''


def branded(vendor, model):
    if model.lower().startswith(vendor.lower() + ' '):
        return model
    return f'{vendor} {model}'.strip()


def drm_name(node):
    root = DRM / Path(node).name / 'device'
    vendor, device, revision = (read(root / key).lower().removeprefix('0x')
                                for key in ('vendor', 'device', 'revision'))
    brand = VENDORS.get(vendor, '')
    model = read(root / 'product_name')
    if vendor and device:
        model = model or pci_model(vendor, device, revision)
        if not model:
            model = f'PCI {vendor}:{device}'
    return branded(brand, model) or Path(node).name


def nvidia_name(index):
    models = set()
    for path in Path('/proc/driver/nvidia/gpus').glob('*/information'):
        match = re.search(r'^Model:\s*(.+)$', read(path), re.M)
        if match:
            models.add(match[1].strip())
    if not models:
        try:
            result = subprocess.run(['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'],
                                    capture_output=True, timeout=1, check=True,
                                    env={'PATH': '/usr/bin:/usr/local/bin:/usr/trim/bin'})
            models = set(result.stdout.decode(errors='replace').strip().splitlines())
        except (OSError, subprocess.SubprocessError):
            pass
    # CUDA ordinals need not match the ordering used by nvidia-smi.
    if len(models) == 1:
        return branded('NVIDIA', models.pop())
    return f'NVIDIA · CUDA {index}'


def accelerator_name(backend, device):
    if backend == 'rkmpp':
        match = re.search(r'rockchip,(rk[0-9]+[a-z0-9]*)\x00', read(COMPATIBLE), re.I)
        return 'Rockchip ' + (match[1].upper() if match else 'RKMPP')
    if backend == 'cuda':
        return nvidia_name(device)
    return drm_name(device)
