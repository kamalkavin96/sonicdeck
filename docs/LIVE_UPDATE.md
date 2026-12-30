# SonicDeck 1.9.0 — recording controls and lower correction overhead
Requires 1.8.0. Stop backend and frontend before applying. Backup and rollback
included. A new additive relational history table is created on startup.
No native rebuild and no additional mandatory dependencies.

Features: worklet packet flush on pause, silence-free resume on same socket,
stop while paused, new recording, linked continuation from completed live or
saved History, independent model provenance per part, combined text export.
History must be enabled for persisted continuation. Chain endpoint capped at
50 parts; previous parent deletion leaves child transcript intact. Pause time
counts toward server wall-clock limit but not audio duration. A partial core
continues on resume or finalizes on stop.

Latency/accuracy: Whisper-first background review when selected, native fallback
on unusable or failed output; higher confidence threshold for substitutions.
Native-first live draft is unchanged. Memoized segment rows, memoized sorted
transcript and copy text, 250ms meter rendering, suppress unchanged draft events.
These changes reduce unnecessary work rather than promising precise recognition
or real-time performance on every machine.

Validation (Linux):
- Native pause/resume integration: accepted PCM duration equals processed and
  reviewed duration, continuation chain persisted and parent deletion safe.
- 60s paced synthetic English: first text 0.35s, 264 draft updates, 12 reviewed
  sections, 0.9s maximum backlog, all 20–40s active sections had drafts within
  deadline. Tested before final unchanged-event suppression tweak.
- Actual worklet algorithm: pre-pause partial packet preserved, pause samples
  excluded, resumed packet appended, resampling and stereo tests passed.
- Mock hybrid priority and fallback, native failure retention, mixed fusion,
  SQLite provenance and TypeScript/Vite builds.
- Not tested: real Whisper inference, real mixed Tamil-English speech, exact
  YouTube audio, browser microphone pause/resume on Mac, PostgreSQL or extended
  production load. No 100% accuracy guarantee.
