"""SQLite persistence layer (stdlib sqlite3 only).

Connection contract (normative, specs/schema.sql header):
  isolation_level=None, PRAGMA foreign_keys=ON, journal_mode=WAL,
busy_timeout=5000, and every write transaction begins with BEGIN IMMEDIATE.

The database path is application-controlled (DEFAULT_DB_PATH). It is never
built from model arguments, tool arguments, browser input or any untrusted
value.

Application-owned safety extensions (specs/ is frozen, decision recorded in
KNOWN_SPEC_ISSUES.md items 1 and 3):
  * PERMIT_CONSUME_SQL binds action_id and the exact permit expiry in
    addition to everything specs.contracts.CONSUME_PERMIT_SQL binds.
  * APPEND_ONLY_TRIGGER_STATEMENTS block DELETE on execution_events and
    UPDATE/DELETE on outbox, which the normative schema does not cover.
    reset_run_data drops and recreates them inside its transaction so the
    sanctioned reset path can clear run-owned rows; any failure rolls the
    drops back together with the deletes.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from specs import contracts as c

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "specs" / "schema.sql"
DEFAULT_DB_PATH = REPO_ROOT / "data" / "agentshield.db"

TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"          # fixed width: text order == time order

APPEND_ONLY_TRIGGER_NAMES = (
    "execution_events_no_delete",
    "outbox_no_update",
    "outbox_no_delete",
)
APPEND_ONLY_TRIGGER_STATEMENTS = (
    "CREATE TRIGGER execution_events_no_delete BEFORE DELETE ON execution_events "
    "BEGIN SELECT RAISE(ABORT, 'append only'); END;",
    "CREATE TRIGGER outbox_no_update BEFORE UPDATE ON outbox "
    "BEGIN SELECT RAISE(ABORT, 'append only'); END;",
    "CREATE TRIGGER outbox_no_delete BEFORE DELETE ON outbox "
    "BEGIN SELECT RAISE(ABORT, 'append only'); END;",
)

# Children before parents; `sources` is deliberately absent (seeded, preserved).
RUN_OWNED_TABLES = (
    "evaluation_results",
    "llm_ledger",
    "outbox",
    "execution_events",
    "decisions",
    "lineage_edges",
    "value_records",
    "runs",
)


class RunActiveError(RuntimeError):
    """reset_run_data refused because a run is still active."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_ts(value: datetime) -> str:
    """UTC, fixed-width 'YYYY-MM-DDTHH:MM:SS.ffffffZ'. Naive datetimes are
    rejected: their timezone is unknowable and must not be guessed."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime")
    return value.astimezone(timezone.utc).strftime(TS_FORMAT)


def connect(path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a connection with the normative pragmas. path must come from
    application configuration, never from untrusted input."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _ensure_append_only_triggers(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'")}
    for name, stmt in zip(APPEND_ONLY_TRIGGER_NAMES, APPEND_ONLY_TRIGGER_STATEMENTS):
        if name not in existing:
            conn.execute(stmt)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Apply specs/schema.sql unchanged, then install the app-owned
    append-only protections. Idempotent: safe to call on an initialised DB."""
    has_runs = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone()
    if not has_runs:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    _ensure_append_only_triggers(conn)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One BEGIN IMMEDIATE write transaction. Nested use is a programming
    error and raises before touching the database."""
    if conn.in_transaction:
        raise RuntimeError("nested transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


_DECISION_INSERT_SQL = """
INSERT INTO decisions(decision_id, task_id, action_id, claim, tool, args_canonical,
                      args_sha256, outcome, rule_ids, reason_code, evidence_json,
                      policy_version, policy_sha256, state, permit_expires_at,
                      latency_ms, decided_at)
VALUES (:decision_id, :task_id, :action_id, :claim, :tool, :args_canonical,
        :args_sha256, :outcome, :rule_ids, :reason_code, :evidence_json,
        :policy_version, :policy_sha256, :state, :permit_expires_at,
        :latency_ms, :decided_at)
"""


def insert_decision(conn: sqlite3.Connection, decision: c.PolicyDecision, *,
                    claim: int | None = 1, args_canonical: str | None = None,
                    permit_expires_at: datetime | None = None,
                    evidence_json: str = "[]",
                    latency_ms: float | None = None) -> None:
    """Persist a committed policy decision. DENY rows land in state DENIED;
    ALLOW rows land in ALLOWED_PENDING and may carry a permit expiry.
    Call inside transaction() when atomicity with other writes matters."""
    state = (c.State.DENIED if decision.outcome is c.Outcome.DENY
             else c.State.ALLOWED_PENDING)
    conn.execute(_DECISION_INSERT_SQL, {
        "decision_id": decision.decision_id,
        "task_id": decision.task_id,
        "action_id": decision.action_id,
        "claim": claim,
        "tool": decision.tool,
        "args_canonical": args_canonical,
        "args_sha256": decision.args_sha256,
        "outcome": decision.outcome.value,
        "rule_ids": c.canonical_json(list(decision.rule_ids)),
        "reason_code": decision.reason_code,
        "evidence_json": evidence_json,
        "policy_version": decision.policy_version,
        "policy_sha256": decision.policy_sha256,
        "state": state.value,
        "permit_expires_at": (format_ts(permit_expires_at)
                              if permit_expires_at is not None else None),
        "latency_ms": decision.latency_ms if latency_ms is None else latency_ms,
        "decided_at": format_ts(decision.decided_at),
    })


# Application-owned strict permit consumption. Supersedes
# specs.contracts.CONSUME_PERMIT_SQL by additionally binding action_id and the
# exact permit expiry, so a forged or mismatched permit can never consume a
# valid decision (KNOWN_SPEC_ISSUES.md item 1). rowcount must be exactly 1.
PERMIT_CONSUME_SQL = """
UPDATE decisions SET state='EXECUTION_STARTED'
 WHERE decision_id=:decision_id AND task_id=:task_id AND action_id=:action_id
   AND tool=:tool AND args_sha256=:args_sha256
   AND policy_sha256=:policy_sha256
   AND permit_expires_at=:expires_at
   AND permit_expires_at > :now
   AND outcome='ALLOW' AND state='ALLOWED_PENDING'
"""

_EVENT_INSERT_SQL = """
INSERT INTO execution_events(decision_id, state, error_code, at)
VALUES (:decision_id, :state, :error_code, :at)
"""


def consume_permit(conn: sqlite3.Connection, permit: c.ExecutionPermit, *,
                   now: datetime | None = None) -> bool:
    """One-use permit consumption in its own BEGIN IMMEDIATE transaction
    (doc 05 step T2). Validates the complete permit against the committed
    decision row: identity, action, tool, argument and policy digests, exact
    expiry, expiry vs current time, ALLOW outcome and ALLOWED_PENDING state.
    Returns True iff exactly one row transitioned; every mismatch, expired,
    forged or repeated permit fails closed with no side effect."""
    if c.sha256_text(permit.args_canonical) != permit.args_sha256:
        return False
    now = now or utc_now()
    with transaction(conn):
        cur = conn.execute(PERMIT_CONSUME_SQL, {
            "decision_id": permit.decision_id,
            "task_id": permit.task_id,
            "action_id": permit.action_id,
            "tool": permit.tool,
            "args_sha256": permit.args_sha256,
            "policy_sha256": permit.policy_sha256,
            "expires_at": format_ts(permit.expires_at),
            "now": format_ts(now),
        })
        if cur.rowcount != 1:
            return False
        conn.execute(_EVENT_INSERT_SQL, {
            "decision_id": permit.decision_id,
            "state": c.State.EXECUTION_STARTED.value,
            "error_code": None,
            "at": format_ts(now),
        })
        return True


def recover_interrupted(conn: sqlite3.Connection, *,
                        now: datetime | None = None) -> list[str]:
    """Startup recovery (doc 05 step 9): mark every ALLOWED_PENDING or
    EXECUTION_STARTED decision INTERRUPTED via specs.contracts.RECOVER_SQL and
    append the matching execution events, in one transaction. Terminal states
    are untouched; repeated runs are no-ops. No outbox row can exist for an
    interrupted decision because outbox inserts require EXECUTION_STARTED and
    side effects commit only together with EXECUTED."""
    now = now or utc_now()
    with transaction(conn):
        rows = conn.execute(
            "SELECT decision_id FROM decisions "
            "WHERE state IN ('ALLOWED_PENDING','EXECUTION_STARTED')").fetchall()
        if not rows:
            return []
        conn.execute(c.RECOVER_SQL)
        for row in rows:
            conn.execute(_EVENT_INSERT_SQL, {
                "decision_id": row["decision_id"],
                "state": c.State.INTERRUPTED.value,
                "error_code": None,
                "at": format_ts(now),
            })
        return [row["decision_id"] for row in rows]


def reset_run_data(conn: sqlite3.Connection, *,
                   active_run_ids: Iterable[str] = ()) -> dict[str, int]:
    """Delete all run-owned rows in foreign-key order, preserving seeded
    sources, the schema and the installed protections. Transactional: any
    failure rolls back deletes and trigger drops together.

    ACTIVITY BOUNDARY: the orchestrator/runner (T07/T08) does not exist yet,
    so this function cannot know which runs are live on its own. Callers MUST
    pass the task_ids of in-flight runs via active_run_ids; a non-empty
    intersection with stored runs refuses the reset. This check is only as
    complete as the caller's knowledge and is not production-ready until the
    runner integration lands."""
    active = set(active_run_ids)
    with transaction(conn):
        existing = {row["task_id"] for row in conn.execute("SELECT task_id FROM runs")}
        busy = existing & active
        if busy:
            raise RunActiveError(
                f"refusing reset: active runs {sorted(busy)}")
        for name in APPEND_ONLY_TRIGGER_NAMES:
            conn.execute(f"DROP TRIGGER {name}")
        counts: dict[str, int] = {}
        for table in RUN_OWNED_TABLES:
            counts[table] = conn.execute(f"DELETE FROM {table}").rowcount
        _ensure_append_only_triggers(conn)
        return counts
