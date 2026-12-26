#!/usr/bin/env node
/**
 * Transcribe archivos de audio localmente usando el modelo ASR (GGUF) y el
 * runtime `transcribe-cpp` instalados por T3 Code en la máquina local
 * (por ejemplo Cohere Transcribe 2, Parakeet Ultra u otro modelo ASR compatible).
 *
 * Uso:
 *   node scripts/transcribe_local.mjs <ruta_audio_1> [ruta_audio_2 ...] [--lang es]
 *   node scripts/transcribe_local.mjs --check
 *
 * Variables de entorno opcionales:
 *   LOCAL_TRANSCRIBE_MODEL   Ruta explícita a un modelo .gguf
 *   COHERE_TRANSCRIBE_MODEL  Alias heredado de LOCAL_TRANSCRIBE_MODEL
 *   TRANSCRIBE_CPP_PATH      Ruta explícita a transcribe-cpp/dist/index.js
 *
 * Salida por stdout: JSON con { model, arch, variant, backend, results: { "<ruta>": { ... } } }
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const NON_ASR_PATTERNS = ["silero-vad", "vad", "diarize", "pyannote", "langid", "turn"];

function findTranscribeCppEntry() {
  if (process.env.TRANSCRIBE_CPP_PATH && fs.existsSync(process.env.TRANSCRIBE_CPP_PATH)) {
    return process.env.TRANSCRIBE_CPP_PATH;
  }
  const versionsDir = path.join(os.homedir(), ".t3", "runtime", "versions");
  if (!fs.existsSync(versionsDir)) {
    throw new Error(`No se encontró ${versionsDir}`);
  }
  const versions = fs
    .readdirSync(versionsDir)
    .sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
  for (const ver of versions) {
    const candidate = path.join(
      versionsDir,
      ver,
      "node_modules",
      "transcribe-cpp",
      "dist",
      "index.js"
    );
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  throw new Error("No se encontró el módulo transcribe-cpp dentro de ~/.t3/runtime/versions");
}

function readPreferredSpeechModelId() {
  const settingsPath = path.join(os.homedir(), ".t3", "userdata", "settings.json");
  if (!fs.existsSync(settingsPath)) return "";
  try {
    const parsed = JSON.parse(fs.readFileSync(settingsPath, "utf8"));
    return typeof parsed.speechModelId === "string" ? parsed.speechModelId : "";
  } catch {
    return "";
  }
}

function isNonAsrModel(filename) {
  const lower = filename.toLowerCase();
  return NON_ASR_PATTERNS.some((pat) => lower.includes(pat));
}

function findLocalAsrModelPath() {
  const explicit = process.env.LOCAL_TRANSCRIBE_MODEL || process.env.COHERE_TRANSCRIBE_MODEL;
  if (explicit && fs.existsSync(explicit)) {
    return explicit;
  }
  const modelsDir = path.join(os.homedir(), ".t3", "userdata", "speech", "models");
  if (!fs.existsSync(modelsDir)) {
    throw new Error(`No se encontró ${modelsDir}`);
  }
  const candidates = fs
    .readdirSync(modelsDir)
    .filter((f) => f.endsWith(".gguf") && !isNonAsrModel(f))
    .sort()
    .reverse();

  if (candidates.length === 0) {
    throw new Error(`No se encontró ningún modelo ASR .gguf en ${modelsDir}`);
  }

  // Prefer the model matching T3 Code's configured speechModelId when available
  const preferredId = readPreferredSpeechModelId().toLowerCase();
  if (preferredId) {
    const tokens = preferredId
      .split(/[/_-]+/)
      .filter((t) => t.length >= 3 && t !== "gguf" && t !== "handy" && t !== "computer");
    const matched = candidates.find((file) => {
      const lower = file.toLowerCase();
      return tokens.some((tok) => lower.includes(tok));
    });
    if (matched) {
      return path.join(modelsDir, matched);
    }
  }

  // Fallback priority: cohere-transcribe > parakeet > whisper > largest/newest candidate
  for (const hint of ["cohere-transcribe", "parakeet", "whisper"]) {
    const hit = candidates.find((f) => f.toLowerCase().includes(hint));
    if (hit) {
      return path.join(modelsDir, hit);
    }
  }

  return path.join(modelsDir, candidates[0]);
}

function decodeToPcm16k(audioPath) {
  const buf = execFileSync(
    "ffmpeg",
    [
      "-v",
      "error",
      "-i",
      audioPath,
      "-ac",
      "1",
      "-ar",
      "16000",
      "-f",
      "f32le",
      "pipe:1",
    ],
    { maxBuffer: 512 * 1024 * 1024 }
  );
  // Copy into aligned Float32Array
  const aligned = new ArrayBuffer(buf.byteLength);
  new Uint8Array(aligned).set(buf);
  return new Float32Array(aligned);
}

async function main() {
  const rawArgs = process.argv.slice(2);
  let lang = "es";
  const files = [];

  for (let i = 0; i < rawArgs.length; i++) {
    if (rawArgs[i] === "--lang" && rawArgs[i + 1]) {
      lang = rawArgs[++i];
    } else if (rawArgs[i] === "--check") {
      const entry = findTranscribeCppEntry();
      const modelPath = findLocalAsrModelPath();
      console.log(
        JSON.stringify({
          available: true,
          entry,
          modelPath,
          modelName: path.basename(modelPath),
        })
      );
      return;
    } else {
      files.push(rawArgs[i]);
    }
  }

  if (files.length === 0) {
    console.error("Uso: node scripts/transcribe_local.mjs [--lang es] <audio1> [audio2 ...]");
    process.exit(1);
  }

  const entryPath = findTranscribeCppEntry();
  const modelPath = findLocalAsrModelPath();
  const modelName = path.basename(modelPath);
  const transcribeCpp = await import(pathToFileURL(entryPath).href);

  // Route native library logs to stderr so stdout stays clean JSON
  if (typeof transcribeCpp.setLogHandler === "function") {
    transcribeCpp.setLogHandler((level, msg) => {
      if (level === "error" || level === "warn") {
        process.stderr.write(`[transcribe.cpp ${level}] ${msg}\n`);
      }
    });
  }

  const model = await transcribeCpp.TranscribeModel.load(modelPath);
  const backendName = model.backend || "local";
  const archName = model.arch || "asr";
  const variantName = model.variant || modelName;
  const session = model.createSession();
  const results = {};

  try {
    for (const filePath of files) {
      const t0 = Date.now();
      const pcm = decodeToPcm16k(filePath);
      const res = await session.run(pcm, { language: lang });
      const text = (res.text || "").replace(/\s+/g, " ").trim();
      results[filePath] = {
        text,
        language: res.language || lang,
        audioSeconds: Math.round((pcm.length / 16000) * 10) / 10,
        elapsedMs: Date.now() - t0,
      };
      process.stderr.write(
        `[${variantName} / ${backendName}] ${path.basename(filePath)}: ${results[filePath].audioSeconds}s audio -> ${text.length} chars en ${results[filePath].elapsedMs}ms\n`
      );
    }
  } finally {
    session.dispose();
    model.dispose();
  }

  console.log(
    JSON.stringify(
      {
        model: modelName,
        arch: archName,
        variant: variantName,
        backend: backendName,
        results,
      },
      null,
      2
    )
  );
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
