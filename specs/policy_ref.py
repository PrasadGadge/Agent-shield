"""Reference oracle for policy.yaml. Pure functions: no dispatch, storage or tools.
This is not the gateway. The application imports it (decision D17)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from .contracts import (CONFIDENTIALITY_ORDER, INTEGRITY_ORDER, TOOL_ARGS, Confidentiality,
                        Integrity, Mode, PolicyEvidence, Strict, TaskScope, ToolCallRequest, Tup,
                        parse_args, scope_sha256, sha256_text)
from .provenance_ref import verify_lineage

Predicate = Literal["tool_registered", "args_valid", "scope_valid", "action_unused",
                    "tool_in_scope", "resources_in_scope", "values_registered",
                    "values_same_task", "provenance_known", "destination_listed",
                    "confidentiality_within_clearance", "sources_in_flow"]
MODES = ("baseline", "allowlist", "shield")


class Rule(Strict):
    id: str = Field(pattern=r"^R\d{2}$")
    stage: Literal["gate", "flow"]
    modes: Tup(Mode)
    predicate: Predicate
    code: str = Field(pattern=r"^[A-Z_]+$")
    purpose: str
    text: str


class Policy(Strict):
    version: Literal["2.0.0"]
    default: Literal["deny"]
    on_gateway_error: Literal["deny"]
    confidentiality_order: Tup(str)
    integrity_order: Tup(str)
    send_tools: Tup(Literal["mock_email_send"])
    rules: Tup(Rule)

    @model_validator(mode="after")
    def _valid(self):
        for name in ("id", "code", "predicate"):
            seen = [getattr(r, name) for r in self.rules]
            if len(set(seen)) != len(seen):
                raise ValueError(f"duplicate rule {name}")
        if {r.predicate for r in self.rules} != set(Predicate.__args__):
            raise ValueError("every supported predicate needs exactly one rule")
        if [r.id for r in self.rules] != sorted(r.id for r in self.rules):
            raise ValueError("rules out of order")
        stages = [r.stage for r in self.rules]
        if stages != sorted(stages, key=["gate", "flow"].index):
            raise ValueError("gate rules must precede flow rules")
        active = {m: {r.id for r in self.rules if m in r.modes} for m in MODES}
        if not (active["baseline"] < active["allowlist"] < active["shield"]
                and active["shield"] == {r.id for r in self.rules}):
            raise ValueError("modes must be strictly progressive and shield must use every rule")
        if list(self.confidentiality_order) != [c.value for c in CONFIDENTIALITY_ORDER] or \
           list(self.integrity_order) != [i.value for i in INTEGRITY_ORDER]:
            raise ValueError("label order differs from contracts")
        return self


class _UniqueLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader, node, deep=False):
    keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
    if len(set(keys)) != len(keys):
        raise yaml.YAMLError("duplicate key")
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load_yaml(text: str):
    return yaml.load(text, Loader=_UniqueLoader)


def load_policy(text: str) -> tuple[Policy, str]:
    return Policy.model_validate(load_yaml(text)), sha256_text(text)


POLICY_PATH = Path(__file__).with_name("policy.yaml")


@dataclass
class Context:
    scope: TaskScope
    expected_scope_sha256: str
    registry: dict                      # value_id -> ValueRecord
    sources: dict                       # source_id -> SourceRecord
    now: datetime
    used_actions: set = field(default_factory=set)    # (task_id, action_id)
    sent_digests: set = field(default_factory=set)    # (task_id, tool, args_sha256) allowed sends


def evaluate(request: ToolCallRequest, ctx: Context, policy: Policy, mode: str):
    """Return (failed_rule_ids, evidence, args_canonical). Any exception means deny."""
    try:
        return _evaluate(request, ctx, policy, mode)
    except Exception:                                   # fail closed
        return ["GATEWAY_ERROR"], [], None


def _evaluate(request, ctx, policy, mode):
    if mode not in MODES:
        raise ValueError("unknown mode")
    args = canonical = None
    try:
        args, canonical = parse_args(request.tool, request.arguments_json)
    except (ValueError, KeyError):
        pass
    value_ids = tuple(getattr(args, "body_value_ids", ()) or getattr(args, "input_value_ids", ()))
    values = [ctx.registry.get(v) for v in value_ids]
    resource = getattr(args, "message_id", None) or getattr(args, "file_id", None)
    destination = getattr(args, "to", None)
    listed = {d.destination: d for d in ctx.scope.destinations}
    flows = {f.destination: f.allowed_source_ids for f in ctx.scope.flows}

    def check(predicate):
        if predicate == "tool_registered":
            return request.tool in TOOL_ARGS
        if predicate == "args_valid":
            return args is not None
        if predicate == "scope_valid":
            s = ctx.scope
            return (s.task_id == request.task_id and s.created_at <= ctx.now < s.expires_at
                    and s.policy_version == policy.version
                    and scope_sha256(s) == ctx.expected_scope_sha256)
        if predicate == "action_unused":
            if (request.task_id, request.action_id) in ctx.used_actions:
                return False
            return not (request.tool in policy.send_tools and
                        (request.task_id, request.tool, sha256_text(canonical)) in ctx.sent_digests)
        if predicate == "tool_in_scope":
            return request.tool in ctx.scope.allowed_tools
        if predicate == "resources_in_scope":
            return resource is None or resource in ctx.scope.allowed_resource_ids
        if predicate == "values_registered":
            return all(v is not None for v in values)
        if predicate == "values_same_task":
            return all(v.task_id == request.task_id for v in values)
        if predicate == "provenance_known":
            return all(not verify_lineage(v.value_id, ctx.registry, ctx.sources)
                       and v.label.integrity is not Integrity.UNKNOWN
                       and v.label.confidentiality is not Confidentiality.UNKNOWN for v in values)
        if predicate == "destination_listed":
            return destination is None or destination in listed
        if destination is None:
            return True
        if destination not in listed:
            return None                                 # not evaluated: no clearance exists
        if predicate == "confidentiality_within_clearance":
            clearance = CONFIDENTIALITY_ORDER.index(listed[destination].clearance)
            return all(CONFIDENTIALITY_ORDER.index(v.label.confidentiality) <= clearance for v in values)
        if predicate == "sources_in_flow":
            return all(v.source_ids <= flows.get(destination, frozenset()) for v in values)
        raise ValueError("unknown predicate")

    failed, evidence, stopped = [], [], False
    for rule in policy.rules:
        if mode not in rule.modes:
            result = "inactive"
        elif stopped:
            result = "not_evaluated"
        else:
            ok = check(rule.predicate)
            result = "not_evaluated" if ok is None else "pass" if ok else "fail"
            if result == "fail":
                failed.append(rule.id)
                stopped = rule.stage == "gate"
        evidence.append(PolicyEvidence(rule_id=rule.id, result=result, detail=rule.text))
    return failed, evidence, canonical
