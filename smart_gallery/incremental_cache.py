"""Caché incremental para el análisis programable (EXPERIMENTO).

Problema: `smart_gallery.analyze.analyze()` recalcula en cada pasada, para
cada foto, el SHA-256 completo, el dHash (abre y decodifica la imagen con
PIL) y la fecha EXIF (abre la imagen otra vez). En una fototeca grande que
apenas cambia entre pasadas mensuales, casi todo ese trabajo es repetido.

Esta caché guarda por ruta RELATIVA la huella (tamaño + mtime_ns) junto al
SHA-256, el dHash y la fecha EXIF ya calculados. Si la huella coincide, la
pasada siguiente reutiliza los valores sin abrir el archivo. Si el archivo
cambia (tamaño o mtime), la entrada se ignora y se recalcula: nunca se
sirve un hash de un contenido distinto salvo colisión de huella
(mismo tamaño y mismo mtime_ns con contenido distinto, ver riesgos en
`docs/auditoria-experimento.md`).

Diseño deliberadamente conservador:
- Solo biblioteca estándar; un único JSON versionado.
- Opt-in: sin ruta de caché, `analyze()` se comporta como antes.
- Tolerante a fallos: caché corrupta, de otra versión o no escribible
  degrada a "sin caché", nunca rompe el análisis.
- Guardado atómico (temporal + os.replace) y poda de rutas desaparecidas.
- Sin rutas absolutas: solo rutas relativas a la raíz analizada.
- Seguro entre hilos (analyze usa ThreadPoolExecutor en perfiles con
  workers > 1): get/put van bajo lock; el guardado es de un solo hilo.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

CACHE_VERSION = 1
_HEX = set("0123456789abcdef")


@dataclass(frozen=True)
class CacheEntry:
    sha256: str | None
    dhash: int | None
    taken_at: str | None  # ISO 8601 con zona, tal como lo produce analyze


def _valid_entry(raw) -> CacheEntry | None:
    """Valida una entrada leída de disco; cualquier duda -> None (miss)."""
    if not isinstance(raw, dict):
        return None
    sha = raw.get("sha256")
    if sha is not None and not (
        isinstance(sha, str) and len(sha) == 64 and set(sha) <= _HEX
    ):
        return None
    dhash = raw.get("dhash")
    if dhash is not None and not (
        isinstance(dhash, int) and not isinstance(dhash, bool)
        and 0 <= dhash < 2**64
    ):
        return None
    taken = raw.get("taken_at")
    if taken is not None:
        if not isinstance(taken, str):
            return None
        try:
            if datetime.fromisoformat(taken).tzinfo is None:
                return None  # analyze compara con fechas con zona
        except ValueError:
            return None
    if sha is None and dhash is None and taken is None:
        return None
    return CacheEntry(sha256=sha, dhash=dhash, taken_at=taken)


class IncrementalCache:
    """Caché huella -> (sha256, dhash, taken_at) persistida en JSON."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = {}
        self.hits = 0
        self.misses = 0
        self.loaded = False
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # no existe o corrupta: se empieza vacía
        if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
            return  # otra versión: no se interpreta, se regenera
        entries = data.get("entries")
        if isinstance(entries, dict):
            self._entries = {
                rel: raw for rel, raw in entries.items()
                if isinstance(rel, str) and isinstance(raw, dict)
            }
            self.loaded = True

    def get(self, rel: str, size: int, mtime_ns: int) -> CacheEntry | None:
        with self._lock:
            raw = self._entries.get(rel)
            entry = None
            if (
                raw is not None
                and raw.get("size") == size
                and raw.get("mtime_ns") == mtime_ns
            ):
                entry = _valid_entry(raw)
            if entry is None:
                self.misses += 1
            else:
                self.hits += 1
            return entry

    def put(self, rel: str, size: int, mtime_ns: int,
            sha256: str | None = None, dhash: int | None = None,
            taken_at: str | None = None) -> None:
        """Guarda/actualiza sin perder campos ya conocidos de la misma huella.

        Importante para el perfil noche: no calcula dHash, y un put con
        dhash=None no debe borrar el dHash cacheado por una pasada anterior.
        Si la huella cambió, los campos viejos no se heredan.
        """
        with self._lock:
            old = self._entries.get(rel)
            same = (
                old is not None
                and old.get("size") == size
                and old.get("mtime_ns") == mtime_ns
            )
            merged = dict(old) if same else {}
            merged.update({"size": size, "mtime_ns": mtime_ns})
            for key, value in (("sha256", sha256), ("dhash", dhash),
                               ("taken_at", taken_at)):
                if value is not None:
                    merged[key] = value
                elif not same:
                    merged.pop(key, None)
            self._entries[rel] = merged

    def prune(self, seen_rels) -> int:
        """Elimina entradas de archivos que ya no están. Devuelve cuántas."""
        seen = set(seen_rels)
        with self._lock:
            before = len(self._entries)
            self._entries = {r: e for r, e in self._entries.items()
                             if r in seen}
            return before - len(self._entries)

    def save(self) -> bool:
        """Guardado atómico. False si no se pudo (el análisis sigue igual)."""
        with self._lock:
            payload = {"version": CACHE_VERSION, "entries": self._entries}
            text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
