"""Exercise installation with fake apt and isolated launchers, never real settings."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallSandbox(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='music-install-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "user's home"
        self.home.mkdir()
        self.env = {**os.environ, 'HOME': str(self.home),
                    'XDG_DATA_HOME': str(self.home / 'data'),
                    'XDG_STATE_HOME': str(self.home / 'state')}
        self.source = self.root / 'Music $archive `test` 100% "quoted" \\ files'
        self.source.mkdir()


@unittest.skipIf(os.geteuid() == 0, 'The installer deliberately refuses root')
class DependencyTests(InstallSandbox):
    def setUp(self):
        super().setUp()
        shutil.copy2(ROOT / 'install.sh', self.source / 'install.sh')
        (self.source / 'run-local').write_text(
            'import os\nfrom pathlib import Path\n'
            'Path(os.environ["HOME"], "installed").write_text("ready")\n')
        bindir = self.root / 'bin'
        bindir.mkdir()
        for name, contents in {
            'dpkg-query': '#!/bin/bash\ncase " $TEST_MISSING " in\n'
                          ' *" ${@: -1} "*) exit 1;;\nesac\nprintf installed\n',
            'sudo': '#!/bin/bash\nprintf "%s\\n" "$*" >> "$HOME/apt.log"\n'
                    'exit "${TEST_APT_STATUS:-0}"\n',
        }.items():
            target = bindir / name
            target.write_text(contents)
            target.chmod(0o755)
        self.env.update(PATH=str(bindir) + os.pathsep + self.env['PATH'], TEST_MISSING='')

    def install(self, *args):
        return subprocess.run(['bash', str(self.source / 'install.sh'), *args], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def terminal_fixture(self, version):
        shutil.copy2(ROOT / 'install-terminal.sh', self.source / 'install-terminal.sh')
        for name in ('rustc', 'cargo', 'cargo-1.91'):
            tool = self.root / 'bin' / name
            tool.write_text(f'''#!/bin/bash
if [[ $1 == --version ]]; then echo "{name} {version}"; exit; fi
echo "{name} $*" >> "$HOME/cargo.log"
''')
            tool.chmod(0o755)
        self.env['TEST_MISSING'] = 'cargo-1.91 pkg-config libgstreamer1.0-dev libglib2.0-dev'

    def test_terminal_on_older_ubuntu_compiler(self):
        self.terminal_fixture('1.75.0')
        result = self.install('--with-terminal')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('pkg-config libglib2.0-dev libgstreamer1.0-dev cargo-1.91',
                      (self.home / 'apt.log').read_text())
        command = (self.home / 'cargo.log').read_text()
        self.assertTrue(command.startswith('cargo-1.91 build '))
        self.assertIn('--release --locked', command)
        self.assertEqual((self.home / '.local/bin/music').readlink(),
                         self.source / 'terminal/target/release/music')

    def test_reuse_recent_toolchain_and_preserve_other_commands(self):
        self.terminal_fixture('1.100.1')
        result = self.install('--with-terminal')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('cargo-1.91', (self.home / 'apt.log').read_text())
        self.assertTrue((self.home / 'cargo.log').read_text().startswith('cargo build '))
        link = self.home / '.local/bin/music'
        link.unlink()
        link.write_text('my command')
        self.assertNotEqual(self.install('--with-terminal').returncode, 0)
        self.assertEqual(link.read_text(), 'my command')

    def test_existing_runtime_needs_no_sudo(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / 'installed').exists())
        self.assertFalse((self.home / 'apt.log').exists())

    def test_only_missing_dependencies_are_installed(self):
        self.env['TEST_MISSING'] = 'python3-requests grilo-plugins-0.3'
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'apt.log').read_text().splitlines(),
                         ['apt-get update', 'apt-get install -y python3-requests grilo-plugins-0.3'])
        self.assertTrue((self.home / 'installed').exists())

    def test_failed_dependency_install_does_not_install_launcher(self):
        self.env.update(TEST_MISSING='python3-requests', TEST_APT_STATUS='9')
        self.assertEqual(self.install().returncode, 9)
        self.assertFalse((self.home / 'installed').exists())


class LauncherTests(InstallSandbox):
    def setUp(self):
        super().setUp()
        shutil.copy2(ROOT / 'run-local', self.source / 'run-local')
        (self.source / 'data').symlink_to(ROOT / 'data', target_is_directory=True)
        self.launcher = self.home / 'data/applications/org.gnome.Music.Mod.desktop'

    def install(self):
        result = subprocess.run(['/usr/bin/python3', str(self.source / 'run-local'), '--install'],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_optional_c_build_and_compiler_failure(self):
        (self.source / 'native').symlink_to(ROOT / 'native', target_is_directory=True)
        binary = self.source / '.local-build/music-core.so'
        audio = binary.with_name('music-audio.so')
        original_path = self.env['PATH']
        bindir = self.root / 'bin'
        bindir.mkdir()
        (bindir / 'cc').symlink_to('/usr/bin/false')
        self.env['PATH'] = str(bindir) + os.pathsep + original_path
        self.install()
        self.assertTrue(self.launcher.exists())
        self.assertFalse(binary.exists())
        self.assertFalse(audio.exists())
        if shutil.which('cc'):
            self.env['PATH'] = original_path
            subprocess.run(['/usr/bin/python3', str(self.source / 'run-local'),
                            '--build-only'], env=self.env, check=True, timeout=30)
            self.assertTrue(binary.is_file())
            previous = binary.read_bytes()
            have_audio_headers = shutil.which('pkg-config') and subprocess.run(
                ['pkg-config', '--exists', 'gstreamer-1.0', 'gio-2.0'],
                env=self.env, timeout=10).returncode == 0
            self.assertEqual(audio.is_file(), bool(have_audio_headers))
            if have_audio_headers:
                previous_audio = audio.read_bytes()
            self.env['PATH'] = str(bindir) + os.pathsep + original_path
            self.install()
            self.assertEqual(binary.read_bytes(), previous)
            if have_audio_headers:
                self.assertEqual(audio.read_bytes(), previous_audio)

    def test_migration_backs_up_launcher_and_preserves_identity(self):
        self.launcher.parent.mkdir(parents=True)
        original = '[Desktop Entry]\nType=Application\nName=Music\nExec=/old/run-local\n'
        self.launcher.write_text(original)
        self.install()
        backups = list((self.home / 'state').rglob('*.desktop'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), original)
        self.assertIn('StartupWMClass=org.gnome.Music.Mod', self.launcher.read_text())
        schema = (self.source / '.local-build/org.gnome.Music.gschema.xml').read_text()
        self.assertIn('path="/org/gnome/Music/Mod/"', schema)
        # GIO must parse a path containing spaces, %, quotes, $, ` and backslash.
        import gi
        gi.require_version('Gio', '2.0')
        from gi.repository import Gio
        desktop = Gio.DesktopAppInfo.new_from_filename(str(self.launcher))
        self.assertIsNotNone(desktop)
        self.assertEqual(desktop.get_executable(), '/usr/bin/python3')
        # Actually launch a harmless stand-in to check field-code expansion too.
        script = self.source / 'run-local'
        original_script = script.read_text()
        marker = self.home / 'launched'
        script.write_text(f'from pathlib import Path\nPath({str(marker)!r}).write_text("ok")\n')
        try:
            self.assertTrue(desktop.launch([], None))
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'GIO could not launch the quoted script path')
        finally:
            script.write_text(original_script)
        stamp = self.launcher.stat().st_mtime_ns
        self.install()
        self.assertEqual(self.launcher.stat().st_mtime_ns, stamp)
        self.assertEqual(len(list((self.home / 'state').rglob('*.desktop'))), 1)

    def test_repeated_install_repairs_removed_resources_and_launcher(self):
        self.install()
        self.launcher.unlink()
        resource = self.source / '.local-build/org.gnome.Music.gresource'
        resource.unlink()
        icon = self.home / 'data/icons/hicolor/scalable/apps/org.gnome.Music.svg'
        icon.unlink()
        self.install()
        self.assertTrue(self.launcher.is_file())
        self.assertTrue(resource.is_file())
        self.assertTrue(icon.is_file())


if __name__ == '__main__':
    unittest.main()
