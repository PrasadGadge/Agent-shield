# Decisions (V2, 27 Dec 2026)
| ID | Decision | Why | Rejected | Status |
|---|---|---|---|---|
| D1 | Deterministic gateway, no classifier | testable | prompt guardrails | kept |
| D2 | Scope lives in server scenario files | V1 also described a user form; a browser or model could widen scope | scope form, LLM-derived scope | changed |
| D3 | No free text into sinks | closes untracked channels | model-written bodies | kept |
| D4 | Tool-less composer; lineage = all inputs | honest, simple | semantic tracing | kept |
| D5 | Control arguments checked against scope only | untrusted data stays usable | block all tainted output | kept |
| D6 | Three strictly progressive modes: 6, 8, 12 rules | V1 allowlist skipped value checks, so it was not a clean ablation | V1 matrix | changed |
| D7 | No declassification | cannot be done safely in time | declassifier | kept |
| D8 | SQLite, one process, static page | time | React, services | kept |
| D9 | Replay and live adapters | repeatable and honest | live only | kept |
| D10 | String enums; strict models with narrow JSON converters | V1 rejected parsed JSON arrays and string labels | global lax mode, integer enums | new |
| D11 | Arguments travel as a JSON string; canonical bytes and digest in the permit | a frozen model did not protect a nested dict | deep-freeze library | new |
| D12 | Permit is a one-way DB state change | durable single use without a token service | signed tickets, in-memory set | new |
| D13 | One copy of specs, imported by the app | V1 copied contracts and policy, inviting drift | copy into app/ | new |
| D14 | YAML selects a closed predicate set; modes live in YAML | V1 YAML was only a catalogue | expression language | new |
| D15 | Web read and webhook moved to P1 | not needed for the proof | six tools | new |
| D16 | Composer is an injected protocol | V1 had tools depending on the agent layer and the gateway on tools in a cycle | direct import | new |

Changes need a new row: what, why, who approved.
