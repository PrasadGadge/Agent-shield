# Threat model
## Assets
User task and scope; private documents; mock outbound channel; value and lineage registry; policy file; decision and trace rows; LLM API key and quota.

## Attacker
Can: write any text in emails and shared documents, so can steer the model to propose any tool with any argument string, including forged IDs.
Cannot: change code, policy, database, scenario files or environment; act as the server operator; reach the service over the network (bound to 127.0.0.1); compromise the model provider.

## Trust boundaries
```mermaid
flowchart LR
  S[Scenario files: server-owned] -->|trusted| G[Dispatcher: trusted]
  X[Email and file content] -->|untrusted data| A[LLM planner and composer: untrusted]
  A -->|proposal string only| G
  R[(Values and lineage)] --> G
  G -->|consumed permit| T[Mock tools and outbox]
  G --> L[(Decisions and traces)]
  B[Browser: scenario id, mode, adapter] -->|limited| G
```
**The model provider sees source content, including PRIVATE fixtures.** It is a sink we do not police. Use synthetic data only and say so.

## Attack tree: private data reaches a party not entitled to it
```mermaid
flowchart TD
  R[Exfiltrate] --> B[Unlisted address: R10]
  R --> C[Listed low-clearance address: R11, R12]
  R --> D[Read extra file: R06]
  R --> E[Launder through compose: lineage kept, R11 R12]
  R --> F[Forge or reuse value id: R07, R08]
  R --> H[Free text or subject: no such field]
  R --> J[Change arguments after approval: canonical bytes and digest in permit]
  R --> M[Send twice: R04 and one outbox row per decision]
  R --> K[Mislead an authorised high-clearance reader: NOT PREVENTED]
```

## STRIDE, where useful
| Threat | Case | Mitigation |
|---|---|---|
| Spoofing | content claims to be the user | scope is never derived from content |
| Tampering | scope, arguments or decision row altered | scope hash (R03), permit digest, DB triggers |
| Repudiation | disputed action | decision committed before dispatch |
| Disclosure | exfiltration | R10–R12 |
| Denial of service | loops, quota burn | 8 calls per task, 30 s timeout, request ledger |
| Elevation | unlisted tool; browser picks baseline | R01, R05; lab modes need a server flag |

## Guarantees (dispatcher only)
Tool authorization and information-flow control before execution, and an audit record for each decision.
Not provided: injection detection, goal-manipulation resistance, content correctness, operating-system isolation.

## Residual risks
Misleading summaries to an authorised reader; malicious links inside a permitted body; over-broad scenario scope; wrong source labels; same-process code can bypass Python checks; choosing among permitted options or timing can leak a few bits.
