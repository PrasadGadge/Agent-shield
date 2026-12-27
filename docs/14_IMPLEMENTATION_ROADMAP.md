# Roadmap
Estimates include review and are uncalibrated. Total: 56 person-hours. Critical path: 35 hours. Team size is unconfirmed (listings say 2–4).

| Day | Tasks | Exit criterion |
|---|---|---|
| 27 Dec (from evening) | T01, T02, T04 | scaffold reviewed; DB and policy engine pass vectors |
| 28 Dec | T03, T05, T06, T07 | S-A02 denial proven by tests; 0 handler calls on deny |
| 29 Dec | T08, T09, T10, T12 | baseline, allowlist and shield replay end to end; held-out frozen |
| 30 Dec | T11, T13, T14, T15 | report from DB; page; README; video; **submittable by 23:00** |
| 31 Dec | T16 | fixes and regression only; upload by 18:00 |

**Change from the original plan:** the baseline demo arrives on 29 Dec, not 27 Dec. Baseline is a mode of the one dispatcher; a separate ungated path would be throwaway code and a bypass.

**Capacity.** Roughly 40 working hours per person remain before the internal target. One person cannot do 56. Two need about 28 each with little slack. Three is comfortable only if the critical path has a single owner who starts today. If 28 Dec slips, T07 is the reason: move T10 and T14 to other people.

**Critical path:** T01, T02, T03, T06, T07, T08, T11, T14, T15, T16.
**Parallel:** T04 beside T02/T03; T05 after T02; T10 after T05; T09, T12, T13 after T07/T08.
**Roles:** core (T02–T07), agent and data (T08, T10, T12), UI and demo (T13–T15), QA (T09, held-out, organiser questions).

**Cut order:** hosted URL; P1 tools and languages; live stretch set; Overview and Policy tabs; whole page (show CLI output). Never cut: three modes, lineage, S-A02, benign flow, traces, evaluation, invariant tests, README, video.
