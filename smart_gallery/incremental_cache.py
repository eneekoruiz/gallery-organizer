"""Lo que ya se calculó de cada foto, para no volver a abrirla si no ha cambiado.

Guarda, por ruta relativa y junto al tamaño y la fecha de modificación, el SHA-256, el dHash
y la fecha EXIF. Si el tamaño o la fecha cambian, se vuelve a calcular. Lo único que se escapa
es un archivo cambiado que conserve las dos cosas; el análisis solo informa, no borra nada.

- Es opcional: sin ruta de caché, `analyze()` hace lo de siempre.
- Una caché rota, de otra versión o que no se puede escribir equivale a no tenerla.
- Cada carpeta analizada tiene su parte, identificada sin guardar su ruta.
"""
from __future__ import annotations

import hashlib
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

    def __init__(self, path, root=""):
        self.path = Path(path)
        self._root = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:16] if root else ""
        self._others: dict[str, dict] = {}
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
        roots = data.get("roots")
        if not isinstance(roots, dict):
            return
        self._others = {root: entries for root, entries in roots.items() if root != self._root}
        entries = roots.get(self._root)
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
            payload = {"version": CACHE_VERSION, "roots": {**self._others, self._root: self._entries}}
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
