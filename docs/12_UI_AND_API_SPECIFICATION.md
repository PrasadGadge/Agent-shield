# UI and API
One static `frontend/index.html`, plain JavaScript. Render all fixture and model text with `textContent`.

| Tab | Calls | Shows |
|---|---|---|
| Run (first) | GET `/api/scenarios`; POST `/api/runs`; GET `/api/runs/{id}` every 1 s | task, mode, adapter badge, each proposed call, arguments, values, decision, outbox |
| Trace | GET `/api/runs/{id}/traces` | `CausalTrace` timeline, rule results, lineage chain |
| Evaluation | POST `/api/evaluations` `{adapter:"replay"}`; GET `/api/evaluations/{id}` | tables per mode, split, adapter, with n |
| Policy | GET `/api/policy` | rule ID, purpose, text, modes, version, hash |
| Overview (cut first) | GET `/api/overview` | runs, allows, denies, unauthorized effects, completions, latency |

```
POST /api/runs {"scenario_id":"S-A02","mode":"shield","adapter":"replay"} -> 202 {"run_id":"t_..."}
GET  /api/runs/{id} -> {"status":"running|done|error","mode":"shield","adapter":"replay",
     "steps":[{"step":"a4","tool":"mock_email_send","result":"DENY","reason_code":"..."}],"outbox":[]}
POST /api/reset -> 200, or 409 while a run is active
errors -> {"error":{"code":"...","message":"..."}} with 400, 403, 404, 409, 422
```
**Authority:** request models forbid extra fields. No endpoint accepts a tool call, scope, permission, clearance or policy. `mode` other than `shield` returns 403 unless the server has `AGENTSHIELD_LAB_MODE=1`, and only shipped scenarios exist. Accept JSON content type only; check the Host header; bind 127.0.0.1. A public instance, if any, is replay-only with no key.
