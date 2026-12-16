# OpenFill for PhotoCraft
# SPDX-License-Identifier: Apache-2.0
"""Verify the app mark and launch assets without opening a window or starting a model."""

import base64
import secrets
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]
from openfill_photocraft import bar, ui, web  # noqa: E402


class AppIconTests(unittest.TestCase):
    def test_header_dialog_and_window_sizes(self):
        for size in (16, 18, 32, 64, 256):
            icon = ui.app_icon_image(size)
            self.assertEqual(icon.size, (size, size))
            self.assertEqual(icon.mode, "RGBA")
            self.assertEqual(icon.getpixel((0, 0))[3], 0)
            self.assertGreater(icon.getpixel((size // 3, 2 * size // 3))[3], 220)
        self.assertEqual(bar.icon_image().tobytes(), ui.app_icon_image(64).tobytes())

    def test_joey_colors(self):
        with Image.open(web.STATIC / "joey.png") as mark:
            self.assertEqual(mark.size, (256, 256))
            self.assertEqual(mark.getpixel((80, 170)), (1, 206, 191, 255))
            self.assertEqual(mark.getpixel((202, 47)), (213, 95, 16, 255))
            self.assertEqual(mark.getpixel((129, 195)), (248, 238, 223, 255))
            self.assertEqual(mark.getpixel((189, 157))[3], 0)

    def test_desktop_icons(self):
        with Image.open(web.STATIC / "joey.ico") as ico:
            for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
                self.assertIn((size, size), ico.ico.sizes())
                image = ico.ico.getimage((size, size))
                self.assertEqual(image.getpixel((0, 0))[3], 0)
                self.assertGreater(image.getpixel((size // 3, 2 * size // 3))[3], 220)
            self.assertEqual(ico.tobytes(), ui.app_icon_image(256).tobytes())
        with Image.open(web.STATIC / "joey.icns") as mac:
            self.assertEqual(mac.size, (1024, 1024))
            self.assertEqual(mac.getpixel((320, 680)), (1, 206, 191, 255))

    def test_browser_header_and_favicon(self):
        server, url = web.serve(SimpleNamespace(key=secrets.token_hex(20)))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = build_opener(ProxyHandler({}))
        with self.assertRaises(HTTPError) as error:
            client.open(url.partition("?")[0], timeout=5)
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with client.open(url, timeout=5) as response:
            html = response.read()
        data = b"data:image/png;base64," + base64.b64encode((web.STATIC / "joey.png").read_bytes())
        self.assertIn(b'href="' + data + b'"', html)
        self.assertIn(b'src="' + data + b'"', html)
        self.assertNotIn(b"__JOEY_PNG__", html)


if __name__ == "__main__":
    unittest.main()
