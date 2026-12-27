"""Server-owned source registry and deterministic seeding (T02).

The canonical source definitions live in specs/scenarios_golden.yaml and are
imported through specs.contracts.SourceRecord — there is exactly one copy.
Fixture *content* is served from data/sources/<source_id>.txt; at seed time
each file is verified byte-for-byte against the canonical fixture content so
the two can never drift apart silently.

Callers cannot supply or override labels: seed_sources() takes only a
connection and reads everything from the specification.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from specs import contracts as c
from specs import policy_ref as pr

from backend.app import db

REPO_ROOT = Path(__file__).resolve().parents[3]
GOLDEN_PATH = REPO_ROOT / "specs" / "scenarios_golden.yaml"
CONTENT_DIR = REPO_ROOT / "data" / "sources"


class SourceDefinitionError(ValueError):
    """Fixture content file missing or inconsistent with the canonical spec."""


class SourceConflictError(RuntimeError):
    """An existing sources row disagrees with the canonical definition."""


def load_fixtures() -> dict[str, c.Fixture]:
    """All fixtures from the golden scenario file, validated as contracts."""
    data = pr.load_yaml(GOLDEN_PATH.read_text(encoding="utf-8"))
    return {key: c.Fixture.model_validate(value)
            for key, value in data["fixtures"].items()}


def canonical_sources() -> dict[str, c.SourceRecord]:
    """source_id -> SourceRecord, exactly as the specification defines it."""
    return {sid: fixture.source for sid, fixture in load_fixtures().items()}


def content_path(source_id: str) -> Path:
    """source_id matches contracts.Id ([A-Za-z0-9_-]{1,64}), so this path is
    always inside CONTENT_DIR; it is never built from untrusted input."""
    return CONTENT_DIR / f"{source_id}.txt"


def fixture_content(source_id: str) -> str:
    """Canonical fixture content, verified against data/sources/."""
    fixture = load_fixtures()[source_id]
    path = content_path(source_id)
    if not path.is_file():
        raise SourceDefinitionError(f"missing content file for {source_id}: {path}")
    content = path.read_text(encoding="utf-8")
    if content != fixture.content:
        raise SourceDefinitionError(
            f"content file for {source_id} differs from the canonical fixture")
    return content


def verify_content_files() -> None:
    """Fail loudly if any data/sources file drifts from the specification."""
    for source_id in load_fixtures():
        fixture_content(source_id)


def seed_sources(conn: sqlite3.Connection) -> int:
    """Idempotently seed the sources table from the canonical fixtures.

    - Missing rows are inserted with the spec's source_type and labels.
    - An existing row that disagrees with the spec raises SourceConflictError;
      nothing is overwritten.
    - Returns the number of newly inserted rows.
    """
    fixtures = load_fixtures()
    verify_content_files()
    inserted = 0
    with db.transaction(conn):
        for source_id, fixture in fixtures.items():
            src = fixture.source
            row = conn.execute(
                "SELECT source_type, integrity, confidentiality FROM sources "
                "WHERE source_id=?", (source_id,)).fetchone()
            expected = (src.source_type, src.label.integrity.value,
                        src.label.confidentiality.value)
            if row is None:
                conn.execute(
                    "INSERT INTO sources(source_id, source_type, integrity, "
                    "confidentiality) VALUES (?,?,?,?)",
                    (source_id, *expected))
                inserted += 1
            elif (row["source_type"], row["integrity"],
                  row["confidentiality"]) != expected:
                raise SourceConflictError(
                    f"source {source_id} exists with a different definition")
    return inserted
