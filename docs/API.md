# TinyASR service API v1

Base: `http://localhost:7860/api/v1`. For public hosts use HTTPS/WSS. REST requests require `X-API-Key`, except health. Admin keys allow model, session, history and API-key management; client keys allow transcribing and read-only health/status/languages/models. Swagger `/docs` exposes the REST contract.

| Method | Path | Role |
|---|---|---|
| GET | /health | public |
| GET | /status | authenticated |
| GET | /languages | authenticated |
| GET | /models | authenticated |
| POST | /models/{id}/{action} | admin; package ID from /models; action download/load/unload/verify/delete |
| POST | /transcribe | authenticated; multipart file + language + optional model_id |
| GET | /sessions | admin |
| GET | /transcriptions | admin; legacy compatibility, latest 200 |
| GET | /transcriptions/page | admin; cursor/history filters |
| GET | /settings | admin; runtime values and non-secret startup status |
| PUT | /settings | admin; replace validated runtime settings |
| GET | /transcriptions/{id} | admin |
| DELETE | /transcriptions/{id} | admin |
| GET | /keys | admin |
| POST | /keys | admin; `{"name":"Example"}`; one-time plaintext key |
| DELETE | /keys/{id} | admin |

## WebSocket `/api/v1/ws/transcribe`

One connection = one recognition session. Native clients can authenticate via `X-API-Key` upgrade header; browser clients send `api_key` in the first JSON message. Do not put keys in query strings. The first message must arrive in ten seconds.

```json
{"type":"start","api_key":"YOUR_KEY","language":"en","sample_rate":16000,"channels":1,"encoding":"pcm_s16le"}
```

Optional `model_id` selects a specific compatible speech package. With `language:auto`, detection is restricted to that package’s supported languages. Omit it for automatic package selection. `/models` returns package IDs, language lists, file sizes, native state, active leases and operation progress. `/languages` lists selectable language IDs with installed/loaded status.

`ready` confirms model/session initialization. For `auto`, the selected language is determined after audio arrives. Do not transmit until ready; a cold model download can take time.

Binary messages are raw 16-bit signed little-endian mono PCM, 16 kHz, no WAV header. Recommended packet size 3,200 bytes (100 ms), max 32,000 bytes, even byte count. Server spools accepted audio independently of native processing, bounded by the configured audio duration. Monitor the outgoing queue and server progress. Send regularly; 60-second idle timeout. `{"type":"ping"}` gets `{"type":"pong"}`. Send `{"type":"stop"}` when done, wait for `completed` before closing.

## Events

- `ready`: `{type,session_id,language}`.
- `language`: auto-selected `{type,session_id,language,confidence,fallback}`. Confidence restricted to languages in installed packages (English/Tamil fallback if none).
- `partial`: `{type,session_id,words,text,transcript}`. Replace the previous partial entirely. `transcript` contains only committed words so far.
- `final`: `{type,session_id,words,text,transcript}`. A native commit of newly finalized words, `transcript` contains all committed words. Replace your full committed display with `transcript` and clear partial.
- `replace`: `{type,session_id,words,transcript}`. Supports native whole-transcript replacement (e.g. optional paragraphing; paragraph model not enabled in this release).
- `eou`: native end-of-utterance diagnostic with `at` and `p`.
- `completed`: `{type,id,language,source,seconds,words,text}`. Final session result, saved only if enabled; server closes normally after sending.
- `error`: `{type,message}`; server closes the connection.

Timed words contain `text`, `start`, `end` in seconds; optional `join:true` means no space before that word. Recognition output is not guaranteed to match the input exactly. A graceful stop drains accepted audio and review before saving. When history is enabled, an interrupted connection can also save the accepted prefix, marked as interrupted. Unreceived audio cannot be recovered.

REST error codes: 400 invalid request/audio, 401 invalid key, 403 admin required, 404 missing resource, 409 model in use, 413 upload limit, 429 capacity reached, 503 native engine/download/inference problem. See server logs for diagnostics. WebSocket error messages follow accepted handshake; invalid origins are rejected before acceptance.


## History pagination (1.2)

`GET /api/v1/transcriptions/page?limit=50&search=hello&language=en&source=file` requires an admin key. Omit filters to return all records. The response contains `items` (500-character previews and text_length), `next_cursor` (opaque or null), `total` and `all_total` (counts on the first request, null on subsequent requests). Send the returned cursor with the same filters to obtain the next page. Limit 1–100. Fetch /transcriptions/{id} for full text and words. New records appear on refresh.
 
## Settings

`GET /api/v1/settings` returns `values`, database type, installation paths, active bind address/port and restart status. `PUT /api/v1/settings` accepts the complete values object with validated bounds. Secrets and database URL are never returned. Host/port need a process restart; thread count applies on next model load. Other limits apply to new requests/sessions, and the history toggle controls saving at completion. Settings persist in `data/settings.json`.


## SonicDeck 1.3
- GET /dashboard (admin): language/source history counts and duration, client key totals/active/inactive, native + optional model inventory, session capacity and activity.
- PATCH /keys/{id} (admin): {"active": false} disables future authentication; true reenables. DELETE remains permanent revocation. Existing keys start active and existing open WebSocket sessions continue.
- POST /transcriptions/bulk/delete (admin): {"ids":["id1","id2"]}, up to 500 unique selected IDs; returns deleted count.
- POST /transcriptions/bulk/export?format=json|txt (admin): same selection; streaming full-text JSON (including word timings) or plain text export. Not limited to history previews.
- GET /providers: optional local Whisper packages and benchmark discovery families.
- POST /providers/whisper/{id}/{action} (admin): download, load, unload, delete. Model ID is tiny, base, small, large-v3 or turbo. Optional runtime must be installed for download or load. No arbitrary repository URL is accepted.
- POST /transcribe: optional multipart provider=whisper, model_id=<downloaded Whisper ID>, language=auto|supported language. Default remains tinyasr. Returns provider/model_id metadata for file requests. WebSocket accepts only tinyasr.

All routes above use the /api/v1 prefix. Model inventory includes native TinyLID and five optional Whisper variants, not discovery-only entries.


## SonicDeck 1.5 — relational registry

All registry endpoints require the admin key. Paths below are prefixed with /api/v1.

- GET /registry: providers, models, supported languages, native artifact choices, schema version.
- POST /registry/providers: {"id":"my-whisper","name":"My Whisper","adapter":"whisper"}; discovery is also supported.
- POST /registry/models: {"id":"my-tiny","provider":"my-whisper","name":"My Tiny","repository":"Systran/faster-whisper-tiny","revision":"","languages":["en","ta"]}.
- DELETE /registry/providers/{id}?confirm=true: cascade model registrations and model-language mappings. Retain downloaded files and history.
- DELETE /registry/models/{id}?confirm=true: remove the model registration and its mappings only.
- GET /registry/seed-options: available bundled default provider IDs and model counts.
- POST /registry/restore: {"provider_id":"tinyasr","confirm":true} restores one provider; {"confirm":true} restores all missing seed entries. Existing custom entries are preserved.
- GET /audio/profiles: authenticated list of file processing presets; POST /transcribe accepts multipart audio_profile (raw, speech, noisy, music).
- New response metadata: provider, provider_id, provider_name, model_id, model_name, model_artifact, model_revision, audio_profile. WS ready supplies resolved manual model; auto detection's language event supplies resolved model; completed contains snapshot. History list/detail/export includes it; /transcriptions/page accepts model_id and search matches model/provider names.

Native streaming remains TinyASR. Optional Whisper is file-only; other integrations are discovery-only. Older history model fields are null.


## SonicDeck 1.8.0 — immediate drafts and evidence-gated correction

Protocol 1 still delivers partial/final/replace events and progress. Protocol 2 sends compact updates for individual segments.

```json
{"type":"start","api_key":"YOUR_KEY","language":"ta","model_id":"ta","protocol":2,"review":true,"sample_rate":16000,"channels":1,"encoding":"pcm_s16le"}
```

- `review` defaults to true, selecting deferred full-context correction (beam 4); false finishes each rolling native streaming core without correction. Drafts use beam 1, feeding 200 ms PCM batches while capture continues.
- `ready.segment_seconds` is 5. Each five-second core has up to two seconds of adjacent correction context (one-second left context for live drafts); the last core may be shorter. Read the value from ready, do not hard-code old 20-second intervals.
- `segment`: stable segment_id, start/end seconds, text, partial, and status: draft, pending, reviewed, retained, final, quiet, unrecognized. Replace only the corresponding segment. Pending means the live core is closed and awaiting correction. Quiet means low energy and no recognized words; unrecognized means active audio returned no words after a fresh short streaming retry. These are not speech-presence or accuracy guarantees.
- `progress`: received_seconds, processed_seconds, reviewed_seconds, pending_seconds, review_failed, retained_segments, review_enabled, recognition_gaps, rescued_segments, preview_seconds.
- `completed` contains authoritative final words/text, actual model artifact/provider and accepted-audio coverage. Wait after stop even if decode is behind. Capture_complete indicates whether accepted audio was successfully traversed, not whether every word was recognized.
- Model/language auto-detection is resolved once; pinned models restrict detection candidates. Legacy history and provenance schema are unchanged.

The live and correction lanes use independent native handles against the leased model. The global correction semaphore limits correction concurrency; reviews defer when live decoding falls behind. Accepted audio is spooled independently. No model Rust rebuild is needed. Rolling five-second sessions avoid the 20-second forced-cut path; a short streaming retry is used on active blank sections. Server raw audio is temporary. Browser tab capture is local user-selected audio, not a server URL download.

### Optional mixed-language correction

Set `review_model_id` to the ID of an installed multilingual Whisper model (for example `small`) and `review: true` in the start message. TinyASR remains the primary real-time engine. Unavailable, non-Whisper, or incompatible correction models are rejected before ready; no download occurs from this API. The correction model is pinned by lease until all review work completes. The selected runtime must implement faster-whisper's multilingual sequential transcription parameter. No API key to an external inference provider is needed.

Ready/language/completed and history contain `review_model_id`, `review_model_name`, `review_model_artifact`, `review_model_revision`, and `review_provider_name` alongside primary model provenance. Progress/completed/history include `multilingual_sections` (sections actually changed by Whisper) and `multilingual_failures`. These are operational counters, not accuracy scores. On failure native text is retained. Native-only correction remains the default. Auto native language detection still selects one language for the whole session.

## SonicDeck 1.9.0 — pause/resume and linked continuation

After ready, send {"type":"pause"} only after flushing the final pre-pause PCM packet.
Server responds with {"type":"paused","received_seconds":...}. Do not send binary
audio while paused; doing so terminates the capture as a protocol error. Send
{"type":"resume"}, wait for {"type":"resumed"}, then resume PCM. Commands are
idempotent. Stop is valid while paused. No synthetic silence is added; timestamps
refer to accepted audio, not wall time. The existing recording wall-clock limit
continues to apply during a pause. Completed review cores can catch up; a partial
core is finalized by stop or continues on resume.

To begin a new capture linked to an old saved live transcript, include
`continuation_of` with that transcript ID in start (admin key required). New
session ID and model provenance remain independent; old text is not overwritten.
The additive history table stores the parent relationship; deletion of an old
parent preserves the child and nulls the link. GET /api/v1/transcriptions/{id}/chain
returns up to 50 parts in chronological order (admin). UI combines text for
copy/TXT, exports JSON with per-part provenance, and word-timing view refers to
the current part. For unsaved history, start a new recording instead.

Hybrid reviewer is attempted first; confident candidate words are reconciled
against the draft and native re-review is reserved for an unusable/error result.
Whisper conflicting substitutions require confidence >=0.85 (heuristic); insertion
threshold remains 0.72. The native draft lane remains independent.
