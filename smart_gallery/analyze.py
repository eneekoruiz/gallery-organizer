"""Análisis programable de Smart Gallery: solo lectura, informe JSON.

Pensado para la delegación mensual `gallery:review` de la Helen local:
el agente del PC ejecuta esto (CLI o endpoint) y devuelve el informe.
El informe cumple el esquema estricto de tu Helen: sin rutas absolutas,
sin URLs y sin campos extra; referencias con hash y ruta relativa.

Qué hace: inventario (fotos/vídeos/capturas/bytes), fotos nuevas desde
una fecha (watermark), clasificación por carpeta de primer nivel,
duplicadas exactas por SHA-256, ráfagas por fecha + dHash perceptivo
(mismo algoritmo 9x8 que `app.utils.files.calculate_dhash`, reimplementado
con PIL para no importar `app.globals` ni OpenCV) y propuestas de limpieza.

Qué NO hace: no borra, no mueve y no clasifica personas. Las correcciones
y dudosas de persona/carpeta las aporta la capa de agrupación facial;
aquí `corrections` y `doubtful` salen vacíos y las nuevas cuentan como
sin clasificar, para no inventar confianza.
"""
from __future__ import annotations

import hashlib
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
BURST_MAX_SECONDS = 10
BURST_MAX_HAMMING = 5
EXAMPLES_CAP = 20


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dhash(path: Path):
    """dHash 9x8 (64 bits) como el de app.utils.files, con PIL."""
    try:
        from PIL import Image, ImageOps
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener(thumbnails=False)
        except Exception:
            pass
        with Image.open(path) as image:
            gray = ImageOps.exif_transpose(image).convert("L").resize((9, 8))
            pixels = list(gray.getdata())
        bits = 0
        for row in range(8):
            for col in range(8):
                bits = (bits << 1) | (1 if pixels[row * 9 + col] > pixels[row * 9 + col + 1] else 0)
        return bits
    except Exception:
        return None


def _taken_at(path: Path) -> datetime:
    """Fecha EXIF DateTimeOriginal si existe; si no, mtime."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            exif = image.getexif()
            raw = None
            if exif:
                ifd = exif.get_ifd(0x8769) if hasattr(exif, "get_ifd") else {}
                raw = (ifd or {}).get(36867) or exif.get(36867) or exif.get(306)
            if raw:
                return datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S").replace(
                    tzinfo=timezone.utc)
    except Exception:
        pass
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def _is_screenshot(path: Path) -> bool:
    name = path.name.lower()
    return "screenshot" in name or "captura" in name or name.startswith("img_") and path.suffix.lower() == ".png"


POWER_PROFILES = {
    # Perfil según presencia (PC siempre activo, configurado con Antigravity):
    # fuera de casa plena potencia; en casa silencioso; de noche el más
    # silencioso, difiriendo lo pesado (dHash/ráfagas) a otra pasada.
    "plena": {"workers": None, "bursts": True},
    "silencioso": {"workers": 2, "bursts": True},
    "noche": {"workers": 1, "bursts": False},
}


def analyze(root, since: str | None = None, profile: str | None = None,
            cache_path=None) -> dict:
    # EXPERIMENTO caché incremental (opt-in): con cache_path o la variable
    # SMART_GALLERY_ANALYZE_CACHE, SHA-256/dHash/EXIF de fotos sin cambios
    # (misma ruta relativa, tamaño y mtime_ns) se reutilizan sin abrir el
    # archivo. Sin caché, comportamiento idéntico al anterior y el esquema
    # del informe no cambia en ningún caso (sin campos extra).
    cache = None
    cache_path = cache_path or os.getenv("SMART_GALLERY_ANALYZE_CACHE")
    if cache_path:
        from smart_gallery.incremental_cache import IncrementalCache
        cache = IncrementalCache(cache_path)
    profile = (profile or os.getenv("SMART_GALLERY_POWER_PROFILE", "silencioso")).lower()
    if profile not in POWER_PROFILES:
        raise ValueError(f"Perfil de potencia desconocido: {profile}")
    power = POWER_PROFILES[profile]
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"No existe la carpeta a analizar: {root.name}")
    since_dt = None
    if since:
        since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=timezone.utc)

    photos, videos, screenshots, total_bytes = 0, 0, 0, 0
    classifications = Counter()
    new_count = 0
    by_hash = defaultdict(list)
    burst_candidates = []  # (taken_at, dhash, ref, bytes)
    jobs = []  # (path, rel, size, taken) para hash/dHash con concurrencia del perfil

    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = Path(dirpath) / name
            ext = path.suffix.lower()
            if ext not in PHOTO_EXTS and ext not in VIDEO_EXTS:
                continue
            try:
                stat = path.stat()
                size = stat.st_size
            except OSError:
                continue
            rel = path.relative_to(root).as_posix()
            total_bytes += size
            if ext in VIDEO_EXTS:
                videos += 1
                continue
            photos += 1
            if _is_screenshot(path):
                screenshots += 1
            top = rel.split("/")[0] if "/" in rel else "(raíz)"
            classifications[top] += 1
            entry = cache.get(rel, size, stat.st_mtime_ns) if cache else None
            if entry is not None and entry.taken_at:
                taken = datetime.fromisoformat(entry.taken_at)
            else:
                taken = _taken_at(path)
            if since_dt and taken >= since_dt:
                new_count += 1
            jobs.append((path, rel, size, taken, stat.st_mtime_ns, entry))

    def _hash_job(job):
        path, rel, size, taken, mtime_ns, entry = job
        digest = entry.sha256 if entry is not None and entry.sha256 else _sha256(path)
        ref = {"hash": digest[:16], "relativePath": rel, "bytes": size}
        if not power["bursts"]:
            dhash = None
        elif entry is not None and entry.dhash is not None:
            dhash = entry.dhash
        else:
            dhash = _dhash(path)
        if cache is not None:
            # put fusiona sin borrar campos conocidos (p. ej. el dHash en
            # perfil noche, que no lo calcula).
            cache.put(rel, size, mtime_ns, sha256=digest, dhash=dhash,
                      taken_at=taken.isoformat())
        return digest, ref, taken, dhash, size

    workers = power["workers"] or min(8, (os.cpu_count() or 2))
    if workers > 1 and len(jobs) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_hash_job, jobs))
    else:
        results = [_hash_job(job) for job in jobs]
    if cache is not None:
        cache.prune(job[1] for job in jobs)
        cache.save()  # si falla, el informe sale igual: caché es optimización
    for digest, ref, taken, dhash, size in results:
        by_hash[digest].append(ref)
        if dhash is not None:
            burst_candidates.append((taken, dhash, ref, size))

    dup_groups = [refs for refs in by_hash.values() if len(refs) > 1]
    dup_files = sum(len(refs) for refs in dup_groups)
    dup_recoverable = sum(sum(r["bytes"] for r in refs[1:]) for refs in dup_groups)
    dup_examples = [refs[0] for refs in dup_groups[:EXAMPLES_CAP]]

    # Ráfagas: fotos seguidas en el tiempo (<=10 s) y parecidas (dHash).
    burst_candidates.sort(key=lambda item: item[0])
    burst_groups, current = [], []
    for item in burst_candidates:
        if current:
            prev = current[-1]
            gap = (item[0] - prev[0]).total_seconds()
            hamming = bin(item[1] ^ prev[1]).count("1")
            if gap <= BURST_MAX_SECONDS and hamming <= BURST_MAX_HAMMING:
                current.append(item)
                continue
            if len(current) > 1:
                burst_groups.append(current)
            current = [item]
        else:
            current = [item]
    if len(current) > 1:
        burst_groups.append(current)
    burst_photos = sum(len(group) for group in burst_groups)
    burst_recoverable = sum(sum(i[3] for i in group[1:]) for group in burst_groups)
    burst_examples = [group[0][2] for group in burst_groups[:EXAMPLES_CAP]]

    proposals = []
    if dup_groups:
        proposals.append({
            "kind": "duplicadas",
            "title": "Borrar duplicadas exactas (SHA-256)",
            "detail": "Propuesta: ningún endpoint borra; requiere OK de Eneko.",
            "files": dup_files - len(dup_groups),
            "recoverableBytes": dup_recoverable,
            "sampleRefs": dup_examples[:5],
            "requiresApproval": True,
        })
    if burst_groups:
        proposals.append({
            "kind": "rafagas",
            "title": "Revisar ráfagas y quedarse la mejor de cada una",
            "detail": "Ráfagas derivadas de fecha + dHash; requiere OK de Eneko.",
            "files": burst_photos - len(burst_groups),
            "recoverableBytes": burst_recoverable,
            "sampleRefs": burst_examples[:5],
            "requiresApproval": True,
        })

    return {
        "summary": (
            f"Análisis Smart Gallery: {photos} fotos, {videos} vídeos, "
            f"{len(dup_groups)} grupos de duplicadas exactas y "
            f"{len(burst_groups)} ráfagas. Nada borrado ni movido."
            + (" Ráfagas diferidas por perfil noche." if not power["bursts"] else "")
        ),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "newPhotos": {
            "count": new_count,
            **({"since": since} if since else {}),
            "classified": 0,
            "unclassified": new_count,
        },
        "classifications": [
            {"label": label, "count": count}
            for label, count in classifications.most_common()
        ],
        "totals": {
            "photos": photos,
            "videos": videos,
            "screenshots": screenshots,
            "totalBytes": total_bytes,
        },
        "duplicates": {
            "groups": len(dup_groups),
            "files": dup_files,
            "recoverableBytes": dup_recoverable,
            "examples": dup_examples,
        },
        "bursts": {
            "groups": len(burst_groups),
            "photos": burst_photos,
            "recoverableBytes": burst_recoverable,
            "examples": burst_examples,
        },
        "recoverableBytes": dup_recoverable + burst_recoverable,
        "corrections": [],
        "correctionsTotal": 0,
        "doubtful": [],
        "doubtfulTotal": 0,
        "proposals": proposals,
    }
