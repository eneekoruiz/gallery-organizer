# Agrupar caras: medirlo con las tuyas

En el PC donde está la galería, en la carpeta del proyecto:

```
python -m smart_gallery faces
```

Lee `sface_cache_v7.pkl` y compara el método de ahora con el nuevo usando las caras que ya has confirmado. **No cambia nada**: ni la caché, ni las fotos, ni los nombres. Solo enseña cifras, sin nombres.

- **Sin mezclar**: de cada grupo, cuánto es de una sola persona.
- **Juntas**: de cada persona, cuánto está en un mismo grupo y no repartido.

La mitad de las fotos ajusta los límites y la otra mitad, que no ha visto, mide. Hacen falta 60 caras de 5 personas; para que además se ajuste a ti, 200 de 10 en la primera mitad.

## Qué cambia el método nuevo (`smart_gallery/grouping.py`)

1. Une primero lo que más se parece, por la media de todo el grupo. Una cara a medio camino ya no encadena a dos personas.
2. Dos caras de la misma foto son dos personas, siempre.
3. Las borrosas no empiezan ni unen grupos: se colocan al final o se quedan solas.
4. Lo dudoso se pregunta, no se hace.

Todavía no lo usa la galería. Si las cifras con tus caras son mejores, se cambia.
