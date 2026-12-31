"""El agrupador nuevo y su medida, con caras inventadas."""
import io
import os
import pickle
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from smart_gallery.__main__ import main  # noqa: E402
from smart_gallery.faces import confirmed, measure  # noqa: E402
from smart_gallery.grouping import Limits, bcubed, group_faces, match_faces, unit  # noqa: E402


def album(people=14, each=40, noise=0.75, seed=3):
    """Caras de personas inventadas, tres por foto y nunca la misma dos veces."""
    rng = np.random.default_rng(seed)
    centers = unit(rng.normal(size=(people, 128)))
    faces, photos, truth = [], [], []
    for turn in range(each):
        order = rng.permutation(people)
        for place, who in enumerate(order):
            faces.append(centers[who] + noise * unit(rng.normal(size=(1, 128)))[0])
            photos.append(f"foto-{turn}-{place // 3}")
            truth.append(int(who))
    return unit(np.array(faces)), photos, truth


def cache(folder, **options):
    faces, photos, truth = album(**options)
    known = {}
    for i, who in enumerate(truth):
        record = known.setdefault(f"Persona {who}", {"provenance": "human_confirmed", "names": [], "confirmed_samples": {}})
        record["confirmed_samples"][f"{photos[i]}:{i},0,10,10"] = faces[i]
    # Lo que no confirmó él y lo que no dice quién es cada una no cuenta.
    known["Automática"] = {"provenance": "auto", "confirmed_samples": {"x:0,0,1,1": faces[0]}}
    known[("Una", "Otra")] = {"provenance": "human_confirmed", "confirmed_samples": {"y:0,0,1,1": faces[1]}}
    path = Path(folder) / "caras.pkl"
    path.write_bytes(pickle.dumps(known))
    return path


class Grouping(unittest.TestCase):
    def test_each_person_in_a_group(self):
        faces, photos, truth = album()
        pure, whole = bcubed(truth, group_faces(faces, photos).tolist())
        self.assertGreater(pure, 0.99)
        self.assertGreater(whole, 0.97)

    def test_two_faces_of_a_photo_are_two_people(self):
        twins = unit(np.array([[1.0, 0.02, 0], [1.0, -0.02, 0]]))
        self.assertEqual(len(set(group_faces(twins, ["a", "a"]).tolist())), 2)
        self.assertEqual(len(set(group_faces(twins, ["a", "b"]).tolist())), 1)

    def test_a_doubt_is_asked_and_nobody_is_twice_in_a_photo(self):
        looks = {"uno": np.array([[1.0, 0, 0]]), "otro": np.array([[0, 1.0, 0]])}
        sure, twice = match_faces(np.array([[1.0, 0.1, 0], [0.98, 0.15, 0]]), ["a", "a"], looks)
        self.assertEqual((sure.person, sure.ask), ("uno", False))
        self.assertNotEqual(twice.person, "uno")
        doubt = match_faces(np.array([[0.45, 0, 1.0]]), ["b"], looks, limits=Limits())[0]
        self.assertTrue(doubt.ask)

    def test_nothing_to_group(self):
        self.assertEqual(len(group_faces(np.empty((0, 128)), [])), 0)


class Measure(unittest.TestCase):
    def test_measures_with_faces_it_has_not_seen_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = cache(folder)
            before = path.read_bytes()
            report = measure(path)
            self.assertEqual((report["caras_confirmadas"], report["personas"]), (560, 14))
            self.assertGreater(report["nuevo_ajustado"]["juntas"], 0.97)
            self.assertGreater(report["nuevo_ajustado"]["sin_mezclar"], 0.99)
            self.assertTrue(report["ajuste"]["se_ajusto"])
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(os.listdir(folder), ["caras.pkl"])

            said = io.StringIO()
            with redirect_stdout(said):
                self.assertEqual(main(["faces", "--cache", str(path)]), 0)
            self.assertNotIn("Persona", said.getvalue(), "sin nombres")
            self.assertIn("No se ha cambiado nada.", said.getvalue())

    def test_few_faces_or_no_file_is_said(self):
        with tempfile.TemporaryDirectory() as folder:
            wrong = io.StringIO()
            with redirect_stderr(wrong):
                self.assertEqual(main(["faces", "--cache", str(cache(folder, people=3, each=5))]), 2)
                self.assertEqual(main(["faces", "--cache", str(Path(folder) / "nada.pkl")]), 2)
            self.assertIn("Hacen falta al menos", wrong.getvalue())
            self.assertIn("No encuentro", wrong.getvalue())

    def test_a_cache_with_code_inside_is_not_run(self):
        class Bad:
            def __reduce__(self):
                return (os.system, ("echo no",))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mala.pkl"
            path.write_bytes(pickle.dumps({"x": Bad()}))
            with self.assertRaises(pickle.UnpicklingError):
                confirmed(path)

    def test_it_does_not_start_the_app(self):
        with tempfile.TemporaryDirectory() as folder:
            code = f"import sys; from smart_gallery.faces import measure; measure({str(cache(folder))!r}); print('flask' in sys.modules, 'app' in sys.modules)"
            done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.stdout.strip(), "False False", done.stderr[-400:])


if __name__ == "__main__":
    unittest.main()
