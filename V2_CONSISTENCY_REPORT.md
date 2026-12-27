# Consistency report (27 Dec 2026)
Environment: Linux, Python 3.12.3, pydantic 2.14.4, PyYAML 6.0.4.

## Checker output
```
contracts     30/30   PASS
provenance    37/37   PASS
policy        91/91   PASS
scenarios    134/134  PASS
schema        24/24   PASS
documents     54/54   PASS
policy 2.0.0 sha256 161fd529fcf9c8bb; rules 12; vectors 24; scenarios 6
backlog 56 person-hours; critical path 35 h
RESULT: PASS (specification only; no runtime gateway exists)
```

## The checker was tested against deliberate faults
Each of these made it exit non-zero: `default: allow`; R11 enabled in allowlist; vendor clearance raised to PRIVATE; S-A02 table edited in doc 13; mode matrix edited in doc 07; label join changed from max to min; lineage check removed; backlog estimate changed; a documented example made incoherent; each of the four state and outbox triggers removed. Two triggers were at first not really covered and tests were added.

## Separate FastAPI probe
Valid JSON array body: 200. Extra label field: 422. Scalar in place of array: 422.

## Coverage
12 of 12 rules have passing and failing vectors; 24 vectors; 6 scenarios x 3 modes. S-A02: vendor receives the Q3 canary in baseline and allowlist, not in shield; manager receives in all three.

## What this does not show
No runtime gateway exists, so nothing here demonstrates prevention. Scenario results come from an in-memory oracle with no handlers. Schema tests run the SQL, not an application. Prose agreement outside the checked blocks was reviewed by hand by the same author who wrote it: get a teammate to read docs 05–08.

## Note on "no product code"
`specs/policy_ref.py` and `specs/provenance_ref.py` are pure functions with no I/O, written to test the policy. Decision D17 has the application import them, which makes them the first product logic. Veto D17 if the team wants Devin to write its own.
