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
src/pricing.py --> USD and IDR estimate ---------------------+
                                                              |
VS Code workspaceStorage / globalStorage                     |
      | chatSessions/*.json and state.vscdb                  |
      v                                                       |
src/watcher.py --> hash/deduplicate + tiktoken estimates -----+
      |                                                       |
      +---------------------------> src/database.py --> logs (SQLite)
                                             |             |
                                             v             v
                                         src/tray.py    cli.py (Rich)
```

`ProxyEngine` owns an aiohttp client session and serves requests on a dedicated
background thread. The only upstream hosts are selected by the first URL path
segment (`openai`, `anthropic`, `gemini`, or `openrouter`); clients' credentials
are forwarded but not persisted. SSE chunks pass directly to the client while
usage events are inspected incrementally.

SQLite's `usage` table stores one row per API request: UTC timestamp, provider,
model, input/output token counts, estimated USD/IDR cost, and latency in
milliseconds. Version 1.1.0 adds a canonical `logs` table and migrates existing
`usage` rows once; proxy writes are mirrored for compatibility, while watcher
rows use an idempotent `source_key`. Timestamp indexes support daily/monthly
aggregates and the CLI history. `watcher_state.json` stores file signatures and
message/turn hashes, never prompt or response text.

On the watcher's first run, existing session content is used as a baseline and
not counted. Subsequent changes to session JSON files and JSON-valued VS Code
`ItemTable` entries are parsed locally. Assistant responses are held until
their text remains unchanged for a short settling period, then prompt and
response token counts are estimated with `tiktoken`.
