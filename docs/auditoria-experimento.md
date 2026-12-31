# Auditoría de experimento: caché incremental Python

> **Estado: EXPERIMENTO en rama abierta, sin fusionar. No es la versión
> final.** Rama `experimento/python-cache-incremental` sobre `main`
> (`fbbf601`). Autorizado por Eneko como experimento; Claude audita con
> exigencia y dictamina: **fusionar / seguir / archivar / borrar**.
> Nada de esto debe llegar a `main` sin ese veredicto y el sí de Eneko.

## Qué se ha hecho (una sola mejora)

`smart_gallery/analyze.py` recalculaba en cada pasada, por cada foto:
SHA-256 completo del archivo, dHash (abrir + decodificar con PIL) y fecha
EXIF (abrir otra vez). Sin caché ninguna. Para la delegación mensual
`gallery:review`, con una fototeca que apenas cambia, casi todo es trabajo
repetido.

Cambios (4 archivos de código/tests + este documento):

1. **`smart_gallery/incremental_cache.py`** (nuevo, solo stdlib): caché
   JSON versionada, clave = ruta **relativa**, huella = `size + mtime_ns`,
   valor = `sha256 + dhash + taken_at`. Guardado atómico
   (temporal + `os.replace`), poda de rutas desaparecidas, validación de
   entradas (hex de 64, dHash de 64 bits sin bool, fecha con zona),
   tolerante a corrupción/versión distinta/no escribible (degrada a
   «sin caché»), lock para el `ThreadPoolExecutor` de `analyze`.
2. **`smart_gallery/analyze.py`**: parámetro nuevo `cache_path=None`
   (o env `SMART_GALLERY_ANALYZE_CACHE`). **Opt-in**: sin caché, el
   comportamiento es el anterior. Con caché, una foto sin cambios no se
   abre: ni SHA, ni dHash, ni EXIF. El **esquema del informe no cambia**
   (sin campos extra: el esquema estricto de tu Helen queda intacto;
   por eso hits/misses no van en el JSON).
3. **`smart_gallery/__main__.py`**: flag `--cache <ruta>` en el CLI.
4. **`tests/test_incremental_cache.py`**: 6 tests de unidad de la caché
   + 4 de integración con `analyze()`.

Detalle que importa: el perfil `noche` no calcula dHash; el `put` fusiona
sin borrar campos conocidos de la misma huella, para no perder el dHash
cacheado por una pasada `plena`/`silencioso`. Si la huella cambia, no se
hereda nada.

## Valor medible (y qué NO se ha medido)

- **Medido por conteo, no por reloj** (test de integración): segunda
  pasada sin cambios ⇒ 0 llamadas a `_sha256`, 0 a `_dhash`, 0 a
  `_taken_at`; si cambia 1 foto de 4 ⇒ exactamente 1 re-hash. Es decir,
  el coste por pasada pasa de O(bytes totales + decodificaciones) a
  O(stat por archivo + JSON de caché).
- **Micro-benchmark sintético de la caché sola** (5.000 entradas, esta
  máquina): guardar 15 ms / 983 KiB, cargar 79 ms, 5.000 hits 22 ms.
  Cargar el JSON es el coste fijo nuevo: ~16 µs/foto. Frente a hashear
  fotos de MBs, favorable; con >50k fotos, valorar SQLite (ver riesgos).
- **NO medido**: tiempo real sobre la fototeca de Eneko (no accesible
  desde aquí) ni ahorro en la pasada mensual real. Sin esa cifra, el
  valor es «evita trabajo demostrablemente» pero no «ahorra X minutos».

## Tests: ejecutados y no ejecutados (honestidad)

- **Ejecutados aquí**: los 6 tests de unidad de `IncrementalCache`, en
  aislamiento (solo el módulo nuevo, sin importar código del repo):
  `Ran 6 tests … OK`.
- **NO ejecutados aquí**: los 4 tests de integración y el resto de la
  suite. Motivo: el clon local del repo falló una comprobación de riesgo
  de ejecución y no se ejecutó/importó código del repo en este entorno;
  la inspección fue lectura de texto vía conector GitHub. La integración
  se revisó como diff de texto sobre `main@fbbf601`.
- **Claude/Eneko deben ejecutar** antes de cualquier fusión:
  `python -m unittest tests.test_incremental_cache tests.test_analyze_programable -v`
  y la suite que suela correr. Si un test de integración falla, el
  experimento no se fusiona tal cual: se corrige en la rama o se archiva.

## Riesgos y preguntas para la auditoría exigente

1. **Colisión de huella**: mismo tamaño + mismo `mtime_ns` con contenido
   distinto ⇒ hash/EXIF obsoletos servidos como buenos. ¿Aceptable?
   Mitigaciones posibles: añadir `inode`/`ctime_ns` (en Windows `ctime`
   es creación, semántica distinta), o muestreo de bytes. Restaurar una
   copia con `mtime` preservado es el caso realista.
2. **Dónde vive la caché**: el experimento no decide ruta por defecto
   (opt-in explícito). ¿Junto a la fototeca (viaja con ella, pero ensucia
   la carpeta y puede sincronizarse a iCloud/Drive), en datos de la app,
   o por raíz analizada? Una caché compartida entre dos raíces distintas
   mezclaría rutas relativas iguales de fototecas distintas: **hoy eso es
   un uso incorrecto posible** si se pasa la misma ruta para dos raíces.
   ¿Guardar también un identificador de raíz (hash de la ruta absoluta,
   sin guardarla en claro) y invalidar si no coincide?
3. **Concurrencia entre procesos**: dos análisis a la vez sobre la misma
   caché ⇒ último `os.replace` gana; no corrompe, pero puede perder
   entradas. ¿Hace falta lock de archivo para el uso real (CLI mensual +
   endpoint)?
4. **Escala**: JSON entero en memoria y reescrito entero cada pasada
   (983 KiB / 5.000 fotos). ¿A partir de qué tamaño SQLite o JSONL?
5. **Privacidad**: la caché contiene rutas relativas + fechas EXIF de
   toda la fototeca. No va en el informe, pero es un archivo nuevo con
   metadatos: ¿debe ir en `.gitignore` / fuera de carpetas sincronizadas
   y documentarse?
6. **Miniaturas**: el encargo sugería caché de miniaturas/hashes/EXIF;
   aquí solo hashes/EXIF de `analyze`. Las miniaturas viven en otra capa
   (`app/utils/images.py`, servicios de galería) y no se han tocado:
   ¿merece un segundo experimento o esta capa ya tiene su caché?
7. **Endpoint `/api/analyze`**: no se ha conectado la caché al endpoint
   (solo CLI + parámetro). ¿Debe el endpoint usarla, y con qué ruta?
8. **Invalidación por algoritmo**: si cambia `_dhash` o `_taken_at`, la
   `CACHE_VERSION` debe subir a mano. ¿Atarlo a una constante junto al
   algoritmo para que no se olvide?

## Veredicto pedido y criterio de cierre

Claude dictamina una de: **fusionar** (tras tests verdes en entorno real
y decidir ruta/uso por defecto), **seguir** (qué falta exactamente),
**archivar** (valor insuficiente; rama cerrada con este documento como
registro) o **borrar** (riesgo > valor).

Criterio de cierre del experimento: veredicto escrito en la PR +,
si es fusionar, tests de integración y de `test_analyze_programable`
verdes ejecutados por quien fusiona, decisión explícita sobre los
riesgos 1, 2 y 5, y sí de Eneko. Si en dos revisiones mensuales nadie lo
ha dictaminado, se archiva: experimento sin veredicto no se queda abierto
indefinidamente.
