# Research and prior art
Access dates: entries marked (V1) were collected for V1 on 27 Dec 2026 and **not re-read** during this refinement. OWASP and Groq were re-checked on 27 Dec 2026.

## OWASP
LLM Top 10, **2026 edition, published 4 August 2026** (OWASP project repository README): LLM01 Prompt Injection, LLM02 Sensitive Information Disclosure, LLM03 Excessive Agency. "Insecure Plugin Design" is a 2023-list name. The Agentic Top 10 (December 2025) is a separate list: ASI01 Agent Goal Hijack, ASI02 Tool Misuse and Exploitation, ASI03 Identity and Privilege Abuse (out of our scope).
https://raw.githubusercontent.com/GenAI-Security-Project/GenAI-LLM-Top10/main/README.md

## Sources (V1)
| Work | Authors, date | URL | What we take | Limits |
|---|---|---|---|---|
| AgentDojo | Debenedetti et al.; 2024 | arxiv.org/abs/2406.13352 | measure benign utility, utility under attack, targeted ASR | heavy to integrate |
| InjecAgent | Zhan et al.; 2024 | arxiv.org/abs/2403.02691 | direct-harm and data-stealing patterns | single-turn simulation |
| CaMeL | Debenedetti et al.; 2025 | arxiv.org/abs/2503.18813 | control flow from the trusted query; capabilities on values | custom interpreter |
| FIDES | Costa et al.; 2025 | arxiv.org/abs/2505.23643 | confidentiality and integrity labels, deterministic policy | planner design is complex |
| Progent | Shi et al.; 2025 | arxiv.org/abs/2504.11703 | per-task tool privileges | value lineage is not its core |
| The Attacker Moves Second | Nasr et al.; 2025 | arxiv.org/abs/2510.09023 | adaptive attacks break fixed-corpus claims | mainly probabilistic defences |
| Adaptive evaluation of out-of-band defences | Narisetty et al.; 2026 | arxiv.org/abs/2606.26479 | test deterministic enforcement adaptively too | preliminary |

## Comparison
| Approach | Security model | Enforced at | Provenance | Tool protection | Audit | Limits |
|---|---|---|---|---|---|---|
| Prompt guardrails | classify text | input, output | none | indirect | scores | probabilistic |
| Tool/recipient allowlist | permitted names | call | none | names only | call log | blind to data |
| Progent | privilege policies | call | not its focus | yes | policy log | policy quality |
| CaMeL | capabilities, split planner | interpreter | per value | yes | program | engineering cost |
| FIDES | information-flow control | planner | labels | yes | labels | planner rework |
| AgentDojo | benchmark, not a defence | n/a | n/a | n/a | results | n/a |
| AgentShield | task scope + source-to-sink | one dispatcher | per value, coarse | yes | causal trace | conservative, in-process, small corpus |

## Contribution
A small, readable, testable prototype that combines known ideas and measures, by ablation, what lineage adds over an allowlist. Not new research.
