# Referencia audiovisual de *El Quijote*

Página estática compatible con **GitHub Pages** y scripts de sincronización para indexar la lista de reproducción de YouTube [**La edición del Quijote propuesta por Jesús G. Maestro**](https://www.youtube.com/playlist?list=PLSQJDQsnehkk) y asignar automáticamente cada vídeo al prólogo o capítulo correspondiente de **El Quijote I (1605)** y **El Quijote II (1615)**.

Los capítulos que todavía no tienen vídeo en la lista aparecen marcados como **Próximamente** y se irán completando automáticamente conforme se vuelva a ejecutar la sincronización.

## Estructura del proyecto

- `index.html`, `styles.css`, `app.js`, `.nojekyll` — Web estática lista para GitHub Pages (también funciona abriendo `index.html` directamente en el navegador).
- `scripts/sync_playlist.py` — Descarga los vídeos nuevos de la lista *La edición del Quijote propuesta por Jesús G. Maestro*, obtiene metadatos y transcripciones (subtítulos de YouTube y/o transcripción local con el modelo ASR de T3 Code), clasifica los vídeos y regenera `data/catalog.json` y `data/catalog.js`.
- `scripts/transcribe_local.mjs` — Transcriptor local de audio con `transcribe-cpp` que detecta automáticamente el modelo ASR `.gguf` configurado en T3 Code (como **Cohere Transcribe 2** o **Parakeet Ultra**, ignorando modelos VAD).
- `data/quijote_structure.json` — Estructura completa de *El Quijote* I (Prólogo + 52 capítulos) y II (Prólogo + 74 capítulos) con sus epígrafes originales de Cervantes.
- `data/overrides.json` — Anulaciones manuales opcionales por `video_id`.
- `data/catalog.json` y `data/catalog.js` — Catálogo generado que consume la web.

## Actualizar la referencia

Requiere **Python 3.10+** (biblioteca estándar, sin `pip install`).

### 1. Sincronización estándar (transcripciones de YouTube + modelo ASR local si falta subtítulo)

```bash
python3 scripts/sync_playlist.py
```

El script solo descarga y procesa los vídeos nuevos de *La edición del Quijote propuesta por Jesús G. Maestro*:
- Si el vídeo tiene subtítulos en YouTube, los extrae directamente.
- Si el vídeo no tiene subtítulos y estás en una máquina con un modelo ASR `.gguf` en `~/.t3/userdata/speech/models/` (por ejemplo **Cohere Transcribe 2** o **Parakeet Ultra**), `ffmpeg` y `yt-dlp` (o `uvx`), descarga el audio temporalmente y lo transcribe en local automáticamente (`--local-transcribe auto`, activado por defecto).
- Si quieres forzar la transcripción local incluso en vídeos que ya tenían subtítulos automáticos de YouTube:

```bash
python3 scripts/sync_playlist.py --local-transcribe force --refresh
```

### 2. Apoyo opcional con la API de Gemini

Si deseas consultar también a la API de Gemini (`GEMINI_API_KEY`):

```bash
# Modo respaldo (solo vídeos largos sin asignación o sin transcripción)
GEMINI_API_KEY="tu_clave" python3 scripts/sync_playlist.py --gemini fallback

# Consultar a Gemini para todos los vídeos
GEMINI_API_KEY="tu_clave" python3 scripts/sync_playlist.py --gemini all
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

## Publicar en GitHub Pages

En **Settings → Pages → Build and deployment**:
- **Source**: *Deploy from a branch*
- **Branch**: `main`, carpeta `/ (root)`

Para actualizar la página cuando se añadan nuevos vídeos, ejecuta `python3 scripts/sync_playlist.py` en local y haz commit y push de los archivos actualizados en `data/`.
