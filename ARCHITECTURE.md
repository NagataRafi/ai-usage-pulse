# Arsitektur

```text
AI client / IDE
      |
      | HTTP + SSE (127.0.0.1:8787/{provider}/...)
      v
src/proxy.py -- fixed provider routing --> AI provider API
      |                                      |
      | parse usage JSON/SSE                 | response (stream forwarded)
      | fallback tiktoken                    v
      +------------------------------> AI client / IDE
      |
      v
src/pricing.py --> USD and IDR estimate
      |
      v
src/database.py --> data/usage.db (SQLite)
      |                         |
      v                         v
src/tray.py                 CLI Dashboard (planned v1.1.0)
```

`ProxyEngine` owns an aiohttp client session and serves requests on a dedicated
background thread. The only upstream hosts are selected by the first URL path
segment (`openai`, `anthropic`, `gemini`, or `openrouter`); clients' credentials
are forwarded but not persisted. SSE chunks pass directly to the client while
usage events are inspected incrementally.

SQLite's `usage` table stores one row per API request: UTC timestamp, provider,
model, input/output token counts, estimated USD/IDR cost, and latency in
milliseconds. A timestamp index supports daily and monthly aggregation and
preserves a stable data contract for the planned CLI Dashboard.
