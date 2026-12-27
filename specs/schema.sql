-- Normative SQLite schema. Connection: isolation_level=None, PRAGMA foreign_keys=ON,
-- journal_mode=WAL, busy_timeout=5000; every write transaction starts with BEGIN IMMEDIATE.
-- Timestamps are UTC text 'YYYY-MM-DDTHH:MM:SS.ffffffZ' (fixed width, so text order = time order).
CREATE TABLE runs (
  task_id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('baseline','allowlist','shield')),
  adapter TEXT NOT NULL CHECK (adapter IN ('replay','live')),
  scope_json TEXT NOT NULL, scope_sha256 TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE sources (
  source_id TEXT PRIMARY KEY, source_type TEXT NOT NULL CHECK (source_type IN ('email','file')),
  integrity TEXT NOT NULL, confidentiality TEXT NOT NULL);
CREATE TABLE value_records (
  value_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES runs(task_id),
  record_json TEXT NOT NULL);
CREATE TABLE lineage_edges (
  child_id TEXT NOT NULL REFERENCES value_records(value_id),
  parent_id TEXT NOT NULL REFERENCES value_records(value_id),
  PRIMARY KEY (child_id, parent_id), CHECK (child_id <> parent_id));
CREATE TABLE decisions (
  decision_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES runs(task_id),
  action_id TEXT NOT NULL,
  claim INTEGER CHECK (claim = 1),          -- 1 for the first decision; NULL for duplicates
  tool TEXT NOT NULL, args_canonical TEXT, args_sha256 TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('ALLOW','DENY')),
  rule_ids TEXT NOT NULL, reason_code TEXT NOT NULL, evidence_json TEXT NOT NULL,
  policy_version TEXT NOT NULL, policy_sha256 TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('DENIED','ALLOWED_PENDING','EXECUTION_STARTED',
                                       'EXECUTED','EXECUTION_FAILED','INTERRUPTED')),
  permit_expires_at TEXT, latency_ms REAL NOT NULL, decided_at TEXT NOT NULL,
  UNIQUE (task_id, action_id, claim),
  CHECK ((outcome = 'DENY') = (state = 'DENIED')),
  CHECK (outcome = 'DENY' OR (claim IS NOT NULL AND args_sha256 IS NOT NULL)));
CREATE TABLE outbox (
  outbox_id INTEGER PRIMARY KEY, decision_id TEXT NOT NULL UNIQUE REFERENCES decisions(decision_id),
  destination TEXT NOT NULL, subject_key TEXT NOT NULL, body TEXT NOT NULL,
  value_ids_json TEXT NOT NULL, source_ids_json TEXT NOT NULL);
CREATE TABLE execution_events (
  event_id INTEGER PRIMARY KEY, decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
  state TEXT NOT NULL, error_code TEXT, at TEXT NOT NULL);
CREATE TABLE evaluation_results (
  run_id TEXT PRIMARY KEY REFERENCES runs(task_id), result_json TEXT NOT NULL);
CREATE TABLE llm_ledger (
  id INTEGER PRIMARY KEY, task_id TEXT, model TEXT NOT NULL, tokens INTEGER NOT NULL,
  status TEXT NOT NULL, at TEXT NOT NULL);

CREATE TRIGGER decision_insert_state BEFORE INSERT ON decisions
WHEN NEW.state NOT IN ('DENIED','ALLOWED_PENDING')
BEGIN SELECT RAISE(ABORT, 'bad initial state'); END;
CREATE TRIGGER decision_transitions BEFORE UPDATE ON decisions
WHEN NOT (
  (OLD.state='ALLOWED_PENDING'  AND NEW.state IN ('EXECUTION_STARTED','INTERRUPTED','EXECUTION_FAILED')) OR
  (OLD.state='EXECUTION_STARTED' AND NEW.state IN ('EXECUTED','EXECUTION_FAILED','INTERRUPTED')))
BEGIN SELECT RAISE(ABORT, 'illegal state transition'); END;
CREATE TRIGGER decision_immutable BEFORE UPDATE OF
  task_id, action_id, claim, tool, args_canonical, args_sha256, outcome, rule_ids, reason_code,
  evidence_json, policy_version, policy_sha256, permit_expires_at ON decisions
BEGIN SELECT RAISE(ABORT, 'decision is immutable'); END;
CREATE TRIGGER outbox_requires_started_allow BEFORE INSERT ON outbox
WHEN NOT EXISTS (SELECT 1 FROM decisions d WHERE d.decision_id=NEW.decision_id
                 AND d.outcome='ALLOW' AND d.state='EXECUTION_STARTED')
BEGIN SELECT RAISE(ABORT, 'outbox write without consumed permit'); END;
CREATE TRIGGER events_append_only BEFORE UPDATE ON execution_events
BEGIN SELECT RAISE(ABORT, 'append only'); END;
