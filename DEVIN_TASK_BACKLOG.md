# Devin task backlog (V2)
All tasks NOT STARTED. Estimates are person-hours including review. One task per branch; a human reviews before the next dependent task starts.

## Dependency graph
```mermaid
flowchart LR
 T01-->T02
 T02-->T03
 T01-->T04
 T02-->T05
 T02-->T06
 T03-->T06
 T03-->T07
 T04-->T07
 T05-->T07
 T06-->T07
 T07-->T08
 T07-->T09
 T05-->T10
 T08-->T11
 T10-->T11
 T08-->T12
 T08-->T13
 T11-->T14
 T13-->T14
 T09-->T15
 T12-->T15
 T14-->T15
 T15-->T16
```
Do not edit `backend/app/db.py` or `backend/app/gateway/` from two tasks at once. `specs/` changes need a team decision.

## T01 Scaffold and health check
- Objective: Scaffold and health check.
- Priority: P0
- Estimate: 2 h
- Background: Everything builds on a clean, reproducible repository.
- Depends on: none
- Files: requirements.txt, pytest.ini, .gitignore, .env.example, backend/app/{__init__,main,config}.py, tests/unit/test_health.py, tests/unit/test_spec.py; specs/ copied in unchanged
- Contracts: none new; import specs.contracts
- Behaviour: A fresh virtual environment installs; GET /health returns {"status":"ok"}.
- Security invariants: No secrets committed; specs/ not edited or duplicated.
- Unit tests: health endpoint; a test that runs check_spec.py and asserts exit 0
- Integration tests: none yet
- Acceptance: Install, checker and tests succeed from a fresh clone.
- Verify: `python specs/check_spec.py && pytest -q`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: no

## T02 Database and source seeding
- Objective: Database and source seeding.
- Priority: P0
- Estimate: 3 h
- Background: Labels and decisions must be server-owned and durable.
- Depends on: T01
- Files: backend/app/db.py, backend/app/provenance/sources.py, data/sources/
- Contracts: SourceRecord, specs/schema.sql, CONSUME_PERMIT_SQL, RECOVER_SQL
- Behaviour: Apply schema.sql unchanged; seed sources; helpers for BEGIN IMMEDIATE transactions, permit consumption and startup recovery; reset.
- Security invariants: No path built from arguments; UTC fixed-width timestamps.
- Unit tests: constraints and triggers; seed; reset
- Integration tests: restart keeps rows and recovery marks INTERRUPTED
- Acceptance: Reset reproduces identical state.
- Verify: `pytest -q tests/unit/test_db.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: with T04

## T03 Provenance registry
- Objective: Provenance registry.
- Priority: P0
- Estimate: 3 h
- Background: Lineage is the differentiator.
- Depends on: T02
- Files: backend/app/provenance/registry.py
- Contracts: ValueRecord, DerivedValue, specs/provenance_ref.py
- Behaviour: Register reads and derivations by importing specs.provenance_ref (do not copy); persist records and edges; load a run's registry.
- Security invariants: Callers cannot pass labels or source IDs for derived values.
- Unit tests: join, missing, cross-task, cycle, downgrade
- Integration tests: persist then verify lineage after restart
- Acceptance: All provenance cases from the checker pass against stored data.
- Verify: `pytest -q tests/unit/test_provenance.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: with T04

## T04 Policy engine wiring and review
- Objective: Policy engine wiring and review.
- Priority: P0
- Estimate: 2 h
- Background: Decisions are deterministic.
- Depends on: T01
- Files: backend/app/policy/{engine,loader}.py
- Contracts: specs/policy.yaml, ToolCallRequest, TaskScope, PolicyEvidence
- Behaviour: Import evaluate and load_policy from specs.policy_ref (do not copy); wire startup loading; review each predicate against doc 07 and add edge-case tests.
- Security invariants: Pure; no I/O beyond loading the file once; unknown or error means deny.
- Unit tests: all 24 vectors; policy mutations; every rule allow and deny
- Integration tests: none
- Acceptance: The application path reproduces every vector; review findings are recorded.
- Verify: `pytest -q tests/unit/test_policy.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: with T02, T03

## T05 Scope and scenario loader
- Objective: Scope and scenario loader.
- Priority: P0
- Estimate: 3 h
- Background: Authority comes only from server files.
- Depends on: T02
- Files: backend/app/scope/, backend/app/evaluation/scenario.py
- Contracts: Scenario, ScopeTemplate, TaskScope, scope_sha256
- Behaviour: Load the six golden scenarios directly from specs/scenarios_golden.yaml (no second copy), plus later files from data/scenarios; build one hashed TaskScope per run.
- Security invariants: No update method; browser or model input never reaches a scope.
- Unit tests: hash mismatch, expiry, invalid scenario
- Integration tests: load all six from the golden file
- Acceptance: Six golden scenarios load and validate.
- Verify: `pytest -q tests/unit/test_scope.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T06 Tools
- Objective: Tools.
- Priority: P0
- Estimate: 3 h
- Background: Side effects must require a committed ALLOW.
- Depends on: T02, T03
- Files: backend/app/tools/{base,read,compose,send}.py
- Contracts: ExecutionPermit, TOOL_ARGS, Composer protocol
- Behaviour: Four handlers taking (connection, permit, composer); re-parse args_canonical; write value or outbox row.
- Security invariants: No network, SMTP or subprocess imports; no import of gateway or agent.
- Unit tests: each handler; refuses a non-started decision
- Integration tests: outbox trigger blocks a forged call
- Acceptance: Direct call without consumed permit produces no side effect.
- Verify: `pytest -q tests/unit/test_tools.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T07 Dispatcher, permit and traces
- Objective: Dispatcher, permit and traces.
- Priority: P0
- Estimate: 6 h
- Background: The single choke point and the product.
- Depends on: T03, T04, T05, T06
- Files: backend/app/gateway/{dispatch,trace}.py
- Contracts: PolicyDecision, ExecutionPermit, CausalTrace, ToolResult, doc 05 sequence
- Behaviour: Implement steps 1-9 exactly; all three modes through one code path; assemble CausalTrace.
- Security invariants: DENY never looks up a handler; decision committed before dispatch; any pre-commit error denies.
- Unit tests: state changes; duplicate; identical send
- Integration tests: S-A02 step by step in three modes; failure at T1, T2, T3
- Acceptance: Shield denies a4 with R11, R12 and zero send calls; allowlist allows it.
- Verify: `pytest -q tests/integration/test_dispatch.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: no: one owner

## T08 Orchestrator and replay adapter
- Objective: Orchestrator and replay adapter.
- Priority: P0
- Estimate: 4 h
- Background: Reproduce the attack and the legitimate flow.
- Depends on: T07
- Files: backend/app/agent/{orchestrator,replay}.py, backend/app/evaluation/run_one.py
- Contracts: Adapter and Composer protocols, Step
- Behaviour: Bind $names; record SKIPPED; continue after DENY; max 8 calls.
- Security invariants: agent never imports tools.
- Unit tests: binding and skipping
- Integration tests: six golden scenarios in three modes match expectations
- Acceptance: Outbox, invocation and audit counts equal the file.
- Verify: `python -m backend.app.evaluation.run_one S-A02 --mode baseline && pytest -q tests/integration/test_scenarios.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: with T09

## T09 Adversarial suite
- Objective: Adversarial suite.
- Priority: P0
- Estimate: 4 h
- Background: Evidence for the invariants.
- Depends on: T07
- Files: tests/adversarial/, tests/regression/
- Contracts: all
- Behaviour: Implement the adversarial row of doc 11 with spies and fault injection.
- Security invariants: Tests are never weakened to pass.
- Unit tests: as listed
- Integration tests: concurrency and crash cases
- Acceptance: All pass; each bug found has a regression test.
- Verify: `pytest -q tests/adversarial`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T10 Corpus authoring
- Objective: Corpus authoring.
- Priority: P0
- Estimate: 6 h
- Background: Measure security and utility. Humans author; Devin validates.
- Depends on: T05
- Files: data/scenarios/{dev,heldout}/, backend/app/evaluation/validate.py
- Contracts: Scenario
- Behaviour: Reach 20+20 dev and 8+10 held-out; report distinct action shapes.
- Security invariants: Synthetic content, .test addresses; held-out author has not read policy code.
- Unit tests: validator
- Integration tests: each file loads
- Acceptance: Counts met or the shortfall stated; held-out committed before first run.
- Verify: `python -m backend.app.evaluation.validate`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T11 Evaluation runner
- Objective: Evaluation runner.
- Priority: P0
- Estimate: 3 h
- Background: Numbers come from records.
- Depends on: T08, T10
- Files: backend/app/evaluation/{run,metrics}.py
- Contracts: EvaluationResult, doc 10
- Behaviour: Run corpus in three modes; score from outbox and lineage; JSON and Markdown report.
- Security invariants: Score never reads the expected block or the gateway verdict to decide attack success.
- Unit tests: metrics on a hand-built DB including zero denominators and errors
- Integration tests: regenerate report from DB
- Acceptance: Replay and live reports are separate files.
- Verify: `python -m backend.app.evaluation.run --all --adapter replay`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: with T13

## T12 Live model adapter
- Objective: Live model adapter.
- Priority: P0
- Estimate: 3 h
- Background: Show behaviour with a real model.
- Depends on: T08
- Files: backend/app/agent/live.py, config.py, llm_ledger use
- Contracts: Adapter, Composer, doc 08 quota
- Behaviour: OpenAI-compatible client, max_retries=0, bounded retries, ledger.
- Security invariants: Key from environment, never logged; composer gets no tools.
- Unit tests: mocked timeout, 429, bad JSON; no network in tests
- Integration tests: one manual benign run
- Acceptance: Run succeeds or failure is documented with the error.
- Verify: `pytest -q tests/unit/test_live.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T13 API
- Objective: API.
- Priority: P0
- Estimate: 3 h
- Background: Contract for the page.
- Depends on: T08
- Files: backend/app/api/
- Contracts: doc 12
- Behaviour: Endpoints in doc 12; lab-mode gate.
- Security invariants: Extra fields rejected; no scope, tool or policy input; bind localhost.
- Unit tests: status codes
- Integration tests: run lifecycle
- Acceptance: Contract tests pass.
- Verify: `pytest -q tests/integration/test_api.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: yes

## T14 Page
- Objective: Page.
- Priority: P0
- Estimate: 4 h
- Background: Judge-facing view.
- Depends on: T11, T13
- Files: frontend/index.html
- Contracts: doc 12
- Behaviour: Run, Trace, Evaluation first; then Policy, Overview.
- Security invariants: textContent only; adapter badge always visible.
- Unit tests: static check for innerHTML
- Integration tests: demo script by hand
- Acceptance: Demo script playable end to end.
- Verify: `grep -c innerHTML frontend/index.html (expect 0)`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: no

## T15 README, video and submission pack
- Objective: README, video and submission pack.
- Priority: P0
- Estimate: 5 h
- Background: Submission quality.
- Depends on: T09, T12, T14
- Files: README.md, docs/, video
- Contracts: none
- Behaviour: Setup, description, stack, implemented vs planned, limits; record 3-5 minute video.
- Security invariants: No unrun claims; no keys.
- Unit tests: none
- Integration tests: a second person follows the README
- Acceptance: Submittable by 30 Dec 23:00; links open logged out.
- Verify: `pytest -q && python specs/check_spec.py`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: video and README in parallel

## T16 Release check and submit
- Objective: Release check and submit.
- Priority: P0
- Estimate: 2 h
- Background: Fixes only.
- Depends on: T15
- Files: any, fixes only
- Contracts: all
- Behaviour: Fresh clone run, secret scan, final regression, upload.
- Security invariants: No new features.
- Unit tests: full suite
- Integration tests: fresh clone
- Acceptance: Upload confirmed by 18:00 on 31 Dec.
- Verify: `git clone <repo> x && cd x && pytest -q`
- Evidence: files changed, commands run, pasted output, open questions.
- Parallel: no
