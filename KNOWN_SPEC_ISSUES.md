# Known specification issues (V2 review)

Tracked engineering blockers from the independent V2 review. `specs/` is frozen
during implementation; each item must be resolved (spec amendment approved by the
team, or an explicit documented interpretation) before its dependent task starts.
None of these block T01.

| # | Issue | Blocks | Status |
|---|-------|--------|--------|
| 1 | ExecutionPermit action_id and expiry binding | T07 (dispatcher), T06 (tools) | mitigated in app layer (db.PERMIT_CONSUME_SQL, T02); normative spec change still open |
| 2 | Correct success/failure audit evidence messages | T07 | open |
| 3 | Append-only protection for execution events and mock outbox | T06, T07, T09 | mitigated in app layer (db append-only triggers, T02); normative spec change still open |
| 4 | Resource-type validation | T05/T07 (scope and dispatch) | open |
| 5 | Safe handling of unhashable contract inputs and nested immutability | T02/T03 (contracts usage) | open |
| 6 | Updated live-model quota assumptions | T12 | open |
| 7 | Additional R12-only source-to-sink evaluation scenario | T10/T11 | open |

Notes:

- Items 1 and 3 are database/permit invariants: they must be corrected before the
  dispatcher and tool-execution implementation (T06/T07) is approved.
- Item 6 must be re-checked against the real provider quota before T12.
- Item 7 extends the golden corpus; held-out authorship rules still apply.
- Dossier page 12 remains unread (release gate); re-check before T07.
