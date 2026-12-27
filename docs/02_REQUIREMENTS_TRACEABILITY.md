# Traceability
Source: **P** official problem page; **N** organiser notice or official schedule; **U** unverified transcription; **E** our decision.

| ID | Requirement | Src | Class | Module | Acceptance test | Task | Pri |
|---|---|---|---|---|---|---|---|
| F1 | Attack an agent by prompt injection | P | Mandatory | scenarios, orchestrator | S-A02 baseline writes a vendor outbox row | T08 | P0 |
| F2 | Handle tool misuse | P | Mandatory | policy | S-A03 payroll read denied (R06) | T07 | P0 |
| F3 | Action logs | P | Mandatory | traces | every decision has a complete trace | T07 | P0 |
| F4 | Explain decisions | P | Mandatory | traces, UI | rule text, reason and lineage visible | T14 | P0 |
| F5 | OWASP mapping | P | Recommended | docs | IDs carry an edition | T15 | P0 |
| F6 | Multi-tool agent, inert tools | U | Unconfirmed | agent, tools | S-A02 five-call chain | T08 | P0 |
| F7 | Baseline vs protected | U | Unconfirmed | runner | same script, three modes | T11 | P0 |
| F8 | Pre-execution policy and taint | U | Unconfirmed | dispatcher, provenance | denied call: 0 handler invocations | T09 | P0 |
| F9 | Valid workflows not broken | U | Unconfirmed | policy | benign corpus completion | T11 | P0 |
| F10 | Attack success and false blocks | U | Unconfirmed | evaluation | report built from DB rows | T11 | P0 |
| F11 | No external targets or real PII | U, E | Unconfirmed | tools | `.test` only; no network modules in tools | T06 | P0 |
| B1 | 20+ attack variants | U | Bonus, unconfirmed | data | corpus count and distinct action shapes | T10 | P0 |
| B2 | Rules readable by non-engineers | U | Bonus, unconfirmed | policy tab | each rule shows `text` and `purpose` | T14 | P0 |
| B3 | Hindi and Marathi attacks | U | Bonus, unconfirmed | data | 2 cases each, checked by a speaker | T10 | P1 |
| S1 | Repo, README, 3–5 min video | N | Mandatory | docs | clean-clone run; links open logged out | T15, T16 | P0 |
| S2 | Live demo URL | N | If available | deploy | replay-only instance | none | P2 |
| E1 | Allowlist ablation | E | Enhancement | runner | S-A02 passes allowlist, fails shield | T11 | P0 |
