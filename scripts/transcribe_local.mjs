#!/usr/bin/env node
/**
 * Transcribe archivos de audio localmente usando el modelo Cohere Transcribe 2
 * (GGUF) y el runtime `transcribe-cpp` instalados por T3 Code en esta máquina.
 *
 * Uso:
 *   node scripts/transcribe_local.mjs <ruta_audio_1> [ruta_audio_2 ...] [--lang es]
 *
 * Salida por stdout: JSON con { model, backend, results: { "<ruta>": { text, language, durationMs } } }
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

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

function findCohereModelPath() {
  if (process.env.COHERE_TRANSCRIBE_MODEL && fs.existsSync(process.env.COHERE_TRANSCRIBE_MODEL)) {
    return process.env.COHERE_TRANSCRIBE_MODEL;
  }
  const modelsDir = path.join(os.homedir(), ".t3", "userdata", "speech", "models");
  if (!fs.existsSync(modelsDir)) {
    throw new Error(`No se encontró ${modelsDir}`);
  }
  const files = fs
    .readdirSync(modelsDir)
    .filter((f) => f.toLowerCase().includes("cohere-transcribe") && f.endsWith(".gguf"))
    .sort()
    .reverse();
  if (files.length === 0) {
    throw new Error(`No se encontró ningún modelo cohere-transcribe*.gguf en ${modelsDir}`);
  }
  return path.join(modelsDir, files[0]);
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
      const modelPath = findCohereModelPath();
      console.log(JSON.stringify({ available: true, entry, modelPath }));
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
  const modelPath = findCohereModelPath();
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
        `[Cohere Transcribe 2] ${path.basename(filePath)}: ${results[filePath].audioSeconds}s audio -> ${text.length} chars en ${results[filePath].elapsedMs}ms\n`
      );
    }
  } finally {
    session.dispose();
    model.dispose();
  }

  console.log(
    JSON.stringify(
      {
        model: path.basename(modelPath),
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
