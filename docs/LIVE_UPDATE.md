# SonicDeck 1.6.1 continuous playback hotfix

Requires SonicDeck 1.6.0. Stop backend/frontend and apply updater, then restart. No new dependencies, database migration or Rust rebuild.

The previous 20-second segmentation and concurrent native review jobs are replaced with five-second cores and one-second context, a two-second preview if idle, serial native decoding, and bounded active-blank streaming retries. The native source has a 20-second forced-cut path and dynamically drops streaming when CPU processing falls behind; this is relevant to the reported issue but the exact linked video was unavailable for reproduction. Browser tab audio capture, raw microphone option, stereo downmix, missing-input timeline preservation, visible gap/quiet indicators and optional local first-90s WAV diagnostic are included.

Validated on Linux:
- 60 seconds of real-time paced synthetic English speech with pink noise: 12 final sections, 11 previews, maximum pending 6.6s; sections 20–25/25–30/30–35/35–40 delivered at 26.2/31.2/36.3/41.2 seconds (before stop). This is not a word-error-rate benchmark.
- Deterministic sample audit, simulated native error at 20s, recovery, unrecognized section at 30s, no sample skip, duration and cleanup.
- Actual English REST and legacy WebSocket integration, automatic language detection.
- AudioWorklet 16/44.1/48 kHz resampling, right-channel stereo downmix and missing-input silence.
- TypeScript and Vite build.

Not tested: exact YouTube clip, Chrome tab sharing on the user's Mac, real Tamil/mixed-language speech, multi-hour sessions. A low-energy or noisy input may still be unrecognized. The optional browser diagnostic helps establish whether the captured input has missing/suppressed audio. No guaranteed zero word errors.
