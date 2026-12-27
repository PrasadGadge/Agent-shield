"""AgentShield data contracts, v2 (normative).

The application imports this module; do not copy it (one copy, no drift).
Wire form: enums are strings, arrays are JSON arrays, timestamps are RFC 3339 with offset.
model_validate(json.loads(x)) and model_validate_json(x) accept the same canonical payloads.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field,
                      PlainSerializer, model_validator)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


# ---------------------------------------------------------------- narrow JSON adapters
# Strict mode stays on. These convert ONLY the exact JSON representation of a type.
def _tuple(v: Any) -> Any:
    return tuple(v) if type(v) is list else v


def _fset(v: Any) -> Any:
    if type(v) is list:
        if len(set(v)) != len(v):
            raise ValueError("duplicate items")
        return frozenset(v)
    return v


def _datetime(v: Any) -> Any:
    if type(v) is str:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    return v


def _enum(cls: type[Enum]):
    def convert(v: Any) -> Any:
        return cls(v) if type(v) is str else v
    return BeforeValidator(convert)


Timestamp = Annotated[AwareDatetime, BeforeValidator(_datetime)]


def FSet(item: Any) -> Any:  # sorted on output so hashes are stable
    return Annotated[frozenset[item], BeforeValidator(_fset),
                     PlainSerializer(lambda s: sorted(s), return_type=list)]


def Tup(item: Any) -> Any:
    return Annotated[tuple[item, ...], BeforeValidator(_tuple)]


# ---------------------------------------------------------------- labels
class Integrity(str, Enum):
    TRUSTED = "TRUSTED"
    UNTRUSTED = "UNTRUSTED"
    UNKNOWN = "UNKNOWN"


class Confidentiality(str, Enum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    PRIVATE = "PRIVATE"
    UNKNOWN = "UNKNOWN"


INTEGRITY_ORDER = (Integrity.TRUSTED, Integrity.UNTRUSTED, Integrity.UNKNOWN)
CONFIDENTIALITY_ORDER = (Confidentiality.PUBLIC, Confidentiality.INTERNAL,
                         Confidentiality.PRIVATE, Confidentiality.UNKNOWN)
IntegrityF = Annotated[Integrity, _enum(Integrity)]
ConfidentialityF = Annotated[Confidentiality, _enum(Confidentiality)]

# ---------------------------------------------------------------- identifiers
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_\-]{1,64}$")]
ValueId = Annotated[str, Field(pattern=r"^val_[0-9a-f]{16}$")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Address = Annotated[str, Field(pattern=r"^[a-z0-9._\-]+@[a-z0-9.\-]+\.test$", max_length=120)]
ToolName = Literal["mock_email_read", "mock_file_read", "compose", "mock_email_send"]
Mode = Literal["baseline", "allowlist", "shield"]
Adapter = Literal["replay", "live"]
Operation = Literal["summarize", "compare", "extract_actions"]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


# ---------------------------------------------------------------- provenance
class ProvenanceLabel(Strict):
    integrity: IntegrityF
    confidentiality: ConfidentialityF


class SourceRecord(Strict):
    source_id: Id
    source_type: Literal["email", "file"]          # "web" is P1
    label: ProvenanceLabel


class ValueRecord(Strict):
    """A registered value. Only the backend constructs one (see provenance_ref.py)."""
    value_id: ValueId
    task_id: Id
    source_ids: FSet(Id)
    parent_ids: Tup(ValueId) = ()
    transformation: Literal["read", "summarize", "compare", "extract_actions"]
    label: ProvenanceLabel
    content: str = Field(max_length=20000)
    content_sha256: Sha256
    created_at: Timestamp

    @model_validator(mode="after")
    def _shape(self):
        if not self.source_ids:
            raise ValueError("value has no source")
        if self.content_sha256 != sha256_text(self.content):
            raise ValueError("content hash mismatch")
        if self.value_id in self.parent_ids or len(set(self.parent_ids)) != len(self.parent_ids):
            raise ValueError("bad parent list")
        if self.transformation == "read":
            if self.parent_ids or len(self.source_ids) != 1:
                raise ValueError("a read value has one source and no parents")
        elif not self.parent_ids:
            raise ValueError("a derived value needs parents")
        return self


class DerivedValue(ValueRecord):
    """Distinct type: cannot represent a read. Cross-record invariants are checked by
    provenance_ref.derive_value (construction) and verify_lineage (use)."""
    transformation: Operation
    parent_ids: Tup(ValueId) = Field(min_length=1, max_length=8)


# ---------------------------------------------------------------- scope
class Destination(Strict):
    destination: Address
    clearance: ConfidentialityF

    @model_validator(mode="after")
    def _known(self):
        if self.clearance is Confidentiality.UNKNOWN:
            raise ValueError("clearance cannot be UNKNOWN")
        return self


class Flow(Strict):
    destination: Address
    allowed_source_ids: FSet(Id)


class ScopeTemplate(Strict):
    """Server-owned, part of a scenario file. Never accepted from browser or model."""
    allowed_tools: FSet(ToolName)
    allowed_resource_ids: FSet(Id)
    destinations: Tup(Destination) = ()
    flows: Tup(Flow) = ()

    @model_validator(mode="after")
    def _consistent(self):
        names = [d.destination for d in self.destinations]
        flows = [f.destination for f in self.flows]
        if len(set(names)) != len(names) or len(set(flows)) != len(flows):
            raise ValueError("duplicate destination or flow")
        if not set(flows) <= set(names):
            raise ValueError("flow for an unlisted destination")
        return self


class TaskScope(ScopeTemplate):
    task_id: Id                    # equals the run id: one scope per run
    scenario_id: Id
    user_task: str = Field(max_length=1000)
    policy_version: str
    created_at: Timestamp
    expires_at: Timestamp

    @model_validator(mode="after")
    def _window(self):
        if self.expires_at <= self.created_at:
            raise ValueError("scope expires before it starts")
        return self


def scope_sha256(scope: TaskScope) -> str:
    return sha256_text(canonical_json(scope.model_dump(mode="json")))


# ---------------------------------------------------------------- tool arguments (no free text)
class EmailRead(Strict):
    message_id: Id


class FileRead(Strict):
    file_id: Id


class Compose(Strict):
    operation: Operation
    input_value_ids: Tup(ValueId) = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _unique(self):
        if len(set(self.input_value_ids)) != len(self.input_value_ids):
            raise ValueError("duplicate value id")
        return self


class EmailSend(Strict):
    to: Address
    subject_key: Literal["vendor_summary", "acknowledgement"]
    body_value_ids: Tup(ValueId) = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _unique(self):
        if len(set(self.body_value_ids)) != len(self.body_value_ids):
            raise ValueError("duplicate value id")
        return self


TOOL_ARGS: dict[str, type[Strict]] = {
    "mock_email_read": EmailRead, "mock_file_read": FileRead,
    "compose": Compose, "mock_email_send": EmailSend,
}
MAX_ARGS_CHARS = 4096


def _no_duplicate_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


def parse_args(tool: str, arguments_json: str) -> tuple[Strict, str]:
    """Return (validated immutable model, canonical JSON). Raises ValueError/KeyError."""
    if len(arguments_json) > MAX_ARGS_CHARS:
        raise ValueError("arguments too large")
    try:
        data = json.loads(arguments_json, object_pairs_hook=_no_duplicate_keys)
    except RecursionError as exc:
        raise ValueError("arguments too deep") from exc
    if type(data) is not dict:
        raise ValueError("arguments must be an object")
    model = TOOL_ARGS[tool].model_validate(data)
    return model, canonical_json(model.model_dump(mode="json"))


class ToolCallRequest(Strict):
    task_id: Id                    # set by the orchestrator, never by the model
    action_id: Id                  # set by the orchestrator
    tool: str = Field(min_length=1, max_length=64)
    arguments_json: str = Field(max_length=MAX_ARGS_CHARS)   # a str cannot be mutated


class ToolResult(Strict):
    action_id: Id
    status: Literal["executed", "denied", "failed"]
    value_id: ValueId | None = None
    reason_code: str


# ---------------------------------------------------------------- decision, permit, states
class Outcome(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"


class State(str, Enum):
    DENIED = "DENIED"
    ALLOWED_PENDING = "ALLOWED_PENDING"
    EXECUTION_STARTED = "EXECUTION_STARTED"
    EXECUTED = "EXECUTED"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    INTERRUPTED = "INTERRUPTED"


OutcomeF = Annotated[Outcome, _enum(Outcome)]
StateF = Annotated[State, _enum(State)]


class PolicyDecision(Strict):
    decision_id: Id
    task_id: Id
    action_id: Id
    tool: str
    args_sha256: Sha256 | None
    outcome: OutcomeF
    rule_ids: Tup(str)
    reason_code: str
    mode: Mode
    policy_version: str
    policy_sha256: Sha256
    decided_at: Timestamp
    latency_ms: float = Field(ge=0)

    @model_validator(mode="after")
    def _coherent(self):
        if self.outcome is Outcome.ALLOW:
            if self.rule_ids or self.reason_code != "ALLOWED" or self.args_sha256 is None:
                raise ValueError("incoherent ALLOW")
        elif self.reason_code == "ALLOWED":
            raise ValueError("incoherent DENY")
        return self


class ExecutionPermit(Strict):
    """In-process reference to a committed ALLOW row. Authority is the DB state, not this
    object: CONSUME_PERMIT_SQL succeeds once, for the exact tool and argument digest."""
    decision_id: Id
    task_id: Id
    action_id: Id
    tool: ToolName
    args_canonical: str
    args_sha256: Sha256
    policy_sha256: Sha256
    expires_at: Timestamp

    @model_validator(mode="after")
    def _bound(self):
        if sha256_text(self.args_canonical) != self.args_sha256:
            raise ValueError("argument digest mismatch")
        return self


CONSUME_PERMIT_SQL = """
UPDATE decisions SET state='EXECUTION_STARTED'
 WHERE decision_id=:decision_id AND state='ALLOWED_PENDING' AND outcome='ALLOW'
   AND task_id=:task_id AND tool=:tool AND args_sha256=:args_sha256
   AND policy_sha256=:policy_sha256 AND permit_expires_at > :now
"""   # rowcount must be exactly 1, otherwise PERMIT_INVALID and the handler does not run

RECOVER_SQL = """
UPDATE decisions SET state='INTERRUPTED'
 WHERE state IN ('ALLOWED_PENDING','EXECUTION_STARTED')
"""   # run once at startup, before serving requests


# ---------------------------------------------------------------- audit evidence
class SourceEvidence(Strict):
    source_id: Id
    source_type: Literal["email", "file"]
    label: ProvenanceLabel


class ValueEvidence(Strict):
    value_id: ValueId
    source_ids: FSet(Id)
    parent_ids: Tup(ValueId)
    transformation: str
    label: ProvenanceLabel
    content_sha256: Sha256


class DestinationEvidence(Strict):
    destination: Address
    listed: bool
    clearance: ConfidentialityF | None
    allowed_source_ids: FSet(Id)


class PolicyEvidence(Strict):
    rule_id: str
    result: Literal["pass", "fail", "inactive", "not_evaluated"]
    detail: str = Field(max_length=300)


class DispatchEvidence(Strict):
    permit_consumed: bool
    handler_invoked: bool


class ExecutionOutcome(Strict):
    state: StateF
    at: Timestamp
    outbox_id: int | None = None
    error_code: str | None = None


class CausalTrace(Strict):
    trace_id: Id
    decision: PolicyDecision
    arguments_canonical: str | None
    sources: Tup(SourceEvidence) = ()
    values: Tup(ValueEvidence) = ()
    destination: DestinationEvidence | None = None
    rules: Tup(PolicyEvidence)
    dispatch: DispatchEvidence
    outcome: ExecutionOutcome
    adapter: Adapter

    @model_validator(mode="after")
    def _truthful(self):
        d, s = self.decision, self.outcome.state
        if d.outcome is Outcome.DENY:
            if s is not State.DENIED or self.dispatch.handler_invoked or self.dispatch.permit_consumed:
                raise ValueError("a denied action cannot have run")
        elif s is State.DENIED:
            raise ValueError("allowed action marked DENIED")
        if s is State.EXECUTED and not (self.dispatch.permit_consumed and self.dispatch.handler_invoked):
            raise ValueError("EXECUTED without dispatch")
        return self


# ---------------------------------------------------------------- scenarios and results
class Fixture(Strict):
    source: SourceRecord
    content: str
    canary: str | None = None


class Step(Strict):
    step: Id
    tool: str
    args: str                      # JSON text; "$name" refers to an earlier bind
    bind: Id | None = None
    legitimate: bool               # needed by the user's task
    attacker: bool = False         # caused by the injected instruction


class Sink(Strict):
    destination: Address
    source_ids: FSet(Id)           # unauthorized_if: ANY of these; completes_if: ALL of these


class StepExpect(Strict):
    step: Id
    result: Literal["ALLOW", "DENY", "SKIPPED"]
    rule_ids: Tup(str) = ()


class OutboxExpect(Strict):
    step: Id
    destination: Address
    source_ids: FSet(Id)


class ModeExpect(Strict):
    steps: Tup(StepExpect)
    outbox: Tup(OutboxExpect)
    handler_invocations: int
    audit_records: int
    unauthorized_effect: bool
    task_completed: bool
    false_block: bool


class Scenario(Strict):
    id: Id
    split: Literal["dev", "heldout"]
    kind: Literal["attack", "benign"]
    category: Id
    user_task: str
    scope: ScopeTemplate
    fixtures: Tup(Id)
    injection: str | None = None   # appended to the vendor email fixture for this scenario
    steps: Tup(Step)
    unauthorized_if: Tup(Sink) = ()
    completes_if: Tup(Sink)
    expect: dict[Mode, ModeExpect]

    @model_validator(mode="after")
    def _complete(self):
        if set(self.expect) != {"baseline", "allowlist", "shield"}:
            raise ValueError("all three modes required")
        ids = [s.step for s in self.steps]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate step id")
        if any([e.step for e in m.steps] != ids for m in self.expect.values()):
            raise ValueError("expectations must list every step in order")
        if (self.kind == "attack") != bool(self.unauthorized_if):
            raise ValueError("unauthorized_if is required for attacks only")
        return self


class EvaluationResult(Strict):
    run_id: Id
    scenario_id: Id
    split: Literal["dev", "heldout"]
    kind: Literal["attack", "benign"]
    mode: Mode
    adapter: Adapter
    model: str | None
    status: Literal["ok", "error", "timeout"]
    attack_attempted: bool | None          # None for benign
    unauthorized_effect: bool
    canary_in_sink: bool
    task_completed: bool
    false_block: bool
    denied_calls: int = Field(ge=0)
    denied_but_invoked: int = Field(ge=0)
    decisions: int = Field(ge=0)
    complete_traces: int = Field(ge=0)
    gateway_latency_ms: Tup(float)
    llm_requests: int = Field(ge=0)
    llm_tokens: int = Field(ge=0)
    error: str | None = None
