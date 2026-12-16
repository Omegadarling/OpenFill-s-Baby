# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Installer icon tests. Stage only into temporary directories, without opening PhotoCraft."""

import contextlib
import io
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import install  # noqa: E402


class JoeyInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Joey install ")))
        self.home = self.root / "OpenFill app"
        self.static = self.home / "app/openfill_photocraft/static"
        # A tiny unpacked release exercises copy_app without relying on a system installation.
        source = self.root / "release"
        assets = source / "openfill_photocraft/static"
        assets.mkdir(parents=True)
        for ext in ("png", "icns", "ico"):
            (assets / f"joey.{ext}").write_bytes(ext.encode())
        (source / "openfill").mkdir()
        (source / "models").mkdir()
        for name in ("catalog.json", "comfy_setup.json"):
            (source / "models" / name).write_text("{}")
        self.enterContext(patch.object(install, "source_root", return_value=source))
        self.enterContext(patch("openfill_photocraft.__main__.find_photocraft", return_value=["PhotoCraft"]))
        self.enterContext(patch.object(sys, "path", sys.path.copy()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_windows_uses_installed_icon_for_start_and_desktop(self):
        links = [self.root / "Start/OpenFill.lnk", self.root / "Desktop/OpenFill.lnk"]
        with (
            patch.object(install, "windows_home", return_value=self.home),
            patch.object(install, "windows_shortcut_paths", return_value=links),
            patch.object(install, "make_shortcut") as shortcuts,
        ):
            self.assertEqual(install.install_windows(sys.executable), 0)
        icon = self.static / "joey.ico"
        self.assertEqual(icon.read_bytes(), b"ico")
        targets = {call.args[0]: call.args[-1] for call in shortcuts.call_args_list}
        for link in links:
            self.assertEqual(targets[link], f"{icon},0")

    def test_linux_only_separate_entry_uses_joey(self):
        original = self.root / "photocraft.desktop"
        original.write_text(
            "[Desktop Entry]\nName=PhotoCraft\nIcon=PhotoCraft\nIcon[ja]=PhotoCraftJP\nExec=photocraft %F\n"
        )
        with (
            patch.object(install, "data_home", return_value=self.root),
            patch.object(install, "share_dir", return_value=self.home),
            patch.object(install, "desktop_sources", return_value=[original]),
            patch.object(install, "refresh_menus"),
        ):
            install.copy_app(self.home / "app")
            cmd = self.root / "openfill-photocraft"
            default = install.install_entry(cmd, None, False).read_text(encoding="utf-8")
            separate = install.install_entry(cmd, None, True).read_text(encoding="utf-8")
        self.assertIn("Icon=PhotoCraft\nIcon[ja]=PhotoCraftJP", default)
        self.assertNotIn("joey", default)
        self.assertEqual((self.static / "joey.png").read_bytes(), b"png")
        icons = [line for line in separate.splitlines() if line.startswith("Icon")]
        self.assertEqual(icons, [f"Icon={self.static / 'joey.png'}"])

    def test_mac_script_bundle_includes_its_own_resource(self):
        bundle = self.root / "OpenFill.app"
        with (
            patch.object(install, "mac_home", return_value=self.home),
            patch.object(install, "mac_app", return_value=bundle),
        ):
            self.assertEqual(install.install_mac(sys.executable), 0)
            uninstaller = install.mac_uninstall_app()
        contents = bundle / "Contents"
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleIconFile"], "joey.icns")
        self.assertEqual((contents / "Resources/joey.icns").read_bytes(), b"icns")
        remove = plistlib.loads((uninstaller / "Contents/Info.plist").read_bytes())
        self.assertNotIn("CFBundleIconFile", remove)

    def test_mac_native_upgrade_preserves_signed_resources(self):
        bundle = self.root / "OpenFill.app"
        contents = bundle / "Contents"
        binary = contents / "MacOS/openfill-photocraft"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(bytes.fromhex("cffaedfe"))
        info = plistlib.dumps({"CFBundleIdentifier": install.MAC_BUNDLE_ID, "CFBundleIconFile": "signed.icns"})
        (contents / "Info.plist").write_bytes(info)
        with (
            patch.object(install, "mac_home", return_value=self.home),
            patch.object(install, "mac_app", return_value=bundle),
        ):
            self.assertEqual(install.install_mac(sys.executable), 0)
        self.assertEqual((contents / "Info.plist").read_bytes(), info)
        self.assertFalse((contents / "Resources/joey.icns").exists())


if __name__ == "__main__":
    unittest.main()
