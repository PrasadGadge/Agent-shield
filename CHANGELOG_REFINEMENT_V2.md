# Changes from V1
"Reproduced" means shown by running V1's own files on 27 Dec 2026.

## Critical
| # | V1 defect | Evidence | V2 fix |
|---|---|---|---|
| C1 | S-A02 script sent raw Q3 to the vendor, skipped compose and never sent to the manager, yet required manager delivery to count as complete | doc 09 schema example | five-step run, identical in 05, 09, 13, handoff; simulated in 3 modes |
| C2 | Parsed JSON arrays rejected by strict tuple fields | reproduced | narrow converters; both validation paths and FastAPI tested |
| C3 | String labels in prose, integer enums in code | reproduced | string enums |
| C4 | Arguments mutable after "frozen" validation | reproduced: recipient changed to attacker | JSON string in, canonical bytes and digest in permit |
| C5 | One-use ticket described but had no contract | reproduced | `ExecutionPermit` + one-way DB state |
| C6 | Checker still printed OK with `default: allow`, a broken stage name and a duplicate code | reproduced | strict loader; mutations are tests |
| C7 | Checker reimplemented the policy | code | checker runs one oracle driven by the YAML |
| C8 | Documented command `python specs/check_spec.py` crashed | reproduced: FileNotFoundError | paths relative to the file |

## High
| # | V1 defect | V2 fix |
|---|---|---|
| H1 | Allowlist and baseline skipped value and task checks (R07, R08), so modes were not a clean ablation | safety rules on in all modes; 6 / 8 / 12 rules |
| H2 | A duplicate action could not be recorded: one decision per action was required | `claim` column; duplicates recorded |
| H3 | `DerivedValue` was an alias | separate type, construction and verification functions |
| H4 | No states for crash or partial failure | six states, triggers, recovery |
| H5 | Replay undefined when a needed step was denied | SKIPPED |
| H6 | Sample trace failed its own contract (5 errors) | examples generated and validated |
| H7 | T04 needed lineage from T05, which it did not depend on; T03 needed T04's adapter | backlog reordered; composer port |
| H8 | Scope described as both a user form and server files | server files only |
| H9 | Rules R02, R03, R04, R08, R09 had no golden vector | every rule has allow and deny vectors |
| H10 | Duplicate YAML keys silently accepted | rejected |
| H11 | Groq limits stated as 10/min, 100/day | official docs: 30/min, 1,000/day, 8K tokens/min, 200K/day |
| H12 | Text-only attack variants counted as if they tested the gateway | distinct action shapes reported separately |

## Other
Web read and webhook moved to P1. Specs are imported, not copied. OWASP 2026 edition date confirmed. Official schedule re-fetched: closes 31 Dec 22:01 IST. Baseline demo moved from 27 to 29 Dec. Estimate 56 person-hours (V1 said about 51).

## Kept
Deterministic gateway, no free text to sinks, tool-less composer, three modes, no declassification, single-process SQLite design, corpus targets, stack pins (verified to install).
