import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from smart_gallery.analyze import analyze
from smart_gallery.__main__ import main


def make_photo(path, color=(120, 40, 200), size=(120, 90)):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size)
    pixels = image.load()
    for x in range(size[0]):
        for y in range(size[1]):
            pixels[x, y] = (color[0] + x % 40, color[1] + y % 30, color[2])
    image.save(path)


class TestAnalyzeProgramable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_photo(self.root / "Familia" / "a.jpg")
        make_photo(self.root / "Familia" / "b.jpg", color=(121, 41, 200))  # ráfaga parecida, mismo momento
        (self.root / "Familia" / "copia.jpg").write_bytes(
            (self.root / "Familia" / "a.jpg").read_bytes())  # duplicada exacta
        make_photo(self.root / "Viajes" / "c.jpg", color=(10, 200, 60))
        (self.root / "clip.mp4").write_bytes(b"\x00" * 2048)

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_schema_and_counts(self):
        report = analyze(self.root)
        self.assertEqual(report["totals"]["photos"], 4)
        self.assertEqual(report["totals"]["videos"], 1)
        self.assertEqual(report["duplicates"]["groups"], 1)
        self.assertEqual(report["duplicates"]["files"], 2)
        self.assertGreater(report["duplicates"]["recoverableBytes"], 0)
        self.assertEqual(report["corrections"], [])
        self.assertTrue(all(p["requiresApproval"] for p in report["proposals"]))
        labels = {c["label"]: c["count"] for c in report["classifications"]}
        self.assertEqual(labels, {"Familia": 3, "Viajes": 1})
        # Sin rutas absolutas ni URLs en todo el informe.
        blob = json.dumps(report)
        self.assertNotIn(str(self.root), blob)
        self.assertNotIn("http://", blob)
        self.assertNotIn("https://", blob)

    def test_bursts_and_night_profile_defers(self):
        report = analyze(self.root, profile="plena")
        self.assertGreaterEqual(report["bursts"]["groups"], 1)
        night = analyze(self.root, profile="noche")
        self.assertEqual(night["bursts"]["groups"], 0)
        self.assertIn("diferidas", night["summary"])
        with self.assertRaises(ValueError):
            analyze(self.root, profile="turbo")

    def test_since_watermark(self):
        report = analyze(self.root, since="2999-01-01")
        self.assertEqual(report["newPhotos"]["count"], 0)
        report = analyze(self.root, since="2000-01-01")
        self.assertEqual(report["newPhotos"]["count"], 4)
        self.assertEqual(report["newPhotos"]["unclassified"], 4)

    def test_cli_json(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["analyze", "--root", str(self.root), "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["totals"]["photos"], 4)

    def test_endpoint(self):
        os.environ["SMART_GALLERY_BACKGROUND_TASKS"] = "0"
        try:
            from flask import Flask
            from app.routes.api_analyze import api_analyze_bp
        except ModuleNotFoundError:
            self.skipTest("Flask no instalado en este entorno")
        flask_app = Flask(__name__)
        flask_app.register_blueprint(api_analyze_bp, url_prefix="/api")
        client = flask_app.test_client()
        response = client.post("/api/analyze", json={"root": str(self.root)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["totals"]["photos"], 4)
        self.assertEqual(client.post("/api/analyze", json={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
