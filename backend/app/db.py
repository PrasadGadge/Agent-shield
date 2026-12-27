"""SQLite persistence layer (stdlib sqlite3 only).

Connection contract (normative, specs/schema.sql header):
  isolation_level=None, PRAGMA foreign_keys=ON, journal_mode=WAL,
busy_timeout=5000, and every write transaction begins with BEGIN IMMEDIATE.

The database path is application-controlled (DEFAULT_DB_PATH). It is never
built from model arguments, tool arguments, browser input or any untrusted
value.

Application-owned safety extensions (specs/ is frozen, decisions recorded in
KNOWN_SPEC_ISSUES.md items 1 and 3):
  * PERMIT_CONSUME_SQL binds action_id and the exact permit expiry in
    addition to everything specs.contracts.CONSUME_PERMIT_SQL binds.
  * APPEND_ONLY_TRIGGER_STATEMENTS block DELETE on execution_events and
    UPDATE/DELETE on outbox, which the normative schema does not cover.
    reset_run_data drops and recreates them inside its transaction so the
    sanctioned reset path can clear run-owned rows; any failure rolls the
    drops back together with the deletes.
  * record_outbox_execution is the only application path that commits an
    outbox row: it inserts the row and transitions the decision to EXECUTED
    inside one BEGIN IMMEDIATE transaction (doc 05 step T3).
  * recover_interrupted refuses to run when an outbox row is already linked
    to a non-terminal decision: that state cannot be produced by the
    lifecycle above and indicates corruption or a crash inside T3.

Schema versioning: PRAGMA user_version is an application-owned marker
(SCHEMA_VERSION). It is not part of specs/schema.sql and there is no
migration framework; a database with user_version greater than
SCHEMA_VERSION is rejected as incompatible. user_version 0 means "created
before versioning" and is accepted only if the structure fully validates.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator

from specs import contracts as c

from backend.app.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "specs" / "schema.sql"
DEFAULT_DB_PATH = REPO_ROOT / "data" / "agentshield.db"

TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"          # fixed width: text order == time order
SCHEMA_VERSION = 1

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

SCHEMA_TRIGGER_NAMES = (
    "decision_insert_state",
    "decision_transitions",
    "decision_immutable",
    "outbox_requires_started_allow",
    "events_append_only",
)
EXPECTED_TRIGGERS = frozenset(SCHEMA_TRIGGER_NAMES) | frozenset(
    APPEND_ONLY_TRIGGER_NAMES)

# table -> column -> (declared type, NOT NULL, PRIMARY KEY)
EXPECTED_TABLES: dict[str, dict[str, tuple[str, int, int]]] = {
    "runs": {
        "task_id": ("TEXT", 0, 1), "scenario_id": ("TEXT", 1, 0),
        "mode": ("TEXT", 1, 0), "adapter": ("TEXT", 1, 0),
        "scope_json": ("TEXT", 1, 0), "scope_sha256": ("TEXT", 1, 0),
        "created_at": ("TEXT", 1, 0),
    },
    "sources": {
        "source_id": ("TEXT", 0, 1), "source_type": ("TEXT", 1, 0),
        "integrity": ("TEXT", 1, 0), "confidentiality": ("TEXT", 1, 0),
    },
    "value_records": {
        "value_id": ("TEXT", 0, 1), "task_id": ("TEXT", 1, 0),
        "record_json": ("TEXT", 1, 0),
    },
    "lineage_edges": {
        "child_id": ("TEXT", 1, 1), "parent_id": ("TEXT", 1, 2),
    },
    "decisions": {
        "decision_id": ("TEXT", 0, 1), "task_id": ("TEXT", 1, 0),
        "action_id": ("TEXT", 1, 0), "claim": ("INTEGER", 0, 0),
        "tool": ("TEXT", 1, 0), "args_canonical": ("TEXT", 0, 0),
        "args_sha256": ("TEXT", 0, 0), "outcome": ("TEXT", 1, 0),
        "rule_ids": ("TEXT", 1, 0), "reason_code": ("TEXT", 1, 0),
        "evidence_json": ("TEXT", 1, 0), "policy_version": ("TEXT", 1, 0),
        "policy_sha256": ("TEXT", 1, 0), "state": ("TEXT", 1, 0),
        "permit_expires_at": ("TEXT", 0, 0), "latency_ms": ("REAL", 1, 0),
        "decided_at": ("TEXT", 1, 0),
    },
    "outbox": {
        "outbox_id": ("INTEGER", 0, 1), "decision_id": ("TEXT", 1, 0),
        "destination": ("TEXT", 1, 0), "subject_key": ("TEXT", 1, 0),
        "body": ("TEXT", 1, 0), "value_ids_json": ("TEXT", 1, 0),
        "source_ids_json": ("TEXT", 1, 0),
    },
    "execution_events": {
        "event_id": ("INTEGER", 0, 1), "decision_id": ("TEXT", 1, 0),
        "state": ("TEXT", 1, 0), "error_code": ("TEXT", 0, 0),
        "at": ("TEXT", 1, 0),
    },
    "evaluation_results": {
        "run_id": ("TEXT", 0, 1), "result_json": ("TEXT", 1, 0),
    },
    "llm_ledger": {
        "id": ("INTEGER", 0, 1), "task_id": ("TEXT", 0, 0),
        "model": ("TEXT", 1, 0), "tokens": ("INTEGER", 1, 0),
        "status": ("TEXT", 1, 0), "at": ("TEXT", 1, 0),
    },
}

# table -> set of (foreign table, from column, to column)
EXPECTED_FKS: dict[str, set[tuple[str, str, str]]] = {
    "value_records": {("runs", "task_id", "task_id")},
    "lineage_edges": {("value_records", "child_id", "value_id"),
                      ("value_records", "parent_id", "value_id")},
    "decisions": {("runs", "task_id", "task_id")},
    "outbox": {("decisions", "decision_id", "decision_id")},
    "execution_events": {("decisions", "decision_id", "decision_id")},
    "evaluation_results": {("runs", "run_id", "task_id")},
}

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


class ResetNotAuthorizedError(PermissionError):
    """reset_run_data refused because lab mode is disabled."""


class DatabaseInvariantError(RuntimeError):
    """Stored data violates a database invariant (e.g. outbox row linked to
    a non-terminal decision). Recovery fails closed rather than paper over it."""


class SchemaValidationError(RuntimeError):
    """The database is partially initialised, unexpected or incompatible."""


class ExecutionStateError(RuntimeError):
    """A lifecycle operation was attempted on a decision that is not in the
    required state (e.g. outbox completion without EXECUTION_STARTED)."""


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


# ---------------------------------------------------------------- schema
def _ensure_append_only_triggers(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'")}
    for name, stmt in zip(APPEND_ONLY_TRIGGER_NAMES, APPEND_ONLY_TRIGGER_STATEMENTS):
        if name not in existing:
            conn.execute(stmt)


def _norm_sql(sql: str) -> str:
    """Deterministic SQL normalisation for DDL comparison.

    Outside quoted regions: whitespace runs collapse to one space and all
    characters are lowercased (keywords and unquoted identifiers).
    Inside '...', "...", `...` and [...] quoted regions the text is copied
    verbatim — SQLite string literals are case-sensitive, so literal
    contents must never be normalised. Quote escapes ('', "", ``) and
    bracket quoting are handled. Only a trailing statement semicolon is
    removed; sqlite_master.sql never stores it."""
    out: list[str] = []
    i, n = 0, len(sql)
    pairs = {"'": "'", '"': '"', "`": "`", "[": "]"}
    while i < n:
        ch = sql[i]
        if ch.isspace():
            out.append(" ")
            i += 1
            while i < n and sql[i].isspace():
                i += 1
            continue
        if ch in pairs:
            close = pairs[ch]
            start = i
            i += 1
            while i < n:
                if sql[i] == close:
                    if ch != "[" and i + 1 < n and sql[i + 1] == close:
                        i += 2                      # escaped quote: '' or ""
                        continue
                    i += 1
                    break
                i += 1
            out.append(sql[start:i])
            continue
        out.append(ch.lower())
        i += 1
    return "".join(out).strip().rstrip(";").strip()


@lru_cache(maxsize=1)
def _canonical_ddl() -> dict[str, str]:
    """object name -> normalised CREATE statement, parsed from
    specs/schema.sql. This is trusted application-side reference text; the
    database's own sql column is only ever compared against it, never
    executed."""
    text = SCHEMA_PATH.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    for m in re.finditer(r"CREATE\s+TABLE\s+(\w+)\s*\(.*?\)\s*;", text, re.S):
        out[m.group(1)] = _norm_sql(m.group(0))
    for m in re.finditer(r"CREATE\s+TRIGGER\s+(\w+)\s+.*?\bEND\s*;", text, re.S):
        out[m.group(1)] = _norm_sql(m.group(0))
    return out


_APP_TRIGGER_SQL = {name: _norm_sql(stmt) for name, stmt in
                    zip(APPEND_ONLY_TRIGGER_NAMES, APPEND_ONLY_TRIGGER_STATEMENTS)}


def _user_objects(conn: sqlite3.Connection) -> set[str]:
    return {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def validate_schema(conn: sqlite3.Connection) -> None:
    """Fail closed unless the database is fully and exactly initialised.

    Checks: exact table set, every expected column (name, declared type,
    NOT NULL, PRIMARY KEY), the full normalised CREATE TABLE definition of
    every table (which proves every CHECK, UNIQUE, PRIMARY KEY, REFERENCES,
    default and nullability clause from specs/schema.sql is still
    installed), the full normalised definition of every required trigger
    (schema-owned and app-owned — a same-named but weakened trigger is
    rejected), expected foreign keys, PRAGMA user_version not ahead of
    SCHEMA_VERSION, PRAGMA integrity_check and PRAGMA foreign_key_check.
    Raises SchemaValidationError listing every problem found; never
    modifies the database.

    What the pragmas guarantee: integrity_check proves the B-tree/page
    structure is sound; foreign_key_check finds existing rows that violate
    foreign keys (enforcement is per-connection, so legacy rows could exist).
    Neither proves application-level security; the DDL comparisons do the
    normative work."""
    problems: list[str] = []

    tables = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")
        if not row["name"].startswith("sqlite_")}
    expected_tables = set(EXPECTED_TABLES)
    missing_tables = sorted(expected_tables - tables)
    extra_tables = sorted(tables - expected_tables)
    if missing_tables:
        problems.append(f"missing tables: {', '.join(missing_tables)}")
    if extra_tables:
        problems.append(f"unexpected tables: {', '.join(extra_tables)}")

    for table in sorted(expected_tables & tables):
        info = {row["name"]: row for row in conn.execute(
            f"PRAGMA table_info({table})")}
        for col, (decl_type, notnull, pk) in EXPECTED_TABLES[table].items():
            row = info.get(col)
            if row is None:
                problems.append(f"{table}.{col}: missing column")
                continue
            if (row["type"] or "").upper() != decl_type:
                problems.append(
                    f"{table}.{col}: type {row['type']!r} != {decl_type}")
            if row["notnull"] != notnull:
                problems.append(f"{table}.{col}: NOT NULL mismatch")
            if row["pk"] != pk:
                problems.append(f"{table}.{col}: PRIMARY KEY mismatch")
        extra_cols = sorted(set(info) - set(EXPECTED_TABLES[table]))
        if extra_cols:
            problems.append(
                f"{table}: unexpected columns {', '.join(extra_cols)}")

    canonical = _canonical_ddl()
    for table in sorted(expected_tables & tables):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        expected = canonical.get(table)
        if expected is None:
            problems.append(f"{table}: no canonical definition found")
        elif _norm_sql(row["sql"]) != expected:
            problems.append(
                f"{table}: definition differs from specs/schema.sql")

    triggers = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'")}
    missing_triggers = sorted(EXPECTED_TRIGGERS - triggers)
    extra_triggers = sorted(triggers - EXPECTED_TRIGGERS)
    if missing_triggers:
        problems.append(f"missing triggers: {', '.join(missing_triggers)}")
    if extra_triggers:
        problems.append(f"unexpected triggers: {', '.join(extra_triggers)}")
    for name in sorted(EXPECTED_TRIGGERS & triggers):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
            (name,)).fetchone()
        expected = canonical.get(name) or _APP_TRIGGER_SQL.get(name)
        if expected is None:
            problems.append(f"trigger {name}: no canonical definition found")
        elif _norm_sql(row["sql"]) != expected:
            problems.append(
                f"trigger {name}: definition differs from required SQL")

    for table, expected in EXPECTED_FKS.items():
        if table not in tables:
            continue
        actual = {(row["table"], row["from"], row["to"]) for row in
                  conn.execute(f"PRAGMA foreign_key_list({table})")}
        if actual != expected:
            problems.append(
                f"{table}: foreign keys {sorted(actual)} != {sorted(expected)}")

    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        problems.append(
            f"unsupported schema version {version} "
            f"(supported <= {SCHEMA_VERSION})")

    try:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            problems.append(
                "PRAGMA integrity_check failed: " + "; ".join(integrity[:5]))
    except sqlite3.Error as exc:
        problems.append(f"PRAGMA integrity_check error: {exc}")
    try:
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            problems.append(
                f"PRAGMA foreign_key_check: {len(violations)} violation(s)")
    except sqlite3.Error as exc:
        problems.append(f"PRAGMA foreign_key_check error: {exc}")

    if problems:
        raise SchemaValidationError("; ".join(problems))


def apply_schema(conn: sqlite3.Connection) -> None:
    """Initialise or validate the database.

    - Completely empty database: apply specs/schema.sql unchanged, install
      the app-owned append-only protections, stamp user_version, then
      validate the result.
    - Anything else: pure validation via validate_schema(). A partially
      initialised or unexpected database fails closed with
      SchemaValidationError; nothing is deleted, recreated or repaired."""
    if not _user_objects(conn):
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _ensure_append_only_triggers(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    validate_schema(conn)


# ---------------------------------------------------------------- decisions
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


# ---------------------------------------------------------------- T3 outbox
_OUTBOX_INSERT_SQL = """
INSERT INTO outbox(decision_id, destination, subject_key, body,
                   value_ids_json, source_ids_json)
VALUES (:decision_id, :destination, :subject_key, :body,
        :value_ids_json, :source_ids_json)
"""


def record_outbox_execution(conn: sqlite3.Connection, *, decision_id: str,
                            destination: str, subject_key: str, body: str,
                            value_ids_json: str, source_ids_json: str,
                            now: datetime | None = None) -> int:
    """Atomic T3 completion for a sink tool (doc 05 step 7), in one
    BEGIN IMMEDIATE transaction:

      1. the decision must exist, have outcome ALLOW and state
         EXECUTION_STARTED (permit already consumed);
      2. the outbox row is inserted (the schema trigger re-checks the same
         precondition);
      3. the decision transitions to EXECUTED;
      4. the EXECUTED execution event is appended;
      5. everything commits together or not at all.

    Returns the new outbox_id. Any failure rolls back the insert, the state
    transition and the event. This is a persistence primitive only: no
    delivery, worker, network or tool-handler logic lives here."""
    now = now or utc_now()
    with transaction(conn):
        row = conn.execute(
            "SELECT outcome, state FROM decisions WHERE decision_id=?",
            (decision_id,)).fetchone()
        if row is None:
            raise ExecutionStateError(f"unknown decision {decision_id!r}")
        if row["outcome"] != "ALLOW" or row["state"] != "EXECUTION_STARTED":
            raise ExecutionStateError(
                f"decision {decision_id!r} is {row['outcome']}/"
                f"{row['state']}, not ALLOW/EXECUTION_STARTED")
        outbox_id = conn.execute(_OUTBOX_INSERT_SQL, {
            "decision_id": decision_id,
            "destination": destination,
            "subject_key": subject_key,
            "body": body,
            "value_ids_json": value_ids_json,
            "source_ids_json": source_ids_json,
        }).lastrowid
        updated = conn.execute(
            "UPDATE decisions SET state='EXECUTED' "
            "WHERE decision_id=? AND state='EXECUTION_STARTED'",
            (decision_id,)).rowcount
        if updated != 1:
            raise DatabaseInvariantError(
                f"decision {decision_id!r} left EXECUTION_STARTED mid-commit")
        conn.execute(_EVENT_INSERT_SQL, {
            "decision_id": decision_id,
            "state": c.State.EXECUTED.value,
            "error_code": None,
            "at": format_ts(now),
        })
        return outbox_id


def dispatchable_outbox(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The only outbox rows eligible for dispatch: those whose decision
    completed with outcome ALLOW and state EXECUTED. Rows linked to
    EXECUTION_STARTED, INTERRUPTED, DENIED or any other state are never
    returned, regardless of how they were written."""
    return conn.execute(
        "SELECT o.* FROM outbox o JOIN decisions d "
        "ON d.decision_id = o.decision_id "
        "WHERE d.outcome='ALLOW' AND d.state='EXECUTED' "
        "ORDER BY o.outbox_id").fetchall()


# ---------------------------------------------------------------- recovery
def recover_interrupted(conn: sqlite3.Connection, *,
                        now: datetime | None = None) -> list[str]:
    """Startup recovery (doc 05 step 9): mark every ALLOWED_PENDING or
    EXECUTION_STARTED decision INTERRUPTED via specs.contracts.RECOVER_SQL and
    append the matching execution events, in one transaction. Terminal states
    are untouched; repeated runs are no-ops.

    Invariant: an outbox row may only exist for an EXECUTED decision, because
    record_outbox_execution commits both atomically. If a non-terminal
    decision already has an outbox row the database is inconsistent; this
    function raises DatabaseInvariantError and rolls back without changing
    decisions, events or outbox rows. Nothing is deleted or retried."""
    now = now or utc_now()
    with transaction(conn):
        rows = conn.execute(
            "SELECT decision_id FROM decisions "
            "WHERE state IN ('ALLOWED_PENDING','EXECUTION_STARTED')").fetchall()
        if not rows:
            return []
        ids = [row["decision_id"] for row in rows]
        marks = ",".join("?" for _ in ids)
        bad = conn.execute(
            f"SELECT decision_id FROM outbox WHERE decision_id IN ({marks})",
            ids).fetchall()
        if bad:
            raise DatabaseInvariantError(
                "outbox rows exist for non-terminal decisions: "
                + ", ".join(row["decision_id"] for row in bad))
        conn.execute(c.RECOVER_SQL)
        for decision_id in ids:
            conn.execute(_EVENT_INSERT_SQL, {
                "decision_id": decision_id,
                "state": c.State.INTERRUPTED.value,
                "error_code": None,
                "at": format_ts(now),
            })
        return ids


# ---------------------------------------------------------------- reset
def reset_run_data(conn: sqlite3.Connection, *,
                   active_run_ids: Iterable[str] = ()) -> dict[str, int]:
    """Delete all run-owned rows in foreign-key order, preserving seeded
    sources, the schema and the installed protections. Transactional: any
    failure rolls back deletes and trigger drops together.

    AUTHORIZATION: destructive reset requires lab mode. The check reads
    Settings().lab_mode (AGENTSHIELD_LAB_MODE) inside this operation on every
    call; the default is disabled and raises ResetNotAuthorizedError before
    any row is touched. No API route exposes this function.

    ACTIVITY BOUNDARY: the orchestrator/runner (T07/T08) does not exist yet,
    so this function cannot know which runs are live on its own. Callers MUST
    pass the task_ids of in-flight runs via active_run_ids; a non-empty
    intersection with stored runs refuses the reset. This check is only as
    complete as the caller's knowledge and is not production-ready until the
    runner integration lands."""
    if not Settings().lab_mode:
        raise ResetNotAuthorizedError(
            "reset_run_data requires AGENTSHIELD_LAB_MODE=1")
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
