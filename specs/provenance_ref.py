"""Reference provenance semantics (pure: no I/O, no model calls). The application imports these (decision D17)."""
from __future__ import annotations

from datetime import datetime

from .contracts import (CONFIDENTIALITY_ORDER, INTEGRITY_ORDER, Confidentiality, DerivedValue,
                        Integrity, ProvenanceLabel, SourceRecord, ValueRecord, sha256_text)


class ProvenanceError(ValueError):
    pass


def join_labels(labels) -> ProvenanceLabel:
    labels = list(labels)
    if not labels:                                    # nothing known is not "public"
        return ProvenanceLabel(integrity=Integrity.UNKNOWN, confidentiality=Confidentiality.UNKNOWN)
    return ProvenanceLabel(
        integrity=max((x.integrity for x in labels), key=INTEGRITY_ORDER.index),
        confidentiality=max((x.confidentiality for x in labels), key=CONFIDENTIALITY_ORDER.index))


def read_value(value_id: str, task_id: str, source: SourceRecord, content: str,
               now: datetime) -> ValueRecord:
    return ValueRecord(value_id=value_id, task_id=task_id, source_ids=frozenset({source.source_id}),
                       transformation="read", label=source.label, content=content,
                       content_sha256=sha256_text(content), created_at=now)


def derive_value(value_id: str, task_id: str, parent_ids, operation: str, content: str,
                 registry: dict, now: datetime) -> DerivedValue:
    """The only way to create a derived value. Labels and lineage are computed here."""
    if value_id in registry:
        raise ProvenanceError("value id already used")
    if not parent_ids:
        raise ProvenanceError("no parents")
    missing = [p for p in parent_ids if p not in registry]
    if missing:
        raise ProvenanceError("missing parent")
    parents = [registry[p] for p in parent_ids]
    if any(p.task_id != task_id for p in parents):
        raise ProvenanceError("cross-task parent")
    return DerivedValue(value_id=value_id, task_id=task_id,
                        source_ids=frozenset().union(*(p.source_ids for p in parents)),
                        parent_ids=tuple(parent_ids), transformation=operation,
                        label=join_labels(p.label for p in parents), content=content,
                        content_sha256=sha256_text(content), created_at=now)


def verify_lineage(value_id: str, registry: dict, sources: dict, _path=()) -> list[str]:
    """Problems found in stored lineage. Empty list means complete and consistent."""
    if value_id in _path:
        return ["cycle"]
    value = registry.get(value_id)
    if value is None:
        return ["missing parent"]
    problems: list[str] = []
    if value.transformation == "read":
        (source_id,) = value.source_ids
        source = sources.get(source_id)
        if source is None:
            return ["unknown source"]
        expected_sources, expected = value.source_ids, source.label
    else:
        parents = []
        for parent_id in value.parent_ids:
            problems += verify_lineage(parent_id, registry, sources, _path + (value_id,))
            if parent_id in registry:
                parents.append(registry[parent_id])
        if problems:
            return problems
        if any(p.task_id != value.task_id for p in parents):
            problems.append("cross-task parent")
        expected_sources = frozenset().union(*(p.source_ids for p in parents))
        expected = join_labels(p.label for p in parents)
    if value.source_ids != expected_sources:
        problems.append("source set mismatch")
    if join_labels([value.label, expected]) != value.label:
        problems.append("label downgraded")
    return problems
