# SonicDeck 1.6 long-form live update

Stop the existing backend and frontend, run the standalone updater from the SonicDeck 1.5 project root, and start ./run.sh. No new pip/npm installation, Rust rebuild or model downloads are required. The existing database is extended by one additive transcript_live_metrics table on startup. History records from 1.5 already have the artifact snapshot; earlier rows without one cannot be reconstructed. The source rollback retains the additive table (old code ignores it).

Tests:
- Deterministic 45 seconds of PCM: exact byte sequence, three overlapping windows, injected review failure retaining the draft, duration limit and spool cleanup.
- Real native 85-second synthetic English speech burst: all received audio decoded and reviewed; five text sections, ordered word times, exact model package and saved history; 82 seconds peak backlog in first run.
- Accepted 8-second prefix persisted after client disconnect with capture_complete=false.
- Native legacy REST and WebSocket integration, auto language detection, partial/final/replace events, history provenance.
- Existing registry migration, 1,000-row history, dashboard, API key, bulk exports and worklet tests.
- Vite production build and TypeScript checking.

Test environment: Linux with installed native TinyASR library and English package. Not an accuracy benchmark. No claim of zero recognition errors. Real meetings with multiple speakers, Tamil speech, macOS microphone capture, multi-hour recordings, and live PostgreSQL were not tested. Temporary PCM is limited by configured maximum session duration (default 3600 seconds), ~115 MB per hour per session. An abrupt server process/disk failure or unreceived network packets are not recoverable by this pipeline. Model switches are intentionally disabled while recording.
