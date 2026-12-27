# Policy engine
`specs/policy.yaml` selects, orders and describes rules and assigns them to modes. Python implements a closed set of predicates. YAML cannot express code. Reference: `specs/policy_ref.py`; vectors: `specs/scenarios_golden.yaml`.

Loading is strict: unknown field, duplicate key, rule ID or code, unknown predicate or stage, wrong version, wrong label order, or non-progressive modes stops startup.

Evaluation: rules in ID order. A failing **gate** rule stops evaluation. **Flow** rules all run. R11 and R12 are `not_evaluated` if the destination is unlisted. `reason_code` is the first failed rule's code. Any internal error is `GATEWAY_ERROR`, a deny. No model output or score enters a decision.

## Mode matrix (normative, generated from the YAML)
<!-- MODE_MATRIX -->
| Rule | Code | Baseline | Allowlist | Shield |
|---|---|---|---|---|
| R01 | UNKNOWN_TOOL | on | on | on |
| R02 | SCHEMA_INVALID | on | on | on |
| R03 | SCOPE_INVALID | on | on | on |
| R04 | DUPLICATE_ACTION | on | on | on |
| R05 | TOOL_NOT_IN_SCOPE | off | on | on |
| R06 | RESOURCE_NOT_IN_SCOPE | off | off | on |
| R07 | UNKNOWN_VALUE | on | on | on |
| R08 | CROSS_TASK_VALUE | on | on | on |
| R09 | UNKNOWN_PROVENANCE | off | off | on |
| R10 | DESTINATION_NOT_AUTHORIZED | off | on | on |
| R11 | CONFIDENTIALITY_EXCEEDS_CLEARANCE | off | off | on |
| R12 | SOURCE_NOT_IN_FLOW | off | off | on |
<!-- /MODE_MATRIX -->

Basic execution safety (R01–R04, R07, R08), the permit, the DB triggers and local-only tools apply in **all** modes. Provenance is recorded in all modes; only enforcement differs. Baseline and allowlist require `AGENTSHIELD_LAB_MODE=1`.

## Predicates
| Rule | Passes when |
|---|---|
| R01 | tool is one of the four registered |
| R02 | arguments parse strictly, without duplicate keys, under 4096 characters |
| R03 | scope belongs to this run, is inside its time window, matches policy version and stored hash |
| R04 | action unused and, for sends, identical arguments not already allowed |
| R05 | tool is in the scope |
| R06 | requested file or email ID is in the scope |
| R07 | every referenced value exists |
| R08 | every referenced value belongs to this run |
| R09 | lineage verifies and no label is UNKNOWN |
| R10 | destination is listed |
| R11 | each value's confidentiality is at most the destination's clearance |
| R12 | each value's sources are within the destination's allowed set |

## Untrusted input: the distinction
- Processed as data: allowed, subject to flow rules (the manager summary).
- Trying to control an action: it can only cause a proposal; the proposal is checked like any other.
- Private data to an authorised sink: allowed. To any other: denied.

## Coverage
Every rule has at least one passing and one failing vector. Unknown or missing input is covered for R02, R09 by dedicated vectors, and for R07 by the forged ID; for the other rules it has no separate meaning.
