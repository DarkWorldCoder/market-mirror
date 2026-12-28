"""Test the dashboard's portable zlib/base64 UTF-8 download encoding."""
import base64
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ui


class DashboardPayloadTest(unittest.TestCase):
    def test_round_trip_and_wire_format(self):
        row = '42,"Cairo",yes,123.45\r\n'
        large_csv = "id,city,answer,amount\r\n" + row * 50000
        self.assertGreaterEqual(len(large_csv.encode("utf-8")), 1024 * 1024)
        for label, text in [("empty", ""), ("ascii", "name,value\r\nA,1\r\n"),
                            ("unicode", "नमस्ते، مرحبًا 🌍\n"), ("large csv", large_csv)]:
            with self.subTest(label=label):
                packed = ui.deflate_b64(text)
                self.assertRegex(packed, r"^[A-Za-z0-9+/]+={0,2}$")
                compressed = base64.b64decode(packed, validate=True)
                self.assertEqual(zlib.decompress(compressed), text.encode("utf-8"))
                self.assertEqual(ui.inflate_b64(packed), text)
                independent = base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")
                self.assertEqual(ui.inflate_b64(independent), text)
