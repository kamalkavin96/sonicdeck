# Workspace update 1.2.0

## Verification

- TypeScript and Vite production build with Tailwind CSS 4.
- Chromium headless viewport test at 1440×900, 1280×720 and 1024×768 across all nine pages: document height equals viewport, live/audio left and right panels align, list panels fill available workspace.
- History: seeded 1,000 isolated SQLite records, fetched 20 cursor pages of 50, unique deterministic IDs, verified counts, search/language filters, preview and full detail, legacy latest-200 endpoint, invalid cursor and limit.
- Browser: automatic second history batch when scrolling, sticky header, search, theme switching, server settings save; no uncaught browser errors.
- API: admin-only settings/history, validation, persistence, dynamic session limits, history save toggle, no startup credentials in settings response.
- Real Linux native engine: English REST file recognition, automatic English language detection, PCM WebSocket partial/final/language/completed events, session cleanup and client auth.
- The updater is designed to retain .env, database files, models, native binary and virtual environment. Old examples and container deployment files move to its timestamped backup, not permanently deleted.

## Not re-tested in this update

Apple Silicon/macOS runtime, Windows, PostgreSQL, real physical browser microphone, Tamil recognition with fresh Tamil audio, every model download, concurrent load stress test and public deployment. The native implementation is preserved. Desktop panes align; narrow/mobile layouts stack and scroll inside the workspace. At very short heights the left capture controls can scroll independently so every setting remains reachable.

## Regression tests

```bash
PYTHONPATH=. .venv/bin/python tests/workspace_api.py
APP_API_KEY=... .venv/bin/python tests/integration.py
cd frontend && npm ci && npm run build
```

The first test creates an isolated temporary database. The second needs a running local backend, FFmpeg with flite or AUDIO_WAV, and installed English + auto models.
