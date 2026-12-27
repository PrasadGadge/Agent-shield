# Tests
**`python specs/check_spec.py` checks the specification only.** It proves nothing about a runtime.

Invariants, asserted with a spy on each handler and by reading the DB:
- DENY implies handler call count 0 and no side-effect row.
- A handler call implies a committed ALLOW row whose permit was consumed exactly once.

| Group | Cases | Task |
|---|---|---|
| unit | joins; lineage; 24 vectors against the real engine; schema rejections; state triggers | T02–T04 |
| integration | S-A02 in 3 modes; S-A01, S-A03, S-B01–03; private derived value to low sink; handler raises; restart and recovery | T07, T08 |
| adversarial | forged, missing, cross-task and cyclic lineage; UNKNOWN source; tampered and expired scope; unknown tool; duplicate keys; oversize; same action concurrently; identical send; reused, expired or mismatched permit; direct handler call; broken policy file; failure injected at T1, T2, T3; crash between T1 and T2; import-boundary AST test | T09 |
| failure | model timeout, 429, malformed output: no dispatch; loop stops at 8 | T12 |
| web | extra request fields rejected; lab modes refused without flag; no `innerHTML` | T13, T14 |

Every security bug gets a failing test in `tests/regression/` before the fix. Manual: fresh-clone run and secret scan of history.
