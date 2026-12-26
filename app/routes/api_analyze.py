"""Endpoint /api/analyze: análisis programable de solo lectura.

Devuelve el mismo informe JSON que `python -m smart_gallery analyze --json`,
compatible con el esquema estricto de la delegación `gallery:review`
(sin rutas absolutas ni URLs). No borra ni mueve nada.
"""
import os

from flask import Blueprint, jsonify, request

from smart_gallery.analyze import analyze

api_analyze_bp = Blueprint("api_analyze", __name__)


@api_analyze_bp.route("/analyze", methods=["POST"])
def api_analyze_route():
    payload = request.get_json(silent=True) or {}
    root = payload.get("root") or os.getenv("SMART_GALLERY_ANALYZE_ROOT")
    if not root:
        return jsonify({"error": "Falta root (o SMART_GALLERY_ANALYZE_ROOT)"}), 400
    try:
        report = analyze(root, since=payload.get("since"), profile=payload.get("profile"))
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify(report)
