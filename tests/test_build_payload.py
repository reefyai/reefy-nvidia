import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/build_payload.py'
SPEC = importlib.util.spec_from_file_location('nvidia_build_payload', SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BuildPayloadTests(unittest.TestCase):
    def test_squashfs_is_reproducible(self):
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(MODULE.subprocess, 'run') as run:
            root = Path(temporary)
            MODULE.squash(root / 'source', root / 'payload.squashfs')

        command = run.call_args.args[0]
        self.assertIn('-mkfs-time', command)
        self.assertIn('-all-time', command)
        self.assertIn('-all-root', command)

    def test_stages_native_libraries_firmware_tools_and_license(self):
        version = MODULE.DRIVER['version']
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            extracted = root / 'extracted'
            toolkit = root / 'toolkit'
            output = root / 'output'
            extracted.mkdir()
            toolkit.mkdir()
            (extracted / 'firmware').mkdir()
            (extracted / '.manifest').write_text(
                f'libcuda.so.{version} 0755 CUDA_LIB NATIVE / MODULE:gpgpu\n'
                'libcuda.so.1 0000 CUDA_SYMLINK NATIVE / '
                f'libcuda.so.{version} MODULE:gpgpu\n'
                f'libnvidia-ngx.so.{version} 0755 OPENGL_LIB NATIVE '
                'MODULE:ngx\n'
                f'./32/libcuda.so.{version} 0755 CUDA_LIB COMPAT32 / '
                'MODULE:gpgpu\n')
            (extracted / f'libcuda.so.{version}').write_bytes(b'cuda')
            (extracted / f'libnvidia-ngx.so.{version}').write_bytes(b'ngx')
            (extracted / 'nvidia-smi').write_bytes(b'smi')
            (extracted / 'nvidia-smi').chmod(0o600)
            (extracted / 'nvidia-ngx-updater').write_bytes(b'updater')
            (extracted / 'nvidia-ngx-updater').chmod(0o600)
            (extracted / 'nvidia_icd.json').write_text('{}')
            (extracted / '10_nvidia.json').write_text('{}')
            (extracted / 'nvidia_layers.json').write_text('{}')
            for name in (
                    '09_nvidia_wayland2.json',
                    '10_nvidia_wayland.json',
                    '15_nvidia_gbm.json',
                    '20_nvidia_xcb.json',
                    '20_nvidia_xlib.json'):
                (extracted / name).write_text('{}')
            for name in (
                    f'nvidia-application-profiles-{version}-rc',
                    f'nvidia-application-profiles-{version}-key-documentation',
                    'nvoptix.bin',
                    'sandboxutils-filelist.json'):
                (extracted / name).write_bytes(name.encode())
            (extracted / 'LICENSE').write_text('license')
            for name in ('gsp_tu10x.bin', 'gsp_ga10x.bin'):
                (extracted / 'firmware' / name).write_bytes(name.encode())
            for name in ('nvidia-ctk', 'nvidia-cdi-hook'):
                (toolkit / name).write_bytes(name.encode())
                (toolkit / name).chmod(0o600)

            MODULE.stage_common(extracted, toolkit, output)

            self.assertEqual(
                (output / f'usr/lib/libcuda.so.{version}').read_bytes(), b'cuda')
            self.assertEqual(
                (output / 'usr/lib/libcuda.so.1').readlink(),
                Path(f'libcuda.so.{version}'))
            self.assertEqual(
                (output / 'usr/lib/libnvidia-ngx.so.1').readlink(),
                Path(f'libnvidia-ngx.so.{version}'))
            self.assertEqual(
                (output / 'usr/lib/libnvidia-ngx.so').readlink(),
                Path('libnvidia-ngx.so.1'))
            self.assertFalse((output / 'usr/lib/32').exists())
            self.assertEqual(
                (output / 'usr/share/licenses/nvidia-driver/LICENSE').read_text(),
                'license')
            self.assertEqual(len(list(
                (output / f'lib/firmware/nvidia/{version}').glob('gsp_*.bin'))), 2)
            self.assertEqual(
                (output / 'usr/share/nvidia/nvoptix.bin').read_bytes(),
                b'nvoptix.bin')
            self.assertTrue((
                output / 'usr/share/vulkan/implicit_layer.d/nvidia_layers.json'
            ).is_file())
            self.assertTrue((
                output / 'usr/share/nvidia/files.d/sandboxutils-filelist.json'
            ).is_file())
            for name in (
                    'nvidia-smi', 'nvidia-ngx-updater',
                    'nvidia-ctk', 'nvidia-cdi-hook'):
                self.assertEqual(
                    (output / 'usr/bin' / name).stat().st_mode & 0o777,
                    0o755)
            hook = output / 'usr/lib/reefy/activate'
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            self.assertIn(
                'NVIDIA driver found no usable GPUs', hook.read_text())

    def test_config_selects_fixed_provider_activation_hook(self):
        source = SCRIPT.read_text()
        self.assertIn(
            "'activation_hook': 'usr/lib/reefy/activate'", source)

    def test_activation_hook_atomically_publishes_runtime_cdi(self):
        script = (SCRIPT.parent / 'activate').read_text()
        self.assertIn('--output="$temporary"', script)
        self.assertIn('mv -f "$temporary" /run/cdi/nvidia.yaml', script)
        self.assertIn('--driver-root="$DRIVER_ROOT" --dev-root=/', script)
        self.assertIn(
            'DRIVER_ROOT=/run/reefy-artifacts/providers/nvidia-driver', script)
        self.assertNotIn('/sys/bus/pci', script)

    def test_kernel_stage_requires_complete_module_set(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            modules = root / 'modules'
            modules.mkdir()
            for name in ('nvidia', 'nvidia-drm', 'nvidia-modeset', 'nvidia-uvm'):
                (modules / f'{name}.ko.xz').write_bytes(name.encode())

            output = root / 'output'
            MODULE.stage_kernel(modules, '6.18.40', output)
            installed = output / 'lib/modules/6.18.40/extra/nvidia'
            self.assertEqual(len(list(installed.glob('nvidia*.ko.xz'))), 4)

            (modules / 'nvidia-uvm.ko.xz').unlink()
            with self.assertRaises(SystemExit):
                MODULE.stage_kernel(modules, '6.18.41', root / 'incomplete')


if __name__ == '__main__':
    unittest.main()
