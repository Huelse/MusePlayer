import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/server'))
import gpu


class GpuTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(gpu, 'DRM', self.root))
        self.enterContext(patch.object(gpu, 'AMD_IDS', self.root / 'amdgpu.ids'))
        self.enterContext(patch.object(gpu, 'PCI_IDS', [self.root / 'pci.ids']))
        gpu.pci_model.cache_clear()
        self.addCleanup(gpu.pci_model.cache_clear)

    def node(self, name, vendor, device, revision):
        folder = self.root / name / 'device'
        folder.mkdir(parents=True)
        for key, value in zip(('vendor', 'device', 'revision'), (vendor, device, revision)):
            (folder / key).write_text('0x' + value + '\n')
        return '/dev/dri/' + name

    def test_distinct_render_nodes(self):
        intel = self.node('renderD128', '8086', '3185', '01')
        amd = self.node('renderD129', '1002', '15bf', 'c1')
        other = self.node('renderD130', '1002', '15bf', 'c3')
        gpu.AMD_IDS.write_text('15BF, C1, AMD Radeon 780M Graphics\n15BF, C3, AMD Radeon 760M Graphics')
        self.assertEqual(gpu.accelerator_name('vaapi', intel), 'Intel UHD Graphics 600')
        self.assertEqual(gpu.accelerator_name('vaapi', amd), 'AMD Radeon 780M Graphics')
        self.assertEqual(gpu.accelerator_name('vaapi', other), 'AMD Radeon 760M Graphics')

    def test_pci_lookup_and_unknown(self):
        gpu.PCI_IDS[0].write_text('1002  AMD\n\t1234  Other\n8086  Intel\n\t1234  Test GPU\n')
        intel = self.node('renderD128', '8086', '1234', '01')
        amd = self.node('renderD129', '1002', 'ffee', '01')
        self.assertEqual(gpu.drm_name(intel), 'Intel Test GPU')
        self.assertEqual(gpu.drm_name(amd), 'AMD PCI 1002:ffee')
        self.assertEqual(gpu.drm_name('/dev/dri/renderD130'), 'renderD130')

    def test_rockchip(self):
        with patch.object(gpu, 'COMPATIBLE', self.root / 'compatible'):
            gpu.COMPATIBLE.write_bytes(b'board,test\0rockchip,rk3566\0')
            self.assertEqual(gpu.accelerator_name('rkmpp', '/dev/mpp_service'), 'Rockchip RK3566')

    def test_nvidia(self):
        with patch.object(Path, 'glob', return_value=[]), patch.object(subprocess, 'run') as run:
            run.return_value.stdout = b'NVIDIA GeForce RTX 3060\n'
            self.assertEqual(gpu.nvidia_name('0'), 'NVIDIA GeForce RTX 3060')
            run.return_value.stdout += b'NVIDIA GeForce RTX 4060\n'
            self.assertEqual(gpu.nvidia_name('0'), 'NVIDIA · CUDA 0')
