"""Tests del experimento de caché incremental (smart_gallery).

Dos niveles:
1. Unidad: IncrementalCache sola (sin PIL ni analyze).
2. Integración: analyze() con caché produce el mismo informe que sin ella
   y en la segunda pasada no vuelve a abrir las fotos sin cambios
   (se cuentan las llamadas a _sha256/_dhash/_taken_at: valor medible,
   no dependiente del reloj).
"""
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from smart_gallery.incremental_cache import CACHE_VERSION, IncrementalCache

SHA = "a" * 64
TAKEN = "2026-01-02T03:04:05+00:00"


class TestIncrementalCacheUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "cache.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_and_fingerprint_miss(self):
        cache = IncrementalCache(self.path)
        self.assertIsNone(cache.get("Familia/a.jpg", 100, 111))
        cache.put("Familia/a.jpg", 100, 111, sha256=SHA, dhash=42,
                  taken_at=TAKEN)
        self.assertTrue(cache.save())
        again = IncrementalCache(self.path)
        entry = again.get("Familia/a.jpg", 100, 111)
        self.assertEqual((entry.sha256, entry.dhash, entry.taken_at),
                         (SHA, 42, TAKEN))
        # Cambia tamaño o mtime -> miss (nunca hash de otro contenido).
        self.assertIsNone(again.get("Familia/a.jpg", 101, 111))
        self.assertIsNone(again.get("Familia/a.jpg", 100, 112))
        self.assertEqual((again.hits, again.misses), (1, 2))

    def test_put_merges_without_losing_dhash(self):
        # Perfil noche: put sin dhash no borra el cacheado; huella nueva sí.
        cache = IncrementalCache(self.path)
        cache.put("a.jpg", 10, 1, sha256=SHA, dhash=7, taken_at=TAKEN)
        cache.put("a.jpg", 10, 1, sha256=SHA, dhash=None, taken_at=TAKEN)
        self.assertEqual(cache.get("a.jpg", 10, 1).dhash, 7)
        cache.put("a.jpg", 10, 2, sha256="b" * 64)
        entry = cache.get("a.jpg", 10, 2)
        self.assertEqual(entry.sha256, "b" * 64)
        self.assertIsNone(entry.dhash)

    def test_corrupt_or_wrong_version_degrades_to_empty(self):
        self.path.write_text("{esto no es json", encoding="utf-8")
        cache = IncrementalCache(self.path)
        self.assertEqual(len(cache), 0)
        self.path.write_text(json.dumps(
            {"version": CACHE_VERSION + 99, "roots": {"": {"a.jpg": {}}}}),
            encoding="utf-8")
        self.assertEqual(len(IncrementalCache(self.path)), 0)

    def test_invalid_entries_are_misses_not_crashes(self):
        self.path.write_text(json.dumps({"version": CACHE_VERSION, "roots": {"": {
            "mala.jpg": {"size": 1, "mtime_ns": 2, "sha256": "no-es-hex"},
            "naive.jpg": {"size": 1, "mtime_ns": 2,
                          "taken_at": "2026-01-02T03:04:05"},  # sin zona
            "bool.jpg": {"size": 1, "mtime_ns": 2, "dhash": True},
        }}}), encoding="utf-8")
        cache = IncrementalCache(self.path)
        self.assertEqual(len(cache), 3)
        for rel in ("mala.jpg", "naive.jpg", "bool.jpg"):
            self.assertIsNone(cache.get(rel, 1, 2), rel)

    def test_prune_and_atomic_save_no_tmp_left(self):
        cache = IncrementalCache(self.path)
        cache.put("queda.jpg", 1, 1, sha256=SHA)
        cache.put("se-fue.jpg", 1, 1, sha256=SHA)
        self.assertEqual(cache.prune(["queda.jpg"]), 1)
        self.assertTrue(cache.save())
        self.assertFalse(self.path.with_name("cache.json.tmp").exists())
        # Solo rutas relativas en disco, sin rutas absolutas.
        self.assertNotIn(self.tmp.name, self.path.read_text(encoding="utf-8"))

    def test_save_to_unwritable_path_returns_false(self):
        cache = IncrementalCache(Path(self.tmp.name) / "no" / "cache.json")
        cache.put("a.jpg", 1, 1, sha256=SHA)
        self.assertTrue(cache.save())  # crea el directorio padre
        blocker = Path(self.tmp.name) / "bloqueo"
        blocker.write_text("soy un archivo", encoding="utf-8")
        cache2 = IncrementalCache(blocker / "cache.json")
        cache2.put("a.jpg", 1, 1, sha256=SHA)
        self.assertFalse(cache2.save())  # degrada, no lanza


def _make_photo(path, color=(120, 40, 200), size=(120, 90)):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size)
    pixels = image.load()
    for x in range(size[0]):
        for y in range(size[1]):
            pixels[x, y] = (color[0] + x % 40, color[1] + y % 30, color[2])
    image.save(path)


class TestAnalyzeWithCache(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("PIL no instalado en este entorno")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "fotos"
        _make_photo(self.root / "Familia" / "a.jpg")
        _make_photo(self.root / "Familia" / "b.jpg", color=(121, 41, 200))
        (self.root / "Familia" / "copia.jpg").write_bytes(
            (self.root / "Familia" / "a.jpg").read_bytes())
        _make_photo(self.root / "Viajes" / "c.jpg", color=(10, 200, 60))
        self.cache_path = Path(self.tmp.name) / "cache.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _strip_volatile(self, report):
        report = dict(report)
        report.pop("generatedAt", None)
        return report

    def test_same_report_and_second_pass_opens_nothing(self):
        analyze_mod = importlib.import_module("smart_gallery.analyze")
        plain = analyze_mod.analyze(self.root, profile="plena")
        first = analyze_mod.analyze(self.root, profile="plena",
                                     cache_path=self.cache_path)
        self.assertEqual(self._strip_volatile(plain),
                         self._strip_volatile(first))
        # Segunda pasada: ninguna foto sin cambios se vuelve a abrir.
        with mock.patch.object(analyze_mod, "_sha256",
                               wraps=analyze_mod._sha256) as sha, \
             mock.patch.object(analyze_mod, "_dhash",
                               wraps=analyze_mod._dhash) as dha, \
             mock.patch.object(analyze_mod, "_taken_at",
                               wraps=analyze_mod._taken_at) as tak:
            second = analyze_mod.analyze(self.root, profile="plena",
                                          cache_path=self.cache_path)
        self.assertEqual((sha.call_count, dha.call_count, tak.call_count),
                         (0, 0, 0))
        self.assertEqual(self._strip_volatile(plain),
                         self._strip_volatile(second))

    def test_changed_photo_is_rehashed_others_are_not(self):
        analyze_mod = importlib.import_module("smart_gallery.analyze")
        analyze_mod.analyze(self.root, profile="plena",
                            cache_path=self.cache_path)
        _make_photo(self.root / "Viajes" / "c.jpg", color=(200, 10, 10),
                    size=(80, 60))  # cambia tamaño y mtime
        with mock.patch.object(analyze_mod, "_sha256",
                               wraps=analyze_mod._sha256) as sha:
            report = analyze_mod.analyze(self.root, profile="plena",
                                          cache_path=self.cache_path)
        self.assertEqual(sha.call_count, 1)
        self.assertEqual(report["totals"]["photos"], 4)

    def test_night_profile_keeps_cached_dhash(self):
        analyze_mod = importlib.import_module("smart_gallery.analyze")
        analyze_mod.analyze(self.root, profile="plena",
                            cache_path=self.cache_path)
        analyze_mod.analyze(self.root, profile="noche",
                            cache_path=self.cache_path)
        with mock.patch.object(analyze_mod, "_dhash",
                               wraps=analyze_mod._dhash) as dha:
            analyze_mod.analyze(self.root, profile="plena",
                                cache_path=self.cache_path)
        self.assertEqual(dha.call_count, 0)

    def test_deleted_photo_is_pruned(self):
        analyze_mod = importlib.import_module("smart_gallery.analyze")
        analyze_mod.analyze(self.root, profile="plena",
                            cache_path=self.cache_path)
        (self.root / "Viajes" / "c.jpg").unlink()
        analyze_mod.analyze(self.root, profile="plena",
                            cache_path=self.cache_path)
        data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        (entries,) = data["roots"].values()
        self.assertNotIn("Viajes/c.jpg", entries)
        self.assertEqual(len(entries), 3)

    def test_each_folder_keeps_its_own_part_and_the_file_does_not_tell_which(self):
        analyze_mod = importlib.import_module("smart_gallery.analyze")
        analyze_mod.analyze(self.root, profile="plena", cache_path=self.cache_path)
        analyze_mod.analyze(self.root / "Viajes", profile="plena", cache_path=self.cache_path)
        with mock.patch.object(analyze_mod, "_sha256", wraps=analyze_mod._sha256) as sha:
            analyze_mod.analyze(self.root, profile="plena", cache_path=self.cache_path)
        self.assertEqual(sha.call_count, 0)
        self.assertNotIn(self.root.name, self.cache_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
