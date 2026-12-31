"""CLI de solo lectura.

python -m smart_gallery analyze --root <carpeta> [--since ISO] --json
python -m smart_gallery faces [--cache sface_cache_v7.pkl] [--json]
"""
import argparse
import json
import os
import sys

from smart_gallery.analyze import analyze


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="smart_gallery")
    sub = parser.add_subparsers(dest="command", required=True)
    analyze_cmd = sub.add_parser("analyze", help="Análisis de solo lectura, informe JSON")
    analyze_cmd.add_argument("--root", default=os.getenv("SMART_GALLERY_ANALYZE_ROOT"),
                             help="Carpeta de la fototeca (o SMART_GALLERY_ANALYZE_ROOT)")
    analyze_cmd.add_argument("--since", help="Fotos nuevas desde esta fecha ISO (watermark)")
    analyze_cmd.add_argument("--profile", choices=["plena", "silencioso", "noche"],
                             help="Potencia según presencia (o SMART_GALLERY_POWER_PROFILE)")
    analyze_cmd.add_argument("--cache", help="Archivo donde recordar lo ya calculado, para no volver a abrir "
                             "las fotos sin cambios (o SMART_GALLERY_ANALYZE_CACHE)")
    analyze_cmd.add_argument("--json", action="store_true", help="Salida JSON (único formato)")
    faces_cmd = sub.add_parser("faces", help="Mide cómo se agrupan tus caras confirmadas; no cambia nada")
    faces_cmd.add_argument("--cache", help="Caché de caras (por defecto, sface_cache_v7.pkl)")
    faces_cmd.add_argument("--json", action="store_true", help="Salida JSON")
    args = parser.parse_args(argv)

    if args.command == "faces":
        from smart_gallery.faces import CACHE, in_words, measure

        cache = args.cache or CACHE
        try:
            report = measure(cache)
        except FileNotFoundError:
            print("No encuentro la caché de caras. Pásala con --cache.", file=sys.stderr)
            return 2
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else in_words(report))
        return 0
    if args.command == "analyze":
        if not args.root:
            parser.error("analyze necesita --root o SMART_GALLERY_ANALYZE_ROOT")
        try:
            report = analyze(args.root, since=args.since, profile=args.profile,
                             cache_path=args.cache)
        except ValueError as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
