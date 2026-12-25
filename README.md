# Referencia audiovisual de *El Quijote* (`PLSQJDQsnehkk`)

Página estática compatible con **GitHub Pages** y script en Python (sin dependencias externas) para indexar la lista de reproducción de YouTube [`PLSQJDQsnehkk`](https://www.youtube.com/playlist?list=PLSQJDQsnehkk) (*La edición del Quijote propuesta por Jesús G. Maestro*) y asignar automáticamente cada vídeo al prólogo o capítulo correspondiente de **El Quijote I (1605)** y **El Quijote II (1615)**.

Los capítulos que todavía no tienen vídeo en la lista aparecen marcados como **Próximamente** y se irán completando automáticamente conforme se vuelva a ejecutar la sincronización.

## Estructura del proyecto

- `index.html`, `styles.css`, `app.js`, `.nojekyll` — Web estática lista para GitHub Pages (también funciona abriendo `index.html` directamente en el navegador).
- `scripts/sync_playlist.py` — Descarga la lista de reproducción, extrae metadatos y transcripciones de YouTube, clasifica los vídeos (desde transcripción y/o preguntando a la API de Gemini) y regenera `data/catalog.json` y `data/catalog.js`.
- `data/quijote_structure.json` — Estructura completa de *El Quijote* I (Prólogo + 52 capítulos) y II (Prólogo + 74 capítulos) con sus epígrafes originales de Cervantes.
- `data/overrides.json` — Anulaciones manuales opcionales por `video_id`.
- `data/catalog.json` y `data/catalog.js` — Catálogo generado que consume la web.
- `.github/workflows/sync-playlist.yml` — Workflow opcional de GitHub Actions para actualizar la lista semanalmente o bajo demanda.

## Actualizar la referencia

Requiere únicamente **Python 3.10+** (biblioteca estándar, no hace falta `pip install`).

### 1. Desde la transcripción (sin API key)

```bash
python3 scripts/sync_playlist.py
```

El script descarga los vídeos nuevos de `PLSQJDQsnehkk`, obtiene sus subtítulos/transcripciones en español y detecta a qué prólogo o capítulo pertenecen.

### 2. Con apoyo de la API de Gemini (transcripción o análisis directo del vídeo)

Si un vídeo nuevo no tiene transcripción o no menciona explícitamente el capítulo de forma reconocible por reglas, puedes activar Gemini con tu clave `GEMINI_API_KEY`:

```bash
# Modo recomendado: usa Gemini como respaldo si el parser local no asigna capítulo o falta transcripción
GEMINI_API_KEY="tu_clave" python3 scripts/sync_playlist.py --gemini fallback

# Consultar a Gemini para todos los vídeos (usando transcripción o URL)
GEMINI_API_KEY="tu_clave" python3 scripts/sync_playlist.py --gemini all

# Enviar directamente la URL del vídeo de YouTube a Gemini (análisis multimodal)
GEMINI_API_KEY="tu_clave" python3 scripts/sync_playlist.py --gemini video
```

Las respuestas de Gemini se guardan en `data/gemini_cache.json` para no repetir llamadas sobre vídeos ya procesados. Puedes cambiar el modelo con `--gemini-model` (por defecto `gemini-helium`, o cualquier otro ID actual de la API de Gemini como `gemini-4-neon`, `gemini-4-carbon` o `gemini-3.8-flash`).

### 3. Correcciones manuales (`data/overrides.json`)

Si quieres fijar o corregir manualmente la asignación de un vídeo concreto, añade su `video_id` en `data/overrides.json`:

```json
{
  "VIDEO_ID": {
    "assigned": true,
    "entry_key": "I-7",
    "part": 1,
    "kind": "capitulo",
    "chapter": 7,
    "video_type": "analisis",
    "evidence_source": "manual",
    "evidence": "Comentarios sobre el capítulo VII de la primera parte."
  }
}
```

## Publicar en GitHub Pages (`gh-pages`)

1. Crea un repositorio en GitHub y sube estos archivos a la rama `main` (o `gh-pages`).
2. En **Settings → Pages → Build and deployment**:
   - **Source**: *Deploy from a branch*
   - **Branch**: `main` (o `gh-pages`), carpeta `/ (root)`
3. Guarda y en unos instantes la página estará publicada.
4. *(Opcional)* Si activas `.github/workflows/sync-playlist.yml`, puedes configurar el secreto `GEMINI_API_KEY` en **Settings → Secrets and variables → Actions** para que las actualizaciones automáticas también consulten a Gemini cuando sea necesario.
