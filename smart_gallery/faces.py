"""Mide cómo agrupa las caras el método de ahora y el nuevo, con las que Eneko ya ha confirmado.

Solo lectura: abre la caché de caras y no escribe en ella, ni en la fototeca, ni en ningún otro sitio.
El informe son cifras: no saca nombres, rutas ni caras.

Una mitad de las fotos sirve para ajustar los límites y la otra, que no ha visto, para medir.
"""
from __future__ import annotations

import importlib.util
import pickle
import random
from pathlib import Path

import numpy as np

from smart_gallery.grouping import SFACE, bcubed, calibrate, group_faces, unit

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "sface_cache_v7.pkl"
HUMAN = "human_confirmed"
ENOUGH_FACES, ENOUGH_PEOPLE = 60, 5


class _Plain(pickle.Unpickler):
    """Un pickle puede ejecutar código: de este solo salen números y contenedores."""

    def find_class(self, module: str, name: str):
        if module.split(".")[0] == "numpy" and name in {"_reconstruct", "ndarray", "dtype", "scalar", "_frombuffer"}:
            return super().find_class(module, name)
        if module == "collections" and name in {"OrderedDict", "defaultdict"}:
            return super().find_class(module, name)
        if module == "builtins" and name in {"set", "frozenset", "list", "dict", "tuple"}:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"La caché trae algo que no son caras: {module}.{name}")


def confirmed(cache: Path = CACHE) -> tuple[np.ndarray, list[str], list[int]]:
    """Vectores, foto de cada uno y número de persona. Las identidades de varios a la vez no dicen quién es cada cara."""
    with Path(cache).open("rb") as handle:
        known = _Plain(handle).load()
    vectors, photos, people = [], [], []
    for number, (identity, record) in enumerate(known.items()):
        if isinstance(identity, (tuple, list)) and len(identity) > 1:
            continue
        if not isinstance(record, dict) or record.get("provenance") != HUMAN:
            continue
        for key, vector in (record.get("confirmed_samples") or {}).items():
            vector = np.asarray(vector, dtype=np.float32).ravel()
            if vector.size and np.isfinite(vector).all() and np.linalg.norm(vector) > 1e-6:
                vectors.append(vector)
                photos.append(str(key).rsplit(":", 1)[0])
                people.append(number)
    if vectors:
        size = max({len(one) for one in vectors}, key=[len(one) for one in vectors].count)
        keep = [i for i, one in enumerate(vectors) if len(one) == size]
        vectors, photos, people = ([many[i] for i in keep] for many in (vectors, photos, people))
    return (unit(np.array(vectors)) if vectors else np.empty((0, 128), np.float32)), photos, people


def _current():
    """El agrupador de ahora, sin importar el paquete `app`: al hacerlo arrancaría la aplicación entera."""
    spec = importlib.util.spec_from_file_location("clustering_actual", ROOT / "app" / "utils" / "clustering.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.cluster_faces_consensus_upcac


def _score(truth: list[int], labels) -> dict:
    labels = [int(one) for one in labels]
    # Con -1 dice que no sabe de quién es: cada una va por su cuenta.
    labels = [one if one >= 0 else -1 - i for i, one in enumerate(labels)]
    pure, whole = bcubed(truth, labels)
    return {"sin_mezclar": round(pure, 3), "juntas": round(whole, 3), "grupos": len(set(labels))}


def measure(cache: Path = CACHE, seed: int = 7, current=None) -> dict:
    x, photos, people = confirmed(cache)
    if len(people) < ENOUGH_FACES or len(set(people)) < ENOUGH_PEOPLE:
        raise ValueError(f"Hacen falta al menos {ENOUGH_FACES} caras confirmadas de {ENOUGH_PEOPLE} personas. Hay {len(people)} de {len(set(people))}.")
    # Por fotos y no por caras: dos caras de la misma foto en lados distintos harían trampa.
    order = sorted(set(photos))
    random.Random(seed).shuffle(order)
    first = set(order[: len(order) // 2])
    halves = [[i for i, photo in enumerate(photos) if (photo in first) is side] for side in (True, False)]
    pick = lambda rows: (x[rows], [photos[i] for i in rows], [people[i] for i in rows])  # noqa: E731
    learn, test = pick(halves[0]), pick(halves[1])
    limits = calibrate(*learn)
    faces, shots, truth = test
    return {
        "caras_confirmadas": len(people),
        "personas": len(set(people)),
        "medido_con": {"caras": len(truth), "personas": len(set(truth))},
        "actual": _score(truth, (current or _current())(faces, photo_ids=shots)),
        "nuevo": _score(truth, group_faces(faces, shots)),
        "nuevo_ajustado": _score(truth, group_faces(faces, shots, None, limits)),
        "ajuste": {"misma_persona": limits.same, "conocida": limits.known, "se_ajusto": limits != SFACE},
    }


def in_words(report: dict) -> str:
    percent = lambda value: f"{value * 100:.0f} %"  # noqa: E731
    lines = [
        f"{report['caras_confirmadas']} caras confirmadas de {report['personas']} personas. Medido con {report['medido_con']['caras']} que el ajuste no ha visto.",
        "",
        f"{'':22}{'sin mezclar':>12}{'juntas':>9}{'grupos':>9}",
    ]
    for key, name in (("actual", "Ahora"), ("nuevo", "Nuevo"), ("nuevo_ajustado", "Nuevo, ajustado a ti")):
        one = report[key]
        lines.append(f"{name:22}{percent(one['sin_mezclar']):>12}{percent(one['juntas']):>9}{one['grupos']:>9}")
    lines += [
        "",
        f"Lo ideal: 100 % y 100 %, con {report['medido_con']['personas']} grupos.",
        "Sin mezclar: en un grupo solo hay una persona. Juntas: las caras de una persona no están repartidas.",
    ]
    if not report["ajuste"]["se_ajusto"]:
        lines.append("Con tan pocas confirmadas no se ajusta: hacen falta 200 caras de 10 personas en la mitad de aprender.")
    lines.append("No se ha cambiado nada.")
    return "\n".join(lines)
