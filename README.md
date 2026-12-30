# SonicDeck 1.9.0 — Voice Studio

Self-hosted FastAPI server with native TinyASR streaming inference, REST upload, React/TypeScript/Vite/Tailwind CSS dashboard, API key auth, SQLite or PostgreSQL history. The interface is a compact, original workspace design with light and dark themes.

## Start an existing installation on macOS

```bash
cd ~/development/python/tinyasr-service
./run.sh
```

Open http://127.0.0.1:7860 (or the port saved in Settings). Connect with the admin `APP_API_KEY` from your local `.env`. The production UI is prebuilt. If developing the frontend separately:

```bash
cd frontend
npm ci
npm run dev
```

Vite serves on http://127.0.0.1:5173 and proxies API/WebSocket traffic to the backend's configured port. Restart Vite after changing the port. VS Code has independent backend and frontend launch configurations.

## Fresh installation

Prerequisites: Python 3.11–3.13, Node.js 22+, Rust stable via rustup with native linker, FFmpeg. On Mac install FFmpeg and Node with Homebrew, and Xcode command line tools with `xcode-select --install`. Run `./install.sh` from project root, or `./install.ps1` on Windows PowerShell. The installer creates a venv, generates a key, builds native TinyASR, downloads the default English/Tamil and language-detection models, and builds the frontend. For a downloaded project with prebuilt frontend use `./install.sh --skip-frontend`.

If Python.org macOS Python reports a certificate verification error, run its bundled `Install Certificates.command` (under /Applications/Python 3.x) or configure the trusted CA bundle for your organization. Do not disable TLS verification.

## Settings

The dashboard's Settings page saves validated runtime settings atomically to `data/settings.json`: inference threads, concurrent sessions, recording and upload limits, history retention toggle, bind host/port, extra WebSocket origins. Existing legacy `.env` runtime values are used as defaults until dashboard settings are saved. Saved settings take precedence. Limits apply to newly opened sessions/requests, and thread changes apply when a model is next loaded. Restart the backend for host/port changes. Appearance and recording preferences are stored in each browser.

Choose the database at startup in `.env`:

```dotenv
APP_API_KEY=your-generated-key
DATABASE_URL=sqlite:///./data/app.db
# Or postgresql://user:password@host:5432/database
```

Admin credentials and optional data directory/native library path are startup-only and not returned by API. Do not publish the admin key or database password. Default binding is local; exposing the service to a network requires appropriate firewall and TLS/reverse proxy protection.

## Optional additional provider: Whisper
SonicDeck has a separate provider adapter for local file transcription using CPU INT8 via faster-whisper. It does not replace the native streaming engine. The optional runtime is not installed automatically:
```bash
.venv/bin/python -m pip install "faster-whisper>=1.1,<2"
```
Or use Models → External providers → Install runtime while the server is running in its project virtual environment. The install job uses fixed supported packages, verifies import in a new process, and asks for a restart. Then Models → External providers → Local Whisper: download/load Tiny, Base, Small, Large v3, or Large v3 Turbo. Audio files → Inference provider → Whisper → choose an installed model and language. For lower memory use, begin with Tiny or Base. Models are stored under the configured data directory in provider-models/whisper. No cloud ASR call is made. The discovery list is informational; other model families require specific adapters. Native TinyASR remains the only live/WS engine in this release.

## Relational model registry

The JSON files in `registry/` are seed inputs only. On first startup the database creates normalized `providers`, `models`, `languages`, `model_languages` and native artifact/file tables. The migration from 1.4 preserves custom registrations and explicitly removed defaults, then drops the obsolete JSON-definition tables. SQLite makes a pre-migration backup in the database directory's `.backups/` folder; back up PostgreSQL manually before upgrading. The scalar schema version prevents repeated imports.

Models → Registry:
- Add a provider or model, with confirmation. Native registration is limited to verified official artifact IDs; optional Whisper repositories must contain compatible CTranslate2 weights.
- Delete a provider with database cascade to models and model-language mappings. Deleting a registration unloads any loaded model; active sessions block changes. The cached weights and transcript history are retained.
- Restore missing defaults from a selected provider or the entire bundled catalog. Existing custom entries and conflicts are preserved (no silent replacement). Default weights are not downloaded on restore.
- Language support is stored as many-to-many relationships; Whisper declarations are refreshed from the runtime on successful load.

New transcripts, including WebSocket completions, persist the actual model ID, display name, provider, artifact/repository and configured revision in a separate provenance table. Older records show "Not recorded" because the actual model cannot be reconstructed reliably. Native auto-detection records the speech model actually used, not the detector. Historical model information survives registry deletion. A repository without a configured revision does not imply a pinned commit.

## Long-form live transcription (1.9.0)

Live audio is spooled independently of inference and fed into a native streaming decoder in 200 ms batches (larger batches when catching up). Draft words appear as soon as the native model produces them, without waiting for the five-second core to close. Each rolling session has up to one second of left context and resets after five seconds, avoiding the native 20-second forced-cut. Completed cores enter a separate background correction queue, using up to two seconds of left and right context and beam 4. The correction lane is limited globally and waits when the live decoder is behind; correction updates only the completed segment, not the active draft. The correction uses timestamp-aware fusion, a confirming native pass with shifted context when wording differs, and overlap deduplication. Unconfirmed substitutions and missing candidate words retain the draft. Native TinyASR supports one language per recognizer; selecting Auto does not enable code switching. Blank active sections are explicitly marked. Corrections can lag on slower CPUs; no promise of zero ASR errors or missing words. Auto language detection may delay the first text by 3–12 seconds; select a known language for quickest startup.

For Tamil–English mixed speech, open Models → External providers, install the optional Whisper runtime, restart, download a multilingual model (Small is a practical starting option; Large-v3 needs more RAM/CPU), and optionally load it first. Choose Tamil as the primary live language, enable Background correction, and select that Whisper model as Correction model. Native drafts remain immediate; local Whisper transcribes completed cores without translation and contributes confidence-gated changes. The exact primary and correction models are saved independently in History. No audio goes to a cloud transcription service. Confidence thresholds are heuristics, not guarantees. Slow CPU correction can accumulate a queue; stopping waits for accepted sections. Use the reference evaluation script in tests/accuracy_eval.py before production deployment.

Recording controls: Pause flushes the browser PCM packet and stops sending audio, leaving the model and socket open. Resume continues the same capture timeline (paused time is excluded). Stop drains review and saves the recording. Start new resets the display; Continue previous transcript starts a new linked capture, retains prior text in the live display, and combines TXT/copy output. Saved parts retain their separate model and timing provenance. History → transcript → Continue loads up to the latest 50 linked recordings. Saved History with an admin API key is required for continuation links. The server's session wall-clock limit still applies while paused; do not leave a session paused indefinitely.

Hybrid correction now runs the optional multilingual recognition first, and performs native re-review only when it has no usable confident word or errors. Substitutions require a higher confidence threshold (0.85); gap insertions remain gated at 0.72. These are conservative heuristics. Repeated unchanged draft text is not re-sent, meter updates are throttled, and previous segment rows are memoized to reduce UI rendering work.

Input options:
- Microphone (speech): optional echo cancellation, noise suppression and auto gain.
- Microphone (raw / playback): bypass browser speech filters that may suppress playback.
- Browser tab / shared audio: in a browser supporting tab audio capture (e.g. Chrome), choose the tab and enable audio sharing. Only audio tracks are processed or sent to SonicDeck; the browser may require a video track for its share permission. No video frames are sent.
- Optional diagnostic WAV: keep the first 90 seconds of captured 16 kHz mono PCM in browser memory, then download locally after stopping. No extra server upload/storage. Enable only if you want a diagnostic recording.

The model stays fixed per session. The app shows captured/received/decoded progress, possible audio gaps, and quiet input. Existing history and model package provenance are preserved. Raw server PCM is temporary and bounded by the session limit. Browser-disconnected or never-received audio cannot be recovered.

## Audio processing profiles

Audio files → Audio profile: Original audio (unfiltered), Clean speech, Noisy speech, Song / music background. FFmpeg performs mono 16 kHz conversion and optional filtering/denoising/compression before inference. The REST default remains `raw` for compatibility; the UI starts with Clean speech. Try Original audio if the processed output sounds worse. Music mode emphasizes the vocal band but does not separate vocals, remove every noise, or guarantee exact lyrics. Whisper file inference is an optional alternative; its music profile disables speech-only VAD and prior-text conditioning, and uses a slightly wider beam. This optional mode was not inference-tested in this upgrade. Live microphone capture retains browser echo cancellation, noise suppression and automatic gain options.

Whisper download retries retain partial files in the data directory. Existing incomplete model directories are archived before replacement; valid existing models are retained. The download is not usable until its required model/config/tokenizer files exist. Runtime install supports only fixed packages and binary wheels; use the project virtual environment. On a Python/platform with no compatible wheels, use Python 3.12 and retry. Corporate TLS errors require trusted CA configuration, not disabling verification. Other benchmark providers remain discovery-only unless an adapter is implemented.

## Daily workflow

- Live transcription: native server-side PCM streaming, partial and finalized text, audio processing preferences, copy/export and timing view. Allow microphone permission and use localhost or HTTPS.
- Audio files: upload media, choose language/model, see transcript.
- History: server filters, 50 items per load, cursor-based infinite scroll, fixed header and full transcript detail. Select up to 500 loaded records across batches; export full text as JSON or TXT, or confirm bulk deletion.
- Models: download/load/unload/verify/delete official model packages, compatible language choices, auto language detection from installed models. Model list is finite and all rows can be viewed within the fixed scroll region.
- Sessions: active inference monitor. API keys: create, disable, re-enable or permanently revoke transcription-only client credentials. Disabled keys cannot authenticate new requests. Existing open WebSocket sessions are not terminated by disabling a key.
- Dashboard: database-wide history counts and durations, language split, model inventory, active/inactive client credentials, resources and inference slots.
- API playground: request editor, code snippets and response panel. Swagger at `/docs`.

See [API reference](docs/API.md) and [upgrade and validation](docs/RELATIONAL_UPDATE.md).

## Project layout

```
backend/       API, registry, native binding, recognition, persistence
registry/      One-time seed definitions and native artifact metadata
frontend/      React + TypeScript + Vite + Tailwind, compiled UI
engine/        Native source/build materials
scripts/       Setup, native build, local run
tests/         Regression and integration checks
docs/          API and validation notes
.vscode/       Separate debug launch targets
data/          Runtime database, settings and models (not bundled)
```

This starter release intentionally omits Docker, Hugging Face deployment, and standalone client examples. Use the API playground or Swagger while developing; deployment assets can be added when needed.
