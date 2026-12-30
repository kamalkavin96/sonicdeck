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

Optional `model_id` selects a specific compatible package for a manual language. Omit it for automatic package selection, and do not set it with `language:auto`. `/models` returns package IDs, language lists, file sizes, native state, active leases and operation progress. `/languages` lists selectable language IDs with installed/loaded status.

`ready` confirms model/session initialization. For `auto`, the selected language is determined after audio arrives. Do not transmit until ready; a cold model download can take time.

Binary messages are raw 16-bit signed little-endian mono PCM, 16 kHz, no WAV header. Recommended packet size 3,200 bytes (100 ms), max 32,000 bytes, even byte count. Server applies bounded receive queue; clients should monitor their outgoing queue. Send regularly; 30-second idle timeout. `{"type":"ping"}` gets `{"type":"pong"}`. Send `{"type":"stop"}` when done, wait for `completed` before closing.

## Events

- `ready`: `{type,session_id,language}`.
- `language`: auto-selected `{type,session_id,language,confidence,fallback}`. Confidence restricted to languages in installed packages (English/Tamil fallback if none).
- `partial`: `{type,session_id,words,text,transcript}`. Replace the previous partial entirely. `transcript` contains only committed words so far.
- `final`: `{type,session_id,words,text,transcript}`. A native commit of newly finalized words, `transcript` contains all committed words. Replace your full committed display with `transcript` and clear partial.
- `replace`: `{type,session_id,words,transcript}`. Supports native whole-transcript replacement (e.g. optional paragraphing; paragraph model not enabled in this release).
- `eou`: native end-of-utterance diagnostic with `at` and `p`.
- `completed`: `{type,id,language,source,seconds,words,text}`. Final session result, saved only if enabled; server closes normally after sending.
- `error`: `{type,message}`; server closes the connection.

Timed words contain `text`, `start`, `end` in seconds; optional `join:true` means no space before that word. Recognition output is not guaranteed to match the input exactly. Only finished sessions are persisted. Abrupt disconnection releases native and server session resources but does not persist an unfinished transcript.

REST error codes: 400 invalid request/audio, 401 invalid key, 403 admin required, 404 missing resource, 409 model in use, 413 upload limit, 429 capacity reached, 503 native engine/download/inference problem. See server logs for diagnostics. WebSocket error messages follow accepted handshake; invalid origins are rejected before acceptance.


## History pagination (1.2)

`GET /api/v1/transcriptions/page?limit=50&search=hello&language=en&source=file` requires an admin key. Omit filters to return all records. The response contains `items` (500-character previews and text_length), `next_cursor` (opaque or null), `total` and `all_total` (counts on the first request, null on subsequent requests). Send the returned cursor with the same filters to obtain the next page. Limit 1–100. Fetch /transcriptions/{id} for full text and words. New records appear on refresh.
 
## Settings

`GET /api/v1/settings` returns `values`, database type, installation paths, active bind address/port and restart status. `PUT /api/v1/settings` accepts the complete values object with validated bounds. Secrets and database URL are never returned. Host/port need a process restart; thread count applies on next model load. Other limits apply to new requests/sessions, and the history toggle controls saving at completion. Settings persist in `data/settings.json`.
