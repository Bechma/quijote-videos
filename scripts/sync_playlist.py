#!/usr/bin/env python3
"""
Sincroniza la lista de reproducción de YouTube «La edición del Quijote propuesta
por Jesús G. Maestro», obtiene metadatos y transcripciones (subtítulos de YouTube,
transcripción local con el modelo ASR de T3 Code y/o consulta opcional a la API de
Gemini) y clasifica cada vídeo en el prólogo o capítulo correspondiente de
El Quijote I (1605) y II (1615).

Genera:
  - data/playlist_raw.json   (caché de vídeos, descripciones y transcripciones)
  - data/catalog.json        (catálogo estructurado para web y herramientas)
  - data/catalog.js          (copia JS para abrir index.html sin servidor / gh-pages)

Solo usa la biblioteca estándar de Python 3 (sin dependencias externas).
"""

from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
STRUCTURE_PATH = DATA_DIR / "quijote_structure.json"
RAW_CACHE_PATH = DATA_DIR / "playlist_raw.json"
GEMINI_CACHE_PATH = DATA_DIR / "gemini_cache.json"
OVERRIDES_PATH = DATA_DIR / "overrides.json"
CATALOG_JSON_PATH = DATA_DIR / "catalog.json"
CATALOG_JS_PATH = DATA_DIR / "catalog.js"
LOCAL_TRANSCRIBER_SCRIPT = ROOT_DIR / "scripts" / "transcribe_local.mjs"

DEFAULT_PLAYLIST_ID = "PLSQJDQsnehkk"
DEFAULT_PLAYLIST_NAME = "La edición del Quijote propuesta por Jesús G. Maestro"
DEFAULT_GEMINI_MODEL = "gemini-helium"

WEB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9",
    "Cookie": "SOCS=CAI",
}

BOILERPLATE_MARKERS = [
    "► ¡SUSCRÍBETE",
    "Suscríbete al canal:",
    "PALABRAS CLAVE",
    "Crítica de la razón literaria:",
    "Disponible en Amazon:",
]

ROMAN_MAP = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}

SPANISH_ORDINALS: dict[str, int] = {
    "primero": 1, "primer": 1, "uno": 1,
    "segundo": 2, "dos": 2,
    "tercero": 3, "tercer": 3, "tres": 3,
    "cuarto": 4, "cuatro": 4,
    "quinto": 5, "cinco": 5,
    "sexto": 6, "seis": 6,
    "séptimo": 7, "septimo": 7, "siete": 7,
    "octavo": 8, "ocho": 8,
    "noveno": 9, "nueve": 9,
    "décimo": 10, "decimo": 10, "diez": 10,
    "undécimo": 11, "undecimo": 11, "once": 11,
    "duodécimo": 12, "duodecimo": 12, "doce": 12,
    "decimotercero": 13, "decimotercer": 13, "trece": 13,
    "decimocuarto": 14, "catorce": 14,
    "decimoquinto": 15, "quince": 15,
    "decimosexto": 16, "dieciséis": 16, "dieciseis": 16,
    "decimoséptimo": 17, "decimoseptimo": 17, "diecisiete": 17,
    "decimoctavo": 18, "dieciocho": 18,
    "decimonoveno": 19, "diecinueve": 19,
    "vigésimo": 20, "vigesimo": 20, "veinte": 20,
    "veintiuno": 21, "veintidós": 22, "veintidos": 22,
    "veintitrés": 23, "veintitres": 23, "veinticuatro": 24,
    "veinticinco": 25, "veintiséis": 26, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "trigésimo": 30, "trigesimo": 30, "treinta": 30,
    "cuadragésimo": 40, "cuadragesimo": 40, "cuarenta": 40,
    "quincuagésimo": 50, "quincuagesimo": 50, "cincuenta": 50,
    "sexagésimo": 60, "sexagesimo": 60, "sesenta": 60,
    "septuagésimo": 70, "septuagesimo": 70, "setenta": 70,
}


def find_all(obj: Any, key: str) -> list[Any]:
    res: list[Any] = []
    if isinstance(obj, dict):
        if key in obj:
            res.append(obj[key])
        for v in obj.values():
            res.extend(find_all(v, key))
    elif isinstance(obj, list):
        for v in obj:
            res.extend(find_all(v, key))
    return res


def parse_roman(token: str) -> int | None:
    s = token.upper().strip()
    if not s or not re.fullmatch(r"[IVXLC]+", s):
        return None
    total = 0
    prev = 0
    for ch in reversed(s):
        val = ROMAN_MAP[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if 1 <= total <= 74 else None


def parse_chapter_number(raw: str) -> int | None:
    s = raw.strip().lower()
    if s.isdigit():
        n = int(s)
        return n if 1 <= n <= 74 else None
    if s in SPANISH_ORDINALS:
        return SPANISH_ORDINALS[s]
    # Compound Spanish numbers like "treinta y dos" or "cincuenta y ocho"
    m = re.fullmatch(r"(treinta|cuarenta|cincuenta|sesenta|setenta)\s+y\s+(\w+)", s)
    if m and m.group(1) in SPANISH_ORDINALS and m.group(2) in SPANISH_ORDINALS:
        n = SPANISH_ORDINALS[m.group(1)] + SPANISH_ORDINALS[m.group(2)]
        return n if 1 <= n <= 74 else None
    # Roman numeral (avoid single-letter false positives like "d", "c" unless uppercase in original)
    if re.fullmatch(r"[IVXL]+", raw.strip()):
        return parse_roman(raw.strip())
    return None


def strip_boilerplate(description: str) -> str:
    text = description or ""
    cut_pos = len(text)
    for marker in BOILERPLATE_MARKERS:
        pos = text.find(marker)
        if pos != -1 and pos < cut_pos:
            cut_pos = pos
    return text[:cut_pos].strip()


def format_duration(seconds: int) -> str:
    if seconds <= 0:
        return ""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fetch_playlist_items(playlist_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch playlist metadata and all video entries (following continuations)."""
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    req = urllib.request.Request(url, headers=WEB_HEADERS)
    page_html = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", errors="ignore")

    m_data = re.search(r"ytInitialData\s*=\s*", page_html)
    if not m_data:
        raise RuntimeError(f"No se pudo extraer ytInitialData de la lista {playlist_id}")
    data, _ = json.JSONDecoder().raw_decode(page_html, m_data.end())

    m_key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', page_html)
    api_key = m_key.group(1) if m_key else None

    playlist_title = (
        data.get("metadata", {})
        .get("playlistMetadataRenderer", {})
        .get("title", f"Lista {playlist_id}")
    )

    # Extract items from either lockupViewModel (new UI) or playlistVideoRenderer (classic UI)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def collect_from_node(node: Any) -> None:
        for lk in find_all(node, "lockupViewModel"):
            vid = lk.get("contentId", "")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            title = (
                lk.get("metadata", {})
                .get("lockupMetadataViewModel", {})
                .get("title", {})
                .get("content", "")
            )
            badges = find_all(lk, "thumbnailBadgeViewModel")
            dur = badges[0].get("text", "") if badges else ""
            items.append({
                "playlist_index": len(items) + 1,
                "video_id": vid,
                "playlist_title": title,
                "duration_text": dur,
            })
        for pvr in find_all(node, "playlistVideoRenderer"):
            vid = pvr.get("videoId", "")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            title = "".join(r.get("text", "") for r in pvr.get("title", {}).get("runs", []))
            dur = pvr.get("lengthText", {}).get("simpleText", "")
            items.append({
                "playlist_index": len(items) + 1,
                "video_id": vid,
                "playlist_title": title,
                "duration_text": dur,
            })

    collect_from_node(data)

    # Follow continuation tokens if playlist has >100 items
    visited_tokens: set[str] = set()
    next_tokens = [
        c.get("token")
        for c in find_all(data, "continuationCommand")
        if c.get("token")
    ]
    while next_tokens and api_key:
        token = next_tokens.pop(0)
        if token in visited_tokens:
            continue
        visited_tokens.add(token)
        before_count = len(items)
        payload = json.dumps({
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": "2.20250101.00.00",
                    "hl": "es",
                    "gl": "ES",
                }
            },
            "continuation": token,
        }).encode("utf-8")
        creq = urllib.request.Request(
            f"https://www.youtube.com/youtubei/v1/browse?key={api_key}",
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": WEB_HEADERS["User-Agent"]},
        )
        try:
            resp = json.loads(urllib.request.urlopen(creq, timeout=20).read().decode("utf-8"))
        except Exception:
            break
        collect_from_node(resp)
        if len(items) > before_count:
            for c in find_all(resp, "continuationCommand"):
                t = c.get("token")
                if t and t not in visited_tokens:
                    next_tokens.append(t)

    playlist_meta = {
        "playlist_id": playlist_id,
        "title": playlist_title,
        "url": url,
        "available_videos": len(items),
    }
    return playlist_meta, items


def fetch_video_details_and_transcript(item: dict[str, Any], playlist_id: str) -> dict[str, Any]:
    """Fetch video metadata (WEB + ANDROID Innertube) and Spanish transcript."""
    vid = item["video_id"]
    out = dict(item)
    out["url"] = f"https://www.youtube.com/watch?v={vid}&list={playlist_id}"
    out["short_url"] = f"https://youtu.be/{vid}"
    out["thumbnail"] = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

    # 1. ANDROID client gives reliable caption URLs + videoDetails
    android_payload = json.dumps({
        "context": {
            "client": {
                "clientName": "ANDROID",
                "clientVersion": "20.10.38",
                "hl": "es",
                "gl": "ES",
            }
        },
        "videoId": vid,
    }).encode("utf-8")
    req_a = urllib.request.Request(
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
        data=android_payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14)",
        },
    )
    pr_a: dict[str, Any] = {}
    try:
        pr_a = json.loads(urllib.request.urlopen(req_a, timeout=20).read().decode("utf-8"))
    except Exception as exc:
        out["fetch_error"] = str(exc)

    vd = pr_a.get("videoDetails", {})
    out["title"] = vd.get("title") or out.get("playlist_title") or ""
    out["description"] = vd.get("shortDescription", "")
    out["length_seconds"] = int(vd.get("lengthSeconds", 0) or 0)
    if not out.get("duration_text") and out["length_seconds"]:
        out["duration_text"] = format_duration(out["length_seconds"])
    out["author"] = vd.get("author", "")

    # 2. WEB client gives publishDate/uploadDate reliably
    web_payload = json.dumps({
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20250101.00.00",
                "hl": "es",
                "gl": "ES",
            }
        },
        "videoId": vid,
    }).encode("utf-8")
    req_w = urllib.request.Request(
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
        data=web_payload,
        headers={"Content-Type": "application/json", "User-Agent": WEB_HEADERS["User-Agent"]},
    )
    try:
        pr_w = json.loads(urllib.request.urlopen(req_w, timeout=20).read().decode("utf-8"))
        mf = pr_w.get("microformat", {}).get("playerMicroformatRenderer", {})
        raw_date = mf.get("publishDate") or mf.get("uploadDate") or ""
        out["publish_date"] = raw_date[:10] if raw_date else ""
        if not out["description"]:
            out["description"] = pr_w.get("videoDetails", {}).get("shortDescription", "")
    except Exception:
        out.setdefault("publish_date", "")

    # 3. Transcript extraction (prefer Spanish manual > Spanish ASR > any)
    caps = (
        pr_a.get("captions", {})
        .get("playerCaptionsTracklistRenderer", {})
        .get("captionTracks", [])
    )
    chosen = None
    for pred in (
        lambda c: c.get("languageCode", "").startswith("es") and c.get("kind") != "asr",
        lambda c: c.get("languageCode", "").startswith("es"),
        lambda c: True,
    ):
        for c in caps:
            if pred(c):
                chosen = c
                break
        if chosen:
            break

    out["transcript_lang"] = chosen.get("languageCode") if chosen else None
    out["transcript_kind"] = (chosen.get("kind") or "manual") if chosen else None
    out["transcript"] = ""
    if chosen and chosen.get("baseUrl"):
        try:
            cap_xml = (
                urllib.request.urlopen(
                    urllib.request.Request(
                        chosen["baseUrl"], headers={"User-Agent": WEB_HEADERS["User-Agent"]}
                    ),
                    timeout=20,
                )
                .read()
                .decode("utf-8", errors="ignore")
            )
            if cap_xml.strip():
                root = ET.fromstring(cap_xml)
                segs = [
                    re.sub(r"\s+", " ", html_mod.unescape("".join(el.itertext()))).strip()
                    for el in root.findall(".//p")
                ]
                if not segs:
                    segs = [
                        re.sub(r"\s+", " ", html_mod.unescape("".join(el.itertext()))).strip()
                        for el in root.findall(".//text")
                    ]
                out["transcript"] = " ".join(s for s in segs if s)
        except Exception as exc:
            out["transcript_error"] = str(exc)

    return out


def extract_sentence(text: str, start: int, end: int, max_len: int = 230) -> str:
    """Return a clean, word-boundary excerpt around a regex match."""
    norm = re.sub(r"\s+", " ", text)
    # Re-find approximate window in normalized text
    left = max(0, start - 75)
    right = min(len(norm), end + 150)
    if left > 0:
        sp = norm.find(" ", left)
        if sp != -1 and sp < start:
            left = sp + 1
    if right < len(norm):
        sp = norm.rfind(" ", end, right)
        if sp != -1:
            right = sp
    snippet = norm[left:right].strip()
    if len(snippet) > max_len:
        cut = snippet.rfind(" ", 0, max_len)
        snippet = snippet[: cut if cut > 40 else max_len].rstrip(" ,;:")
        right = len(norm) - 1  # force trailing ellipsis
    if left > 0:
        snippet = "…" + snippet
    if right < len(norm):
        snippet = snippet + "…"
    return snippet


def infer_general_category(video: dict[str, Any]) -> str:
    title = (video.get("title") or "").lower()
    dur = int(video.get("length_seconds") or 0)
    if any(k in title for k in ("entrevista", "coloquio", "cope", "caunedo", "bastos")):
        return "entrevista"
    if any(k in title for k in ("presentación", "fundación", "conferencia", "narrador", "kafka", "reverte", "cábala", "quijote falso")):
        return "conferencia"
    if dur >= 600:
        return "conferencia"
    return "difusion"


def classify_from_transcript(video: dict[str, Any]) -> dict[str, Any]:
    """
    Analiza título, descripción (sin pie promocional) y apertura de la transcripción
    para detectar si el vídeo comenta o lee un capítulo o prólogo concreto del Quijote.
    """
    title = video.get("title") or ""
    clean_desc = strip_boilerplate(video.get("description") or "")
    transcript = video.get("transcript") or ""
    # Opening section of transcript (first ~2200 chars = first ~2-3 minutes where the topic is stated)
    trans_open = transcript[:2200]
    dur = int(video.get("length_seconds") or 0)

    is_reading = bool(re.search(r"te leemos el quijote|en la voz de", title, re.I))
    video_type = "lectura" if is_reading else "analisis"

    # 1. Explicit compact notation in title or description: "(I, 14)", "(II, 58)", "Quijote, II, 58"
    compact_re = re.compile(
        r"(?:\(|quijote\s*,?\s*)(I{1,2})\s*,\s*(\d{1,2})\b",
    )
    for source_name, text in (("título", title), ("descripción", clean_desc[:800])):
        m = compact_re.search(text)
        if m:
            part = 1 if m.group(1) == "I" else 2
            chap = int(m.group(2))
            max_ch = 52 if part == 1 else 74
            if 1 <= chap <= max_ch:
                return {
                    "assigned": True,
                    "entry_key": f"{'I' if part == 1 else 'II'}-{chap}",
                    "part": part,
                    "kind": "capitulo",
                    "chapter": chap,
                    "video_type": video_type,
                    "method": "transcript_parser",
                    "confidence": "high",
                    "evidence_source": source_name,
                    "evidence": extract_sentence(text, m.start(), m.end()),
                }

    # 2. Explicit Prologue commentary (must refer to Cervantes' prologue, NOT Maestro's edition intro!)
    # Guard against short promos mentioning "con un prólogo inédito de Jesús G. Maestro"
    if dur >= 300 or "prólogo al quijote" in title.lower() or "prólogo del quijote" in title.lower():
        prologo_patterns = [
            (r"pr[oó]logo\s+(?:a|de)\s+la\s+(primera|segunda)\s+parte(?:\s+del\s+[«\"]?quijote)?", True),
            (r"secretos\s+literarios\s+del\s+pr[oó]logo\s+al\s+quijote", False),
            (r"an[aá]lisis\s+[^.]{0,40}pr[oó]logo\s+(?:a|de)\s+la\s+(primera|segunda)\s+parte", True),
        ]
        for source_name, text in (
            ("descripción", clean_desc[:1200]),
            ("transcripción", trans_open),
            ("título", title),
        ):
            for pat, has_part in prologo_patterns:
                m = re.search(pat, text, re.I)
                if m:
                    part = 2 if (has_part and m.group(1).lower() == "segunda") else 1
                    return {
                        "assigned": True,
                        "entry_key": f"{'I' if part == 1 else 'II'}-prologo",
                        "part": part,
                        "kind": "prologo",
                        "chapter": 0,
                        "video_type": video_type,
                        "method": "transcript_parser",
                        "confidence": "high",
                        "evidence_source": source_name,
                        "evidence": extract_sentence(text, m.start(), m.end()),
                    }

    # 3. Explicit chapter reference in description or opening transcript
    # Matches patterns like:
    #   "capítulo sexto de la primera parte del Quijote"
    #   "cap. 6 de la primera parte"
    #   "capítulo 3 (segunda parte)"
    #   "capítulo quinto del «Quijote»"
    #   "capítulo 58 de la segunda parte"
    num_token = (
        r"(?:\d{1,2}|[IVXL]{1,7}|"
        r"(?:treinta|cuarenta|cincuenta|sesenta|setenta)\s+y\s+[a-záéíóú]+|"
        r"primero|primer|segundo|tercero|tercer|cuarto|quinto|sexto|s[eé]ptimo|"
        r"octavo|noveno|d[eé]cimo|und[eé]cimo|duod[eé]cimo|decimo[a-záéíóú]+|"
        r"vig[eé]simo|trig[eé]simo|cuadrag[eé]simo|quincuag[eé]simo|"
        r"sexag[eé]simo|septuag[eé]simo|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|"
        r"once|doce|trece|catorce|quince|diecis[eé]is|diecisiete|dieciocho|diecinueve|veinte)"
    )

    chap_with_part_re = re.compile(
        rf"(?:cap[ií]tulo|cap\.)\s+({num_token})\s*"
        rf"(?:del\s+[«\"]?quijote[»\"]?\s*,?\s*)?"
        rf"(?:\(\s*|de\s+la\s+)(primera|segunda)\s+parte",
        re.I,
    )
    chap_quijote_re = re.compile(
        rf"(?:en\s+este\s+v[ií]deo\s+se\s+analiza\s+el|vamos\s+a\s+hablar\s+del|"
        rf"tiene\s+que\s+ver\s+con\s+el|planteamiento\s+del|introducci[oó]n\s+al|"
        rf"preguntas\s+y\s+respuestas\s+sobre\s+el)\s+cap[ií]tulo\s+({num_token})"
        rf"(?:\s+de\s+la\s+(primera|segunda)\s+parte)?\s+del\s+[«\"]?quijote",
        re.I,
    )

    # Only run chapter-focus heuristics on substantial videos (>= 4 min) or readings
    if dur >= 240 or is_reading:
        for source_name, text in (
            ("descripción", clean_desc[:1400]),
            ("transcripción", trans_open),
        ):
            m = chap_with_part_re.search(text)
            if m:
                chap = parse_chapter_number(m.group(1))
                part = 1 if m.group(2).lower() == "primera" else 2
                max_ch = 52 if part == 1 else 74
                if chap and 1 <= chap <= max_ch:
                    return {
                        "assigned": True,
                        "entry_key": f"{'I' if part == 1 else 'II'}-{chap}",
                        "part": part,
                        "kind": "capitulo",
                        "chapter": chap,
                        "video_type": video_type,
                        "method": "transcript_parser",
                        "confidence": "high",
                        "evidence_source": source_name,
                        "evidence": extract_sentence(text, m.start(), m.end()),
                    }

            m2 = chap_quijote_re.search(text)
            if m2:
                chap = parse_chapter_number(m2.group(1))
                part_word = (m2.group(2) or "primera").lower()
                part = 2 if part_word == "segunda" else 1
                max_ch = 52 if part == 1 else 74
                if chap and 1 <= chap <= max_ch:
                    return {
                        "assigned": True,
                        "entry_key": f"{'I' if part == 1 else 'II'}-{chap}",
                        "part": part,
                        "kind": "capitulo",
                        "chapter": chap,
                        "video_type": video_type,
                        "method": "transcript_parser",
                        "confidence": "medium",
                        "evidence_source": source_name,
                        "evidence": extract_sentence(text, m2.start(), m2.end()),
                    }

    # Not linked to a single chapter/prologue -> general playlist video
    return {
        "assigned": False,
        "entry_key": None,
        "part": None,
        "kind": None,
        "chapter": None,
        "video_type": infer_general_category(video),
        "method": "transcript_parser",
        "confidence": "high",
        "evidence_source": None,
        "evidence": "",
    }


def classify_with_gemini(
    video: dict[str, Any],
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
    prefer_video_url: bool = False,
) -> dict[str, Any]:
    """
    Consulta a la API REST de Gemini para identificar si el vídeo corresponde a un
    prólogo o capítulo específico de El Quijote I (1605) o II (1615).
    - Si hay transcripción (y no se fuerza prefer_video_url), envía título + descripción + transcripción.
    - Si no hay transcripción o se pide prefer_video_url, envía la URL de YouTube
      directamente como file_data multimodal a Gemini.
    """
    prompt = (
        "Eres un especialista en Miguel de Cervantes y en El Quijote. "
        "Analiza este vídeo de la lista de reproducción sobre El Quijote de Jesús G. Maestro "
        "y determina si está dedicado específicamente a comentar, analizar o leer "
        "el PRÓLOGO o un CAPÍTULO CONCRETO de la Primera Parte (I: Prólogo y capítulos 1-52) "
        "o de la Segunda Parte (II: Prólogo y capítulos 1-74) del Quijote.\n\n"
        "REGLAS IMPORTANTES:\n"
        "- Responde SOLO con un objeto JSON válido (sin bloques markdown).\n"
        "- Si el vídeo es una entrevista general, conferencia panorámica, presentación editorial, "
        "anuncio de firmas o clip promocional que no se centra en un capítulo o prólogo específico "
        "de Cervantes (aunque mencione el prólogo de la edición de Maestro o cite brevemente una frase), "
        "pon assigned=false.\n"
        "- Esquema JSON exacto:\n"
        "{\n"
        '  "assigned": true | false,\n'
        '  "part": 1 | 2 | null,\n'
        '  "kind": "prologo" | "capitulo" | null,\n'
        '  "chapter": entero (0 para prólogo, 1..52 en Parte I, 1..74 en Parte II) | null,\n'
        '  "video_type": "analisis" | "lectura" | "conferencia" | "entrevista" | "difusion",\n'
        '  "confidence": "high" | "medium" | "low",\n'
        '  "evidence": "cita breve o explicación de por qué corresponde a ese capítulo/prólogo"\n'
        "}"
    )

    transcript = (video.get("transcript") or "").strip()
    clean_desc = strip_boilerplate(video.get("description") or "")
    parts: list[dict[str, Any]] = []

    use_url_input = prefer_video_url or not transcript
    if use_url_input:
        parts.append({
            "file_data": {
                "file_uri": f"https://www.youtube.com/watch?v={video['video_id']}"
            }
        })
        parts.append({
            "text": (
                f"{prompt}\n\n"
                f"Título del vídeo: {video.get('title', '')}\n"
                f"Duración: {video.get('duration_text', '')}\n"
                f"Descripción: {clean_desc[:1500]}"
            )
        })
        source_label = "gemini_video"
    else:
        parts.append({
            "text": (
                f"{prompt}\n\n"
                f"Título del vídeo: {video.get('title', '')}\n"
                f"Duración: {video.get('duration_text', '')}\n"
                f"Descripción:\n{clean_desc[:1800]}\n\n"
                f"Inicio de la transcripción:\n{transcript[:6000]}"
            )
        })
        source_label = "gemini_transcript"

    body = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }).encode("utf-8")

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=35) as resp:
        res = json.loads(resp.read().decode("utf-8"))

    raw_text = (
        res.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "{}")
    )
    parsed = json.loads(raw_text)

    assigned = bool(parsed.get("assigned"))
    part = parsed.get("part")
    kind = parsed.get("kind")
    chapter = parsed.get("chapter")
    entry_key = None

    if assigned and part in (1, 2):
        prefix = "I" if part == 1 else "II"
        if kind == "prologo":
            entry_key = f"{prefix}-prologo"
            chapter = 0
        elif kind == "capitulo" and isinstance(chapter, int):
            max_ch = 52 if part == 1 else 74
            if 1 <= chapter <= max_ch:
                entry_key = f"{prefix}-{chapter}"
            else:
                assigned = False
        else:
            assigned = False
    else:
        assigned = False

    return {
        "assigned": assigned,
        "entry_key": entry_key,
        "part": part if assigned else None,
        "kind": kind if assigned else None,
        "chapter": chapter if assigned else None,
        "video_type": parsed.get("video_type") or (
            "analisis" if assigned else infer_general_category(video)
        ),
        "method": source_label,
        "confidence": parsed.get("confidence", "medium"),
        "evidence_source": "Gemini (" + ("vídeo YouTube" if use_url_input else "transcripción") + ")",
        "evidence": (parsed.get("evidence") or "").strip(),
    }


def load_json(path: Path, default: Any) -> Any:
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    return default


def build_catalog(
    playlist_meta: dict[str, Any],
    videos: list[dict[str, Any]],
    classifications: dict[str, dict[str, Any]],
    structure: dict[str, Any],
) -> dict[str, Any]:
    by_entry: dict[str, list[dict[str, Any]]] = {}
    other_videos: list[dict[str, Any]] = []

    for v in videos:
        vid = v["video_id"]
        cls = classifications[vid]
        clean_desc = strip_boilerplate(v.get("description") or "")
        first_para = clean_desc.split("\n\n")[0].strip() if clean_desc else ""
        if len(first_para) > 280:
            first_para = first_para[:277].rstrip() + "…"

        raw_trans = re.sub(r"\s+", " ", (v.get("transcript") or "")).strip()
        if len(raw_trans) > 420:
            t_cut = raw_trans.rfind(" ", 0, 420)
            transcript_excerpt = raw_trans[: t_cut if t_cut > 100 else 420].rstrip(" ,;:") + "…"
        else:
            transcript_excerpt = raw_trans

        card = {
            "video_id": vid,
            "playlist_index": v.get("playlist_index"),
            "title": v.get("title") or v.get("playlist_title") or "",
            "url": v.get("url") or f"https://www.youtube.com/watch?v={vid}&list={playlist_meta['playlist_id']}",
            "thumbnail": v.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "duration_text": v.get("duration_text") or format_duration(int(v.get("length_seconds") or 0)),
            "length_seconds": int(v.get("length_seconds") or 0),
            "publish_date": v.get("publish_date") or "",
            "video_type": cls.get("video_type", "analisis"),
            "method": cls.get("method", "transcript_parser"),
            "confidence": cls.get("confidence", "high"),
            "evidence_source": cls.get("evidence_source"),
            "evidence": cls.get("evidence") or "",
            "summary": first_para,
            "has_transcript": bool(v.get("transcript")),
            "transcript_lang": v.get("transcript_lang"),
            "transcript_excerpt": transcript_excerpt,
        }

        if cls.get("assigned") and cls.get("entry_key"):
            by_entry.setdefault(cls["entry_key"], []).append(card)
        else:
            other_videos.append(card)

    # Sort multiple videos inside a chapter chronologically (oldest first = part 1 before part 2)
    for key in by_entry:
        by_entry[key].sort(
            key=lambda x: (x.get("publish_date") or "9999-99-99", -(x.get("playlist_index") or 0))
        )

    def hydrate_part(part_def: dict[str, Any]) -> dict[str, Any]:
        entries = []
        available_entries = 0
        assigned_videos = 0
        for entry in part_def["entries"]:
            vids = by_entry.get(entry["key"], [])
            if vids:
                available_entries += 1
                assigned_videos += len(vids)
            entries.append({
                **entry,
                "status": "disponible" if vids else "proximamente",
                "videos": vids,
            })
        return {
            "id": part_def["id"],
            "title": part_def["title"],
            "full_title": part_def["full_title"],
            "year": part_def["year"],
            "total_entries": len(entries),
            "available_entries": available_entries,
            "assigned_videos": assigned_videos,
            "entries": entries,
        }

    part_1 = hydrate_part(structure["part_1"])
    part_2 = hydrate_part(structure["part_2"])

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "playlist": playlist_meta,
        "stats": {
            "total_playlist_videos": len(videos),
            "assigned_videos": part_1["assigned_videos"] + part_2["assigned_videos"],
            "other_videos": len(other_videos),
            "part_1_covered": part_1["available_entries"],
            "part_1_total": part_1["total_entries"],
            "part_2_covered": part_2["available_entries"],
            "part_2_total": part_2["total_entries"],
            "total_covered": part_1["available_entries"] + part_2["available_entries"],
            "total_entries": part_1["total_entries"] + part_2["total_entries"],
            "videos_with_transcript": sum(1 for v in videos if v.get("transcript")),
        },
        "parts": [part_1, part_2],
        "other_videos": other_videos,
    }


def local_transcriber_available() -> bool:
    """Check if Node, ffmpeg, yt-dlp/uvx and T3 Code's Cohere Transcribe 2 are ready."""
    if not LOCAL_TRANSCRIBER_SCRIPT.exists():
        return False
    if not shutil.which("node") or not shutil.which("ffmpeg"):
        return False
    if not shutil.which("yt-dlp") and not shutil.which("uvx"):
        return False
    try:
        proc = subprocess.run(
            ["node", str(LOCAL_TRANSCRIBER_SCRIPT), "--check"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def transcribe_videos_locally(videos_to_transcribe: list[dict[str, Any]]) -> int:
    """Download audio for given videos and transcribe them locally with T3 Code's ASR model."""
    if not videos_to_transcribe:
        return 0
    if not local_transcriber_available():
        print(
            "AVISO: Transcripción local ASR no disponible en esta máquina "
            "(se usan los subtítulos de YouTube y la caché existente).",
            file=sys.stderr,
        )
        return 0

    ytdlp_cmd = ["yt-dlp"] if shutil.which("yt-dlp") else ["uvx", "yt-dlp"]
    print(f"Transcribiendo {len(videos_to_transcribe)} vídeos localmente con el modelo ASR disponible...")
    updated = 0

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        audio_paths: list[str] = []
        by_stem: dict[str, dict[str, Any]] = {}

        for v in videos_to_transcribe:
            vid = v["video_id"]
            out_tpl = str(tmp_dir / f"{vid}.%(ext)s")
            for attempt in range(3):
                cmd = [
                    *ytdlp_cmd,
                    "-q",
                    "--no-warnings",
                    "--no-playlist",
                    "-f",
                    "bestaudio/best",
                    "-o",
                    out_tpl,
                    f"https://www.youtube.com/watch?v={vid}",
                ]
                r = subprocess.run(cmd, capture_output=True)
                matched = list(tmp_dir.glob(f"{vid}.*"))
                if r.returncode == 0 and matched:
                    audio_paths.append(str(matched[0]))
                    by_stem[vid] = v
                    break
                time.sleep(1.5)
            else:
                print(f"  [ASR local] No se pudo descargar el audio de {vid}", file=sys.stderr)

        if not audio_paths:
            return 0

        proc = subprocess.run(
            ["node", str(LOCAL_TRANSCRIBER_SCRIPT), "--lang", "es", *audio_paths],
            capture_output=True,
            text=True,
        )
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode != 0:
            print("AVISO: Falló la transcripción local.", file=sys.stderr)
            return 0

        payload = json.loads(proc.stdout)
        backend = payload.get("backend", "local")
        variant = payload.get("variant") or payload.get("model") or "local_asr"
        for p, info in payload.get("results", {}).items():
            vid = Path(p).stem
            text = (info.get("text") or "").strip()
            if vid in by_stem and text:
                by_stem[vid]["transcript"] = text
                by_stem[vid]["transcript_lang"] = info.get("language") or "es"
                by_stem[vid]["transcript_kind"] = f"{variant} ({backend})"
                updated += 1

    return updated


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Sincroniza la lista de YouTube «{DEFAULT_PLAYLIST_NAME}» "
            "y clasifica sus vídeos por capítulo de El Quijote."
        )
    )
    parser.add_argument(
        "--playlist-id",
        default=DEFAULT_PLAYLIST_ID,
        help="Identificador de la lista de YouTube (por defecto la lista de El Quijote de Jesús G. Maestro).",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Volver a descargar metadatos y transcripciones incluso de vídeos ya en caché.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="No consultar YouTube; usar solo data/playlist_raw.json existente.",
    )
    parser.add_argument(
        "--local-transcribe",
        choices=["auto", "force", "off"],
        default="auto",
        help=(
            "Transcripción local de audio con el modelo ASR instalado en T3 Code (si está disponible): "
            "'auto' (solo vídeos sin subtítulos en YouTube), "
            "'force' (transcribe localmente los vídeos recién descargados aunque tengan subtítulos), "
            "'off' (desactivado)."
        ),
    )
    parser.add_argument(
        "--gemini",
        choices=["off", "fallback", "all", "video"],
        default="off",
        help=(
            "Modo de consulta a la API de Gemini (requiere GEMINI_API_KEY): "
            "'off' (solo transcripción local), "
            "'fallback' (consulta a Gemini si un vídeo largo no tiene asignación clara o no tiene transcripción), "
            "'all' (consulta a Gemini para todos los vídeos usando transcripción/URL), "
            "'video' (envía directamente la URL del vídeo de YouTube a Gemini)."
        ),
    )
    parser.add_argument(
        "--gemini-model",
        default=os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        help=f"Modelo de Gemini a utilizar (por defecto: {DEFAULT_GEMINI_MODEL}).",
    )
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    structure = load_json(STRUCTURE_PATH, None)
    if not structure:
        print(f"ERROR: Falta {STRUCTURE_PATH}", file=sys.stderr)
        return 1

    cached_raw = load_json(RAW_CACHE_PATH, [])
    cached_by_id = {v["video_id"]: v for v in cached_raw if isinstance(v, dict) and v.get("video_id")}

    if args.offline:
        if not cached_raw:
            print("ERROR: --offline indicado pero no existe data/playlist_raw.json", file=sys.stderr)
            return 1
        playlist_meta = {
            "playlist_id": args.playlist_id,
            "title": DEFAULT_PLAYLIST_NAME,
            "url": f"https://www.youtube.com/playlist?list={args.playlist_id}",
            "available_videos": len(cached_raw),
        }
        videos = cached_raw
    else:
        print(f"Consultando lista de reproducción «{DEFAULT_PLAYLIST_NAME}»...")
        playlist_meta, playlist_items = fetch_playlist_items(args.playlist_id)
        print(f"Lista: «{playlist_meta['title']}» ({len(playlist_items)} vídeos disponibles)")

        to_fetch: list[dict[str, Any]] = []
        merged: dict[str, dict[str, Any]] = {}
        for item in playlist_items:
            vid = item["video_id"]
            cached = cached_by_id.get(vid)
            needs_fetch = (
                args.refresh
                or not cached
                or not cached.get("publish_date")
            )
            if needs_fetch:
                to_fetch.append(item)
            else:
                updated = dict(cached)
                updated["playlist_index"] = item["playlist_index"]
                if item.get("duration_text"):
                    updated["duration_text"] = item["duration_text"]
                merged[vid] = updated

        if to_fetch:
            print(f"Obteniendo metadatos y transcripciones de {len(to_fetch)} vídeos...")
            with ThreadPoolExecutor(max_workers=6) as ex:
                fetched = list(
                    ex.map(lambda it: fetch_video_details_and_transcript(it, args.playlist_id), to_fetch)
                )
            for fv in fetched:
                merged[fv["video_id"]] = fv

        videos = [merged[it["video_id"]] for it in playlist_items]

        # Local Cohere Transcribe 2 fallback (or forced mode)
        if args.local_transcribe != "off":
            fetched_ids = {it["video_id"] for it in to_fetch}
            need_local = [
                v
                for v in videos
                if (
                    (args.local_transcribe == "auto" and not v.get("transcript"))
                    or (args.local_transcribe == "force" and (v["video_id"] in fetched_ids or args.refresh))
                )
            ]
            if need_local:
                transcribe_videos_locally(need_local)

        with RAW_CACHE_PATH.open("w", encoding="utf-8") as f:
            json.dump(videos, f, ensure_ascii=False, indent=2)

    overrides: dict[str, dict[str, Any]] = load_json(OVERRIDES_PATH, {})
    gemini_cache: dict[str, dict[str, Any]] = load_json(GEMINI_CACHE_PATH, {})
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if args.gemini != "off" and not gemini_key:
        print(
            "AVISO: Se solicitó --gemini pero GEMINI_API_KEY no está definida. "
            "Se usará únicamente el analizador de transcripciones y la caché existente.",
            file=sys.stderr,
        )

    classifications: dict[str, dict[str, Any]] = {}
    gemini_updated = False
    gemini_consecutive_errors = 0
    gemini_aborted = False

    for v in videos:
        vid = v["video_id"]

        # Priority 1: Manual override in data/overrides.json
        if vid in overrides:
            classifications[vid] = {
                "method": "manual_override",
                "confidence": "high",
                **overrides[vid],
            }
            continue

        # Priority 2: Transcript & metadata parser
        local_cls = classify_from_transcript(v)

        # Priority 3: Optional Gemini query (or cached Gemini result)
        want_gemini = False
        if args.gemini == "all" or args.gemini == "video":
            want_gemini = True
        elif args.gemini == "fallback":
            # Use Gemini for unmapped long videos or videos without transcript
            if not local_cls["assigned"] and (
                int(v.get("length_seconds") or 0) >= 240 or not v.get("transcript")
            ):
                want_gemini = True

        if want_gemini:
            if vid in gemini_cache and not args.refresh:
                classifications[vid] = gemini_cache[vid]
                continue
            if gemini_key and not gemini_aborted:
                try:
                    print(f"  [Gemini] Analizando {vid}: {v.get('title', '')[:60]}...")
                    g_cls = classify_with_gemini(
                        v,
                        api_key=gemini_key,
                        model=args.gemini_model,
                        prefer_video_url=(args.gemini == "video"),
                    )
                    gemini_cache[vid] = g_cls
                    gemini_updated = True
                    gemini_consecutive_errors = 0
                    classifications[vid] = g_cls
                    continue
                except Exception as exc:
                    gemini_consecutive_errors += 1
                    print(f"  [Gemini] Error con {vid}: {exc}", file=sys.stderr)
                    if gemini_consecutive_errors >= 3:
                        gemini_aborted = True
                        print(
                            "  [Gemini] 3 errores consecutivos; se omite Gemini para el resto de esta ejecución.",
                            file=sys.stderr,
                        )

        classifications[vid] = local_cls

    if gemini_updated:
        with GEMINI_CACHE_PATH.open("w", encoding="utf-8") as f:
            json.dump(gemini_cache, f, ensure_ascii=False, indent=2)

    catalog = build_catalog(playlist_meta, videos, classifications, structure)

    with CATALOG_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)

    with CATALOG_JS_PATH.open("w", encoding="utf-8") as f:
        f.write("// Generado automáticamente por scripts/sync_playlist.py\n")
        f.write("window.QUIJOTE_CATALOG = ")
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(";\n")

    st = catalog["stats"]
    print("\n=== Resumen de clasificación ===")
    print(f"Vídeos en la lista:      {st['total_playlist_videos']} ({st['videos_with_transcript']} con transcripción)")
    print(f"Vídeos asignados:        {st['assigned_videos']}")
    print(f"  · El Quijote I:        {st['part_1_covered']} / {st['part_1_total']} apartados cubiertos")
    print(f"  · El Quijote II:       {st['part_2_covered']} / {st['part_2_total']} apartados cubiertos")
    print(f"Otros vídeos generales:  {st['other_videos']}")
    print("\nCapítulos/prólogos con vídeo asignado:")
    for part in catalog["parts"]:
        for entry in part["entries"]:
            if entry["videos"]:
                for v in entry["videos"]:
                    print(f"  [{entry['short_ref']:<10}] ({v['video_type']}, {v['duration_text']}, {v['publish_date']}) {v['title']}")
    print(f"\nGenerados {CATALOG_JSON_PATH.relative_to(ROOT_DIR)} y {CATALOG_JS_PATH.relative_to(ROOT_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
