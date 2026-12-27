# AgentShield V2: Executive Blueprint (Team ASPIRE, RP-2)
Status on 27 Dec 2026: **specification only. No gateway, tools, database layer or UI exists yet.** `specs/` holds contracts, policy, a pure reference oracle and a checker.

## One line
A gateway between an LLM agent and its tools that decides, from where data came from and what the user authorized, whether each call may run.

## Principle
The model proposes. Trusted code decides.

## The proof we must show
1. Baseline: an injected instruction causes an unauthorized data flow.
2. Allowlist: the same flow still succeeds, because the recipient is permitted.
3. Shield: that one flow is denied before the tool runs (R11, R12).
4. In the same run the manager still receives the summary.
5. Every decision has an inspectable trace.
6. Numbers come from execution records.

## What is actually different
R12 is itself a list of (source, destination) pairs. What an ordinary allowlist lacks is **lineage that survives transformation**: the summary is new text, yet the backend still knows it came from the Q3 report. Say this to judges. Do not claim we invented information-flow control.

## Scope
P0: one agent; four local tools (`mock_email_read`, `mock_file_read`, `compose`, `mock_email_send`); server-owned provenance; YAML rules with Python predicates; one dispatcher; SQLite; replay and live adapters; evaluation runner; one static page.
P1: webpage fixtures, mock webhook, Hindi/Marathi cases, exports. Out: real email or HTTP, multi-agent, training, injection classifiers, declassification.

## Claims
We claim: for calls routed through our dispatcher, the listed rules are enforced before execution.
We do not claim: prevention or detection of prompt injection, truthfulness of summaries, sandboxing, semantic taint tracking, or novelty.

## Document map
01 requirements, 02 traceability, 03 research, 04 threats, 05 architecture, 06 provenance, 07 policy, 08 contracts, 09 dataset, 10 metrics, 11 tests, 12 UI/API, 13 demo, 14 roadmap, 15 risks. Root: handoff, backlog, decisions, change log, consistency report, release gate. Order of authority: `specs/` over prose.
