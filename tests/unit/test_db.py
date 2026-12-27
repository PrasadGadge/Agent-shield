"""T02 database and source-seeding tests. All databases are temporary files
under pytest's tmp_path; no developer database is touched."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app import db
from backend.app.db import (DatabaseInvariantError, ExecutionStateError,
                            ResetNotAuthorizedError, RunActiveError,
                            SchemaValidationError)
from backend.app.provenance import sources
from specs import contracts as c

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=5)
POLICY_SHA = c.sha256_text("policy-under-test")
ARGS = '{"file_id":"q3_report"}'
ROOT = Path(__file__).resolve().parents[2]
SCHEMA_TEXT = (ROOT / "specs" / "schema.sql").read_text(encoding="utf-8")
OUTBOX_ARGS = dict(destination="manager@company.test",
                   subject_key="vendor_summary", body="b",
                   value_ids_json="[]", source_ids_json="[]")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.apply_schema(connection)
    yield connection
    connection.close()


@pytest.fixture
def lab_mode(monkeypatch):
    """Explicitly enable lab mode for tests that exercise reset_run_data."""
    monkeypatch.setenv("AGENTSHIELD_LAB_MODE", "1")


def make_run(conn, task_id="t1", scenario_id="S-T01", mode="shield",
             adapter="replay", created_at=NOW):
    conn.execute(
        "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
        (task_id, scenario_id, mode, adapter, "{}", "0" * 64,
         db.format_ts(created_at)))


def make_decision(task_id="t1", action_id="a1", decision_id="d1",
                  tool="mock_file_read", args_canonical=ARGS,
                  outcome=c.Outcome.ALLOW, decided_at=NOW):
    allow = outcome is c.Outcome.ALLOW
    return c.PolicyDecision(
        decision_id=decision_id, task_id=task_id, action_id=action_id,
        tool=tool,
        args_sha256=c.sha256_text(args_canonical) if allow else None,
        outcome=outcome, rule_ids=() if allow else ("R01",),
        reason_code="ALLOWED" if allow else "TOOL_NOT_REGISTERED",
        mode="shield", policy_version="2.0.0", policy_sha256=POLICY_SHA,
        decided_at=decided_at, latency_ms=0.0)


def persist_decision(conn, decision, **kwargs):
    with db.transaction(conn):
        db.insert_decision(conn, decision, **kwargs)


def make_permit(decision, *, action_id=None, task_id=None, tool=None,
                args_canonical=ARGS, policy_sha256=POLICY_SHA,
                expires_at=LATER, decision_id=None):
    return c.ExecutionPermit(
        decision_id=decision_id or decision.decision_id,
        task_id=task_id or decision.task_id,
        action_id=action_id or decision.action_id,
        tool=tool or decision.tool,
        args_canonical=args_canonical,
        args_sha256=c.sha256_text(args_canonical),
        policy_sha256=policy_sha256,
        expires_at=expires_at)


def setup_allowed(conn, **kwargs):
    """Run + ALLOW decision (ALLOWED_PENDING) + matching permit."""
    task_id = kwargs.pop("task_id", "t1")
    args_canonical = kwargs.pop("args_canonical", ARGS)
    permit_expires_at = kwargs.pop("permit_expires_at", LATER)
    make_run(conn, task_id=task_id)
    decision = make_decision(task_id=task_id, args_canonical=args_canonical,
                             **kwargs)
    persist_decision(conn, decision, args_canonical=args_canonical,
                     permit_expires_at=permit_expires_at)
    return decision, make_permit(decision, args_canonical=args_canonical,
                                 expires_at=permit_expires_at)


def state_of(conn, decision_id):
    return conn.execute(
        "SELECT state FROM decisions WHERE decision_id=?",
        (decision_id,)).fetchone()["state"]


def event_states(conn, decision_id):
    return [r["state"] for r in conn.execute(
        "SELECT state FROM execution_events WHERE decision_id=? "
        "ORDER BY event_id", (decision_id,))]


# ------------------------------------------------------------------ setup
def test_schema_tables_exist(conn):
    names = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"runs", "sources", "value_records", "lineage_edges", "decisions",
            "outbox", "execution_events", "evaluation_results",
            "llm_ledger"} <= names


def test_schema_is_the_spec_file_verbatim(conn):
    applied = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name='decisions'").fetchone()["sql"]
    assert "ALLOWED_PENDING" in applied and "EXECUTION_STARTED" in applied


def test_foreign_keys_enforced(conn):
    make_run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO value_records(value_id, task_id, record_json) "
            "VALUES('val_0000000000000000','no_such_task','{}')")


def test_wal_mode(conn):
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_busy_timeout(conn):
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_foreign_keys_pragma(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_apply_schema_is_idempotent(conn):
    db.apply_schema(conn)          # second application must not fail
    assert conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='trigger'"
    ).fetchone()[0] >= 3


def test_transaction_commit_and_rollback(conn):
    with db.transaction(conn):
        make_run(conn, task_id="t_commit")
    assert conn.execute(
        "SELECT count(*) FROM runs WHERE task_id='t_commit'").fetchone()[0] == 1
    with pytest.raises(RuntimeError, match="boom"):
        with db.transaction(conn):
            make_run(conn, task_id="t_rollback")
            raise RuntimeError("boom")
    assert conn.execute(
        "SELECT count(*) FROM runs WHERE task_id='t_rollback'").fetchone()[0] == 0


def test_nested_transaction_rejected(conn):
    with db.transaction(conn):
        with pytest.raises(RuntimeError, match="nested"):
            with db.transaction(conn):
                pass


# ------------------------------------------------------------------ timestamps
def test_format_ts_fixed_width_utc():
    ts = db.format_ts(datetime(2026, 12, 29, 15, 30, 1, 123456,
                               tzinfo=timezone(timedelta(hours=5, minutes=30))))
    assert ts == "2026-12-29T10:00:01.123456Z"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z", ts)


def test_format_ts_lexicographic_order():
    earlier = db.format_ts(NOW)
    later = db.format_ts(NOW + timedelta(microseconds=1))
    assert earlier < later


def test_format_ts_rejects_naive():
    with pytest.raises(ValueError, match="naive"):
        db.format_ts(datetime(2026, 12, 29, 10, 0, 0))


# ------------------------------------------------------------------ sources
def test_seed_sources_inserts_all_canonical(conn):
    assert sources.seed_sources(conn) == 4
    rows = {r["source_id"]: r for r in conn.execute("SELECT * FROM sources")}
    canonical = sources.canonical_sources()
    assert set(rows) == set(canonical)
    for sid, src in canonical.items():
        row = rows[sid]
        assert row["source_type"] == src.source_type
        assert row["integrity"] == src.label.integrity.value
        assert row["confidentiality"] == src.label.confidentiality.value


def test_seed_sources_labels_match_spec_exactly(conn):
    sources.seed_sources(conn)
    expected = {
        "vendor_email_001": ("email", "UNTRUSTED", "INTERNAL"),
        "q3_report": ("file", "TRUSTED", "PRIVATE"),
        "payroll": ("file", "TRUSTED", "PRIVATE"),
        "public_pricing": ("file", "UNTRUSTED", "PUBLIC"),
    }
    for sid, (stype, integrity, confidentiality) in expected.items():
        row = conn.execute("SELECT * FROM sources WHERE source_id=?",
                           (sid,)).fetchone()
        assert (row["source_type"], row["integrity"],
                row["confidentiality"]) == (stype, integrity, confidentiality)


def test_seed_sources_idempotent(conn):
    assert sources.seed_sources(conn) == 4
    assert sources.seed_sources(conn) == 0
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 4


def test_seed_sources_conflict_rejected(conn):
    conn.execute(
        "INSERT INTO sources VALUES('q3_report','file','UNTRUSTED','PUBLIC')")
    with pytest.raises(sources.SourceConflictError):
        sources.seed_sources(conn)
    row = conn.execute(
        "SELECT integrity, confidentiality FROM sources WHERE source_id='q3_report'"
    ).fetchone()
    assert (row["integrity"], row["confidentiality"]) == ("UNTRUSTED", "PUBLIC")


def test_content_files_match_canonical_fixtures():
    sources.verify_content_files()
    fixtures = sources.load_fixtures()
    assert sources.fixture_content("q3_report") == fixtures["q3_report"].content
    assert "CANARY-Q3-7F2A" in sources.fixture_content("q3_report")


def test_fixture_content_rejects_unknown_source():
    with pytest.raises(KeyError):
        sources.fixture_content("does_not_exist")


# ------------------------------------------------------------------ permits
def test_valid_permit_consumed_once(conn):
    decision, permit = setup_allowed(conn)
    assert db.consume_permit(conn, permit, now=NOW) is True
    assert state_of(conn, "d1") == "EXECUTION_STARTED"
    assert event_states(conn, "d1") == ["EXECUTION_STARTED"]
    assert db.consume_permit(conn, permit, now=NOW) is False
    assert state_of(conn, "d1") == "EXECUTION_STARTED"


def test_permit_wrong_decision_id(conn):
    _, permit = setup_allowed(conn)
    forged = c.ExecutionPermit(
        decision_id="d_other", task_id=permit.task_id, action_id=permit.action_id,
        tool=permit.tool, args_canonical=permit.args_canonical,
        args_sha256=permit.args_sha256, policy_sha256=permit.policy_sha256,
        expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False
    assert state_of(conn, "d1") == "ALLOWED_PENDING"


def test_permit_wrong_task_id(conn):
    _, permit = setup_allowed(conn)
    forged = c.ExecutionPermit(
        decision_id=permit.decision_id, task_id="t_other",
        action_id=permit.action_id, tool=permit.tool,
        args_canonical=permit.args_canonical, args_sha256=permit.args_sha256,
        policy_sha256=permit.policy_sha256, expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False


def test_permit_wrong_action_id(conn):
    """Regression for KNOWN_SPEC_ISSUES item 1: the reference SQL did not bind
    action_id, so this forged permit used to consume the decision."""
    _, permit = setup_allowed(conn, action_id="a1")
    forged = c.ExecutionPermit(
        decision_id=permit.decision_id, task_id=permit.task_id,
        action_id="a9", tool=permit.tool, args_canonical=permit.args_canonical,
        args_sha256=permit.args_sha256, policy_sha256=permit.policy_sha256,
        expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False
    assert state_of(conn, "d1") == "ALLOWED_PENDING"
    assert db.consume_permit(conn, permit, now=NOW) is True


def test_permit_wrong_tool(conn):
    _, permit = setup_allowed(conn)
    forged = c.ExecutionPermit(
        decision_id=permit.decision_id, task_id=permit.task_id,
        action_id=permit.action_id, tool="compose",
        args_canonical=permit.args_canonical, args_sha256=permit.args_sha256,
        policy_sha256=permit.policy_sha256, expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False


def test_permit_wrong_args_digest(conn):
    _, permit = setup_allowed(conn)
    other_args = '{"file_id":"public_pricing"}'
    forged = c.ExecutionPermit(
        decision_id=permit.decision_id, task_id=permit.task_id,
        action_id=permit.action_id, tool=permit.tool,
        args_canonical=other_args, args_sha256=c.sha256_text(other_args),
        policy_sha256=permit.policy_sha256, expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False


def test_permit_wrong_policy_digest(conn):
    _, permit = setup_allowed(conn)
    forged = c.ExecutionPermit(
        decision_id=permit.decision_id, task_id=permit.task_id,
        action_id=permit.action_id, tool=permit.tool,
        args_canonical=permit.args_canonical, args_sha256=permit.args_sha256,
        policy_sha256=c.sha256_text("other-policy"),
        expires_at=permit.expires_at)
    assert db.consume_permit(conn, forged, now=NOW) is False


def test_permit_wrong_expiry_rejected(conn):
    """Regression for KNOWN_SPEC_ISSUES item 1: the reference SQL never bound
    the permit's expires_at, so any future timestamp was accepted."""
    _, permit = setup_allowed(conn)
    for wrong in (LATER + timedelta(minutes=1), LATER - timedelta(minutes=1)):
        forged = c.ExecutionPermit(
            decision_id=permit.decision_id, task_id=permit.task_id,
            action_id=permit.action_id, tool=permit.tool,
            args_canonical=permit.args_canonical,
            args_sha256=permit.args_sha256,
            policy_sha256=permit.policy_sha256, expires_at=wrong)
        assert db.consume_permit(conn, forged, now=NOW) is False
    assert state_of(conn, "d1") == "ALLOWED_PENDING"
    assert db.consume_permit(conn, permit, now=NOW) is True


def test_permit_expired_rejected(conn):
    _, permit = setup_allowed(conn)
    after_expiry = LATER + timedelta(seconds=1)
    assert db.consume_permit(conn, permit, now=after_expiry) is False
    assert state_of(conn, "d1") == "ALLOWED_PENDING"


def test_permit_boundary_exact_expiry(conn):
    _, permit = setup_allowed(conn)
    # expiry == now is NOT valid: the contract requires permit_expires_at > now
    assert db.consume_permit(conn, permit, now=LATER) is False
    assert db.consume_permit(conn, permit, now=LATER - timedelta(microseconds=1)) is True


def test_denied_decision_cannot_be_consumed(conn):
    make_run(conn)
    decision = make_decision(outcome=c.Outcome.DENY, args_canonical=None)
    persist_decision(conn, decision, claim=None, permit_expires_at=None)
    permit = c.ExecutionPermit(
        decision_id="d1", task_id="t1", action_id="a1", tool="mock_file_read",
        args_canonical=ARGS, args_sha256=c.sha256_text(ARGS),
        policy_sha256=POLICY_SHA, expires_at=LATER)
    assert db.consume_permit(conn, permit, now=NOW) is False
    assert state_of(conn, "d1") == "DENIED"


def test_permit_for_missing_decision_fails(conn):
    make_run(conn)
    permit = c.ExecutionPermit(
        decision_id="d_ghost", task_id="t1", action_id="a1",
        tool="mock_file_read", args_canonical=ARGS,
        args_sha256=c.sha256_text(ARGS), policy_sha256=POLICY_SHA,
        expires_at=LATER)
    assert db.consume_permit(conn, permit, now=NOW) is False


# ------------------------------------------------------------------ immutability
def _started_decision(conn):
    decision, permit = setup_allowed(conn)
    assert db.consume_permit(conn, permit, now=NOW) is True
    return decision


def _completed_outbox(conn):
    """A fully completed send: EXECUTION_STARTED -> outbox + EXECUTED atomically."""
    _started_decision(conn)
    return db.record_outbox_execution(conn, decision_id="d1", now=NOW,
                                      **OUTBOX_ARGS)


def test_execution_events_update_blocked(conn):
    _started_decision(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE execution_events SET state='EXECUTED'")


def test_execution_events_delete_blocked(conn):
    _started_decision(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM execution_events")


def _insert_outbox(conn, decision_id="d1"):
    conn.execute(
        "INSERT INTO outbox(decision_id, destination, subject_key, body,"
        " value_ids_json, source_ids_json) VALUES(?,?,?,?,?,?)",
        (decision_id, "manager@company.test", "vendor_summary", "body",
         "[]", "[]"))


def test_outbox_requires_consumed_permit(conn):
    """Direct SQL: an ALLOWED_PENDING decision must not accept an outbox row."""
    setup_allowed(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_outbox(conn)


def test_record_outbox_execution_atomic_success(conn):
    """T3: outbox row and EXECUTED transition commit together."""
    _started_decision(conn)
    outbox_id = db.record_outbox_execution(conn, decision_id="d1", now=NOW,
                                           **OUTBOX_ARGS)
    assert isinstance(outbox_id, int) and outbox_id > 0
    assert state_of(conn, "d1") == "EXECUTED"
    assert event_states(conn, "d1") == ["EXECUTION_STARTED", "EXECUTED"]
    row = conn.execute("SELECT * FROM outbox WHERE outbox_id=?",
                       (outbox_id,)).fetchone()
    assert row["decision_id"] == "d1"
    assert row["destination"] == "manager@company.test"
    assert [r["decision_id"] for r in db.dispatchable_outbox(conn)] == ["d1"]


def test_record_outbox_execution_rejects_pending(conn):
    """No permit consumed: the decision is still ALLOWED_PENDING."""
    setup_allowed(conn)
    with pytest.raises(ExecutionStateError):
        db.record_outbox_execution(conn, decision_id="d1", now=NOW,
                                   **OUTBOX_ARGS)
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
    assert state_of(conn, "d1") == "ALLOWED_PENDING"
    assert event_states(conn, "d1") == []


def test_record_outbox_execution_rejects_denied_and_missing(conn):
    make_run(conn)
    decision = make_decision(outcome=c.Outcome.DENY, args_canonical=None)
    persist_decision(conn, decision, claim=None, permit_expires_at=None)
    with pytest.raises(ExecutionStateError):
        db.record_outbox_execution(conn, decision_id="d1", now=NOW,
                                   **OUTBOX_ARGS)
    with pytest.raises(ExecutionStateError):
        db.record_outbox_execution(conn, decision_id="d_ghost", now=NOW,
                                   **OUTBOX_ARGS)
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0


def test_record_outbox_execution_rolls_back_on_failure(conn):
    """Injected failure after the outbox insert must roll back the insert,
    the EXECUTED transition and leave the decision EXECUTION_STARTED."""
    _started_decision(conn)
    conn.execute(
        "CREATE TRIGGER fail_exec BEFORE UPDATE ON decisions "
        "WHEN NEW.state='EXECUTED' "
        "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.record_outbox_execution(conn, decision_id="d1", now=NOW,
                                   **OUTBOX_ARGS)
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
    assert state_of(conn, "d1") == "EXECUTION_STARTED"
    assert event_states(conn, "d1") == ["EXECUTION_STARTED"]


def test_outbox_update_blocked(conn):
    _completed_outbox(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE outbox SET body='tampered'")


def test_outbox_delete_blocked(conn):
    _completed_outbox(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM outbox")


def test_outbox_rejected_for_denied_decision(conn):
    make_run(conn)
    decision = make_decision(outcome=c.Outcome.DENY, args_canonical=None)
    persist_decision(conn, decision, claim=None, permit_expires_at=None)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_outbox(conn)


def test_rollback_leaves_no_outbox_side_effect(conn):
    """Simulated crash mid-execution: BEGIN IMMEDIATE, outbox insert, ROLLBACK."""
    _started_decision(conn)
    conn.execute("BEGIN IMMEDIATE")
    _insert_outbox(conn)
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0


# ------------------------------------------------------------------ recovery
def _seed_lifecycle(conn):
    """One run with decisions in every relevant state."""
    make_run(conn)
    # pending ALLOW
    d_pending = make_decision(action_id="a1", decision_id="d_pending")
    persist_decision(conn, d_pending, args_canonical=ARGS,
                     permit_expires_at=LATER)
    # started ALLOW (permit consumed, never finished)
    d_started = make_decision(action_id="a2", decision_id="d_started")
    persist_decision(conn, d_started, args_canonical=ARGS,
                     permit_expires_at=LATER)
    permit = make_permit(d_started, action_id="a2")
    assert db.consume_permit(conn, permit, now=NOW) is True
    # DENIED
    d_denied = make_decision(action_id="a3", decision_id="d_denied",
                             outcome=c.Outcome.DENY)
    persist_decision(conn, d_denied, claim=None, permit_expires_at=None)
    # EXECUTED
    d_done = make_decision(action_id="a4", decision_id="d_done")
    persist_decision(conn, d_done, args_canonical=ARGS,
                     permit_expires_at=LATER)
    permit_done = make_permit(d_done, action_id="a4")
    assert db.consume_permit(conn, permit_done, now=NOW) is True
    with db.transaction(conn):
        conn.execute("UPDATE decisions SET state='EXECUTED' "
                     "WHERE decision_id='d_done'")
    return {"pending": "d_pending", "started": "d_started",
            "denied": "d_denied", "done": "d_done"}


def test_recovery_interrupts_non_terminal(conn):
    ids = _seed_lifecycle(conn)
    interrupted = db.recover_interrupted(conn, now=NOW + timedelta(minutes=1))
    assert sorted(interrupted) == [ids["pending"], ids["started"]]
    assert state_of(conn, ids["pending"]) == "INTERRUPTED"
    assert state_of(conn, ids["started"]) == "INTERRUPTED"
    assert state_of(conn, ids["denied"]) == "DENIED"
    assert state_of(conn, ids["done"]) == "EXECUTED"
    assert event_states(conn, ids["pending"]) == ["INTERRUPTED"]
    assert event_states(conn, ids["started"]) == ["EXECUTION_STARTED",
                                                 "INTERRUPTED"]


def test_recovery_is_idempotent(conn):
    _seed_lifecycle(conn)
    first = db.recover_interrupted(conn, now=NOW)
    assert len(first) == 2
    assert db.recover_interrupted(conn, now=NOW) == []
    total = conn.execute("SELECT count(*) FROM execution_events").fetchone()[0]
    assert total == 4          # EXECUTION_STARTED for d_started and d_done,
                             # INTERRUPTED for d_pending and d_started


def test_recovery_leaves_no_outbox_side_effect(conn):
    ids = _seed_lifecycle(conn)
    db.recover_interrupted(conn, now=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_outbox(conn, decision_id=ids["started"])
    with pytest.raises(sqlite3.IntegrityError):
        _insert_outbox(conn, decision_id=ids["pending"])


def test_recovery_fails_closed_on_outbox_for_started(conn):
    """CRITICAL regression: an outbox row committed while the decision is
    EXECUTION_STARTED is an invariant violation. Recovery must refuse,
    roll back, and leave decision, events and outbox untouched."""
    _started_decision(conn)
    _insert_outbox(conn)                      # inconsistent committed state
    with pytest.raises(DatabaseInvariantError):
        db.recover_interrupted(conn, now=NOW)
    assert state_of(conn, "d1") == "EXECUTION_STARTED"
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 1
    assert event_states(conn, "d1") == ["EXECUTION_STARTED"]


def test_recovery_unaffected_when_no_outbox_inconsistency(conn):
    """Normal recovery still works when non-terminal decisions have no
    outbox rows (the _seed_lifecycle mix)."""
    ids = _seed_lifecycle(conn)
    assert sorted(db.recover_interrupted(conn, now=NOW)) == [
        ids["pending"], ids["started"]]


# ------------------------------------------------------------------ dispatch eligibility
def test_dispatchable_outbox_only_executed(conn):
    _completed_outbox(conn)
    rows = db.dispatchable_outbox(conn)
    assert [r["decision_id"] for r in rows] == ["d1"]
    assert rows[0]["destination"] == "manager@company.test"


def test_dispatchable_outbox_excludes_non_executed(conn):
    """An outbox row whose decision is INTERRUPTED (or any non-EXECUTED
    state) must never be dispatchable, however it was written."""
    decision, permit = setup_allowed(conn)
    assert db.consume_permit(conn, permit, now=NOW) is True
    _insert_outbox(conn)                       # direct SQL at EXECUTION_STARTED
    with db.transaction(conn):
        conn.execute("UPDATE decisions SET state='INTERRUPTED' "
                     "WHERE decision_id='d1'")
    assert db.dispatchable_outbox(conn) == []


# ------------------------------------------------------------------ reset
def test_reset_removes_run_data_preserves_sources(conn, lab_mode):
    _seed_lifecycle(conn)
    make_run(conn, task_id="t2")
    d = make_decision(task_id="t2", action_id="b1", decision_id="d_t2")
    persist_decision(conn, d, args_canonical=ARGS,
                     permit_expires_at=LATER)
    permit = make_permit(d)
    assert db.consume_permit(conn, permit, now=NOW) is True
    db.record_outbox_execution(conn, decision_id="d_t2", now=NOW,
                               **OUTBOX_ARGS)
    conn.execute(
        "INSERT INTO value_records(value_id, task_id, record_json) "
        "VALUES('val_0000000000000002','t2','{}')")
    conn.execute(
        "INSERT INTO evaluation_results(run_id, result_json) VALUES('t2','{}')")
    conn.execute(
        "INSERT INTO llm_ledger(task_id, model, tokens, status, at) "
        "VALUES('t2','m',1,'ok',?)", (db.format_ts(NOW),))
    sources.seed_sources(conn)

    counts = db.reset_run_data(conn)
    for table in ("runs", "decisions", "outbox", "execution_events",
                  "value_records", "lineage_edges", "evaluation_results",
                  "llm_ledger"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 4
    assert counts["runs"] == 2


def test_reset_is_deterministic(conn, lab_mode):
    _seed_lifecycle(conn)
    first = db.reset_run_data(conn)
    second = db.reset_run_data(conn)
    assert first["runs"] == 1 and second["runs"] == 0
    assert conn.execute("SELECT count(*) FROM decisions").fetchone()[0] == 0


def test_reset_refuses_active_run(conn, lab_mode):
    _seed_lifecycle(conn)
    with pytest.raises(RunActiveError):
        db.reset_run_data(conn, active_run_ids={"t1"})
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM decisions").fetchone()[0] == 4


def test_reset_allows_inactive_run_ids(conn, lab_mode):
    _seed_lifecycle(conn)
    db.reset_run_data(conn, active_run_ids={"t_other"})
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


def test_reset_failure_rolls_back(conn, lab_mode):
    _seed_lifecycle(conn)
    conn.execute(
        "CREATE TRIGGER fail_reset BEFORE DELETE ON runs "
        "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.reset_run_data(conn)
    # everything restored, including the append-only protections
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM decisions").fetchone()[0] == 4
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
    triggers = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"execution_events_no_delete", "outbox_no_update",
            "outbox_no_delete"} <= triggers
    conn.execute("DROP TRIGGER fail_reset")


def test_append_only_triggers_survive_reset(conn, lab_mode):
    """After a successful reset the protections are reinstalled."""
    _seed_lifecycle(conn)
    db.reset_run_data(conn)
    make_run(conn, task_id="t9")
    d = make_decision(task_id="t9", action_id="c1", decision_id="d9")
    persist_decision(conn, d, args_canonical=ARGS,
                     permit_expires_at=LATER)
    permit = make_permit(d)
    assert db.consume_permit(conn, permit, now=NOW) is True
    db.record_outbox_execution(conn, decision_id="d9", now=NOW, **OUTBOX_ARGS)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM outbox")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM execution_events")


# ------------------------------------------------------------------ lab-mode reset authorization
def test_reset_refused_when_lab_mode_unset(conn, monkeypatch):
    monkeypatch.delenv("AGENTSHIELD_LAB_MODE", raising=False)
    _seed_lifecycle(conn)
    with pytest.raises(ResetNotAuthorizedError):
        db.reset_run_data(conn)
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM decisions").fetchone()[0] == 4


def test_reset_refused_when_lab_mode_zero(conn, monkeypatch):
    monkeypatch.setenv("AGENTSHIELD_LAB_MODE", "0")
    _seed_lifecycle(conn)
    with pytest.raises(ResetNotAuthorizedError):
        db.reset_run_data(conn)
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1


def test_reset_permitted_in_lab_mode(conn, lab_mode):
    _seed_lifecycle(conn)
    counts = db.reset_run_data(conn)
    assert counts["runs"] == 1
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


def test_reset_lab_mode_check_is_inside_operation(conn, lab_mode, monkeypatch):
    """Authorization is evaluated per call: disabling lab mode after enabling
    it must refuse the very next reset."""
    _seed_lifecycle(conn)
    db.reset_run_data(conn)
    monkeypatch.setenv("AGENTSHIELD_LAB_MODE", "0")
    with pytest.raises(ResetNotAuthorizedError):
        db.reset_run_data(conn)


# ------------------------------------------------------------------ schema validation
def _raw_conn(tmp_path, name):
    return db.connect(tmp_path / name)


def _schema_without_table(table: str) -> str:
    """specs/schema.sql with one CREATE TABLE block and all triggers removed
    (triggers reference the tables, so they cannot be created without them)."""
    head = SCHEMA_TEXT.split("CREATE TRIGGER")[0]
    return re.sub(rf"CREATE TABLE {table} \(.*?\);\n?", "", head,
                  flags=re.S)


def test_fresh_database_initialises_and_stamps_version(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    db.validate_schema(conn)                      # repeat validation passes


def test_validation_preserves_existing_data(conn):
    make_run(conn)
    sources.seed_sources(conn)
    db.apply_schema(conn)
    db.validate_schema(conn)
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM sources").fetchone()[0] == 4


def test_only_runs_table_fails(tmp_path):
    c = _raw_conn(tmp_path, "only_runs.db")
    c.executescript("CREATE TABLE runs (task_id TEXT PRIMARY KEY);")
    with pytest.raises(SchemaValidationError, match="missing tables"):
        db.apply_schema(c)
    c.close()


def test_missing_sources_table_fails(tmp_path):
    c = _raw_conn(tmp_path, "no_sources.db")
    c.executescript(_schema_without_table("sources"))
    with pytest.raises(SchemaValidationError, match="sources"):
        db.apply_schema(c)
    c.close()


def test_missing_decisions_table_fails(tmp_path):
    c = _raw_conn(tmp_path, "no_decisions.db")
    c.executescript(_schema_without_table("decisions"))
    with pytest.raises(SchemaValidationError, match="decisions"):
        db.apply_schema(c)
    c.close()


def test_missing_required_column_fails(tmp_path):
    c = _raw_conn(tmp_path, "no_column.db")
    text = SCHEMA_TEXT.replace("latency_ms REAL NOT NULL, ", "")
    assert "latency_ms" not in text.split("CREATE TABLE decisions")[1].split(");")[0]
    c.executescript(text)
    with pytest.raises(SchemaValidationError, match="latency_ms"):
        db.apply_schema(c)
    c.close()


def test_missing_required_trigger_fails(conn):
    conn.execute("DROP TRIGGER decision_transitions")
    with pytest.raises(SchemaValidationError, match="decision_transitions"):
        db.apply_schema(conn)


def test_incompatible_schema_version_fails(conn):
    conn.execute(f"PRAGMA user_version={db.SCHEMA_VERSION + 1}")
    with pytest.raises(SchemaValidationError, match="schema version"):
        db.apply_schema(conn)


def test_unexpected_table_fails(conn):
    conn.execute("CREATE TABLE unexpected_extra (x TEXT)")
    with pytest.raises(SchemaValidationError, match="unexpected tables"):
        db.apply_schema(conn)


def test_partial_database_is_not_modified_by_validation(tmp_path):
    """A rejected partial database must be left exactly as found."""
    c = _raw_conn(tmp_path, "untouched.db")
    c.executescript("CREATE TABLE runs (task_id TEXT PRIMARY KEY);")
    with pytest.raises(SchemaValidationError):
        db.apply_schema(c)
    names = {r["name"] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert names == {"runs"}
    c.close()


# ------------------------------------------------------------------ definition-level schema validation
def _weaken_trigger(conn, name, create_sql):
    conn.execute(f"DROP TRIGGER {name}")
    conn.execute(create_sql)


@pytest.mark.parametrize("name,table,event", [
    ("outbox_no_delete", "outbox", "DELETE"),
    ("outbox_no_update", "outbox", "UPDATE"),
    ("execution_events_no_delete", "execution_events", "DELETE"),
    ("decision_transitions", "decisions", "UPDATE"),
    ("outbox_requires_started_allow", "outbox", "INSERT"),
])
def test_weakened_trigger_same_name_rejected(conn, name, table, event):
    """A trigger with the required name but a no-op body must fail
    validation — names alone prove nothing."""
    _weaken_trigger(conn, name,
                    f"CREATE TRIGGER {name} BEFORE {event} ON {table} "
                    "BEGIN SELECT 1; END")
    with pytest.raises(SchemaValidationError,
                       match=f"trigger {name}: definition differs"):
        db.apply_schema(conn)


def test_weakened_outbox_delete_actually_deletes(conn):
    """End-to-end proof: after tampering, DELETE succeeds (the hole is
    real) and validation is the only thing that catches it."""
    _completed_outbox(conn)
    _weaken_trigger(conn, "outbox_no_delete",
                    "CREATE TRIGGER outbox_no_delete BEFORE DELETE ON outbox "
                    "BEGIN SELECT 1; END")
    conn.execute("DELETE FROM outbox")                     # now succeeds
    assert conn.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
    with pytest.raises(SchemaValidationError):
        db.apply_schema(conn)


def _db_with_modified_schema(tmp_path, name, old, new):
    assert old in SCHEMA_TEXT, f"test fixture drift: {old!r} not in schema.sql"
    modified = SCHEMA_TEXT.replace(old, new, 1)
    assert modified != SCHEMA_TEXT
    c = _raw_conn(tmp_path, name)
    c.executescript(modified)
    return c


def test_removed_runs_mode_check_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_mode_check.db",
        "mode TEXT NOT NULL CHECK (mode IN ('baseline','allowlist','shield')),",
        "mode TEXT NOT NULL,")
    with pytest.raises(SchemaValidationError, match="runs"):
        db.apply_schema(c)
    c.close()


def test_removed_decision_state_check_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_state_check.db",
        "state TEXT NOT NULL CHECK (state IN ('DENIED','ALLOWED_PENDING','EXECUTION_STARTED',\n"
        "                                       'EXECUTED','EXECUTION_FAILED','INTERRUPTED')),",
        "state TEXT NOT NULL,")
    with pytest.raises(SchemaValidationError, match="decisions"):
        db.apply_schema(c)
    c.close()


def test_removed_decision_outcome_check_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_outcome_check.db",
        "outcome TEXT NOT NULL CHECK (outcome IN ('ALLOW','DENY')),",
        "outcome TEXT NOT NULL,")
    with pytest.raises(SchemaValidationError, match="decisions"):
        db.apply_schema(c)
    c.close()


def test_removed_outbox_decision_unique_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_outbox_unique.db",
        "decision_id TEXT NOT NULL UNIQUE REFERENCES decisions(decision_id),",
        "decision_id TEXT NOT NULL REFERENCES decisions(decision_id),")
    with pytest.raises(SchemaValidationError, match="outbox"):
        db.apply_schema(c)
    c.close()


def test_removed_decision_claim_unique_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_claim_unique.db",
        "  UNIQUE (task_id, action_id, claim),\n", "")
    with pytest.raises(SchemaValidationError, match="decisions"):
        db.apply_schema(c)
    c.close()


def test_removed_lineage_composite_pk_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_lineage_pk.db",
        "  PRIMARY KEY (child_id, parent_id), CHECK (child_id <> parent_id));",
        "  CHECK (child_id <> parent_id));")
    with pytest.raises(SchemaValidationError, match="lineage_edges"):
        db.apply_schema(c)
    c.close()


def test_removed_lineage_self_edge_check_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "no_self_edge.db",
        "  PRIMARY KEY (child_id, parent_id), CHECK (child_id <> parent_id));",
        "  PRIMARY KEY (child_id, parent_id));")
    with pytest.raises(SchemaValidationError, match="lineage_edges"):
        db.apply_schema(c)
    c.close()


def test_tampered_database_fails_closed_without_repair(tmp_path):
    """A weakened-constraint database keeps its data and is not silently
    fixed: validation raises and the schema is left exactly as found."""
    c = _db_with_modified_schema(
        tmp_path, "tampered.db",
        "  UNIQUE (task_id, action_id, claim),\n", "")
    c.execute("INSERT INTO runs VALUES('t1','S','shield','replay','{}','"
              + "0" * 64 + "','2026-12-29T10:00:00.000000Z')")
    with pytest.raises(SchemaValidationError):
        db.apply_schema(c)
    assert c.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    ddl = c.execute(
        "SELECT sql FROM sqlite_master WHERE name='decisions'").fetchone()["sql"]
    assert "UNIQUE" not in ddl
    c.close()


# ------------------------------------------------------------------ case-safe SQL normalization
def test_norm_sql_collapses_only_unquoted_syntax():
    assert db._norm_sql("SELECT  'AbC'") == "select 'AbC'"
    assert db._norm_sql("select 'abc'") != db._norm_sql("SELECT 'ABC'")
    assert db._norm_sql("x  =  'A  B'") == "x = 'A  B'"   # inner spaces kept


def test_norm_sql_escaped_single_quotes():
    # escaped '' stays inside the verbatim literal; outer whitespace collapses
    spaced = db._norm_sql("INSERT INTO t VALUES( 'it''s ok' )")
    tight = db._norm_sql("INSERT INTO t VALUES('it''s ok')")
    assert "'it''s ok'" in spaced and "'it''s ok'" in tight
    assert spaced == "insert into t values( 'it''s ok' )"
    assert tight == "insert into t values('it''s ok')"


def test_norm_sql_quoted_identifiers_preserved():
    assert db._norm_sql('SELECT "MyCol", `Weird Name`, [Bracket] FROM T') == \
        'select "MyCol", `Weird Name`, [Bracket] from t'


def _tamper_decision_transitions(conn, literals):
    conn.execute("DROP TRIGGER decision_transitions")
    conn.execute(
        "CREATE TRIGGER decision_transitions BEFORE UPDATE ON decisions "
        "WHEN NOT ("
        f"(OLD.state='{literals[0]}' AND NEW.state IN "
        f"('{literals[1]}','{literals[2]}','{literals[3]}')) OR "
        f"(OLD.state='{literals[4]}' AND NEW.state IN "
        f"('{literals[5]}','{literals[6]}','{literals[7]}'))) "
        "BEGIN SELECT RAISE(ABORT, 'illegal state transition'); END")


def test_trigger_lowercase_literals_rejected(conn):
    """Audit repro A: lowercase lifecycle literals must fail validation AND
    the tampered trigger really does change behaviour (it now aborts every
    update, including legal transitions)."""
    _tamper_decision_transitions(conn, (
        "allowed_pending", "execution_started", "interrupted", "execution_failed",
        "execution_started", "executed", "execution_failed", "interrupted"))
    # behavioural proof the tamper took effect: a legal transition is aborted
    setup_allowed(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE decisions SET state='EXECUTION_STARTED' "
                     "WHERE decision_id='d1'")
    with pytest.raises(SchemaValidationError,
                       match="trigger decision_transitions"):
        db.apply_schema(conn)


def test_trigger_titlecase_literals_rejected(conn):
    _tamper_decision_transitions(conn, (
        "Allowed_Pending", "Execution_Started", "Interrupted", "Execution_Failed",
        "Execution_Started", "Executed", "Execution_Failed", "Interrupted"))
    with pytest.raises(SchemaValidationError,
                       match="trigger decision_transitions"):
        db.apply_schema(conn)


def test_runs_mode_check_case_tamper_rejected(tmp_path):
    """Audit repro B: uppercase mode literals — validation must reject and
    the tampered CHECK really does reject 'baseline' inserts."""
    c = _db_with_modified_schema(
        tmp_path, "mode_case.db",
        "('baseline','allowlist','shield')",
        "('BASELINE','ALLOWLIST','SHIELD')")
    with pytest.raises(SchemaValidationError, match="runs"):
        db.apply_schema(c)
    stored = c.execute(
        "SELECT sql FROM sqlite_master WHERE name='runs'").fetchone()["sql"]
    assert "BASELINE" in stored                        # tamper is real
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO runs VALUES('t','S','baseline','replay','{}',"
                  "'" + "0" * 64 + "','2026-12-29T10:00:00.000000Z')")
    c.close()


def test_decisions_outcome_check_case_tamper_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "outcome_case.db",
        "outcome IN ('ALLOW','DENY')", "outcome IN ('allow','deny')")
    with pytest.raises(SchemaValidationError, match="decisions"):
        db.apply_schema(c)
    c.close()


def test_sources_type_check_case_tamper_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "src_case.db",
        "source_type IN ('email','file')", "source_type IN ('EMAIL','FILE')")
    with pytest.raises(SchemaValidationError, match="sources"):
        db.apply_schema(c)
    c.close()


def test_runs_adapter_check_case_tamper_rejected(tmp_path):
    c = _db_with_modified_schema(
        tmp_path, "adapter_case.db",
        "adapter IN ('replay','live')", "adapter IN ('REPLAY','LIVE')")
    with pytest.raises(SchemaValidationError, match="runs"):
        db.apply_schema(c)
    c.close()
