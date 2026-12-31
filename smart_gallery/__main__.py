"""CLI: python -m smart_gallery analyze --root <carpeta> [--since ISO] --json"""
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
    analyze_cmd.add_argument("--cache", help="Ruta de la caché incremental "
                             "(experimento; o SMART_GALLERY_ANALYZE_CACHE). "
                             "Sin ella, análisis completo como siempre")
    analyze_cmd.add_argument("--json", action="store_true", help="Salida JSON (único formato)")
    args = parser.parse_args(argv)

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
