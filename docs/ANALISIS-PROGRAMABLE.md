# Análisis programable de Smart Gallery

Solo lectura: no borra ni mueve nada. Informe JSON compatible con el
esquema estricto de la delegación `gallery:review` de la Helen local
(sin rutas absolutas ni URLs; hash + ruta relativa).

## Uso

```bash
python -m smart_gallery analyze --root "C:/ruta/fototeca" --since 2026-12-01 --json
# o endpoint, con la app corriendo:
curl -X POST http://127.0.0.1:8000/api/analyze -H 'Content-Type: application/json' \
  -d '{"root": "C:/ruta/fototeca", "since": "2026-12-01"}'
```

`root` también puede venir de `SMART_GALLERY_ANALYZE_ROOT`.

Con `--cache archivo.json` (o `SMART_GALLERY_ANALYZE_CACHE`), las fotos que no han cambiado
no se vuelven a abrir. El informe es el mismo. Guarda el archivo fuera de la fototeca:
lleva los nombres de las fotos y sus fechas.

## Qué devuelve

Inventario (fotos, vídeos, capturas, bytes), fotos nuevas desde `--since`
(watermark), clasificación por carpeta de primer nivel, duplicadas exactas
por SHA-256, ráfagas por fecha + dHash perceptivo y propuestas de limpieza
con `requiresApproval: true`. Correcciones y dudosas de persona/carpeta
salen vacías: las aporta la capa de agrupación facial, aquí no se inventa
confianza.

## Perfil de potencia según presencia

El PC queda siempre activo (configuración con Antigravity), pero el
análisis respeta el ruido: `--profile` o `SMART_GALLERY_POWER_PROFILE`.

- `plena` (fuera de casa): concurrencia hasta 8 hilos, todo el análisis.
- `silencioso` (en casa, por defecto): 2 hilos.
- `noche` (el más silencioso): 1 hilo y ráfagas diferidas a otra pasada.

No se asume que el PC esté siempre despierto: si está apagado, el encargo
espera en la cola de tu Helen y la vía Drive sigue siendo la principal.
