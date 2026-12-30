# TinyASR Studio 1.2 — local workspace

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

## Daily workflow

- Live transcription: native server-side PCM streaming, partial and finalized text, audio processing preferences, copy/export and timing view. Allow microphone permission and use localhost or HTTPS.
- Audio files: upload media, choose language/model, see transcript.
- History: server filters, 50 items per load, cursor-based infinite scroll, fixed header and full transcript detail. Export loaded previews is explicitly a preview export, while row export returns complete text.
- Models: download/load/unload/verify/delete official model packages, compatible language choices, auto language detection from installed models. Model list is finite and all rows can be viewed within the fixed scroll region.
- Sessions: active inference monitor. API keys: create/revoke transcription-only client credentials.
- API playground: request editor, code snippets and response panel. Swagger at `/docs`.

See [API reference](docs/API.md) and [workspace validation](docs/WORKSPACE_UPDATE.md).

## Project layout

```
backend/       API, native binding, recognition, persistence
frontend/      React + TypeScript + Vite + Tailwind, compiled UI
engine/        Native source/build materials
scripts/       Setup, native build, local run
tests/         Regression and integration checks
docs/          API and validation notes
.vscode/       Separate debug launch targets
data/          Runtime database, settings and models (not bundled)
```

This starter release intentionally omits Docker, Hugging Face deployment, and standalone client examples. Use the API playground or Swagger while developing; deployment assets can be added when needed.
