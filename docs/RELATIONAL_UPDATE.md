# SonicDeck 1.5 upgrade and validation

Stop backend and frontend. Run the standalone updater in your project directory. It installs a prebuilt React dashboard, replaces tracked backend/seed files, and archives known obsolete deployment examples and previous update docs. It never installs packages or downloads weights. Start the backend with ./run.sh.

Database migration runs on first startup. SQLite copies the committed database into .backups/registry-v1.4-*.db before removing legacy JSON definition tables. This is a private database backup: restrict access. PostgreSQL users must take a pg_dump before startup. Source rollback alone cannot downgrade the migrated database. To downgrade, stop the app, restore the old source and the pre-migration database; later database changes would be lost.

Restore defaults merges missing entries. Existing custom records and incompatible cached IDs are left unchanged. Registration deletion retains files; delete weights separately before removing registrations if you intend to reclaim storage. Native provider deletion disables native inference until restored.

Tested on Linux with Python 3.12 and real compiled TinyASR:
- SQLite V1.4 migration, old-table removal, relational foreign-key integrity, one-time import, custom records and deleted default preservation.
- Confirmed cascade and restore, authorization, historic provenance retention and history search.
- Existing 1,000-item cursor pagination and dashboard, bulk export/deletion, keys and provider guard tests.
- FFmpeg raw / speech / noisy / music filters with synthetic noisy speech.
- Real English REST and automatic language selection, WebSocket partial/final/completed events, actual model provenance in results and saved history.
- TypeScript compilation and Vite production build.

Not validated: macOS-specific execution of this update, PostgreSQL migration against a live server, actual external Whisper downloads/inference in this test environment, new Tamil audio recognition, real song transcription accuracy, browser microphone or visual layout on a Mac. Filters are not source separation. No perfect transcription guarantee. Native live streaming remains unchanged.
