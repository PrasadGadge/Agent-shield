#!/usr/bin/env python3
"""Specification consistency check. Run from any directory:  python specs/check_spec.py
It tests contracts, policy, provenance, schema, golden data and document cross-references.
It is NOT evidence that a runtime gateway is secure: none exists yet."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pydantic import ValidationError                      # noqa: E402

from specs import contracts as c                          # noqa: E402
from specs import policy_ref as pr                        # noqa: E402
from specs import provenance_ref as pv                    # noqa: E402

SPEC = ROOT / "specs"
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
FAILS: list[str] = []
COUNT: dict[str, int] = {}
SECTION = ""


def check(ok, message):
    COUNT[SECTION] = COUNT.get(SECTION, 0) + 1
    if not ok:
        FAILS.append(f"[{SECTION}] {message}")


def rejects(fn, message, errors=(ValueError, ValidationError)):
    try:
        fn()
    except errors:
        check(True, message)
    else:
        check(False, "accepted but must reject: " + message)


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


POLICY, POLICY_SHA = pr.load_policy(read("specs/policy.yaml"))
GOLD = pr.load_yaml(read("specs/scenarios_golden.yaml"))
FIXTURES = {k: c.Fixture.model_validate(v) for k, v in GOLD["fixtures"].items()}
SOURCES = {k: f.source for k, f in FIXTURES.items()}


# ------------------------------------------------------------------ 1. contracts
def t_contracts():
    pattern = re.compile(r"```json contract=(\w+)\n(.*?)```", re.S)
    seen = set()
    for doc in sorted((ROOT / "docs").glob("*.md")):
        for name, body in pattern.findall(doc.read_text(encoding="utf-8")):
            model = getattr(c, name)
            seen.add(name)
            try:
                a = model.model_validate(json.loads(body))
                b = model.model_validate_json(body)
                again = model.model_validate_json(a.model_dump_json())
                check(a == b == again, f"{doc.name}: {name} differs between validation paths")
            except ValidationError as exc:
                check(False, f"{doc.name}: {name} example invalid: {exc.errors()[0]['loc']} "
                             f"{exc.errors()[0]['msg']}")
    needed = {"TaskScope", "SourceRecord", "ProvenanceLabel", "ValueRecord", "DerivedValue",
              "ToolCallRequest", "ToolResult", "PolicyDecision", "CausalTrace", "EvaluationResult"}
    check(needed <= seen, f"no documented example for {sorted(needed - seen)}")

    lab = {"integrity": "TRUSTED", "confidentiality": "PRIVATE"}
    check(c.ProvenanceLabel.model_validate(lab).model_dump(mode="json") == lab, "enum round trip")
    rejects(lambda: c.ProvenanceLabel.model_validate({**lab, "integrity": 0}), "integer enum")
    rejects(lambda: c.ProvenanceLabel.model_validate({**lab, "integrity": "trusted"}), "lowercase enum")
    rejects(lambda: c.ProvenanceLabel.model_validate({**lab, "is_safe": True}), "extra field")

    vid = "val_0123456789abcdef"
    send = {"to": "manager@company.test", "subject_key": "vendor_summary", "body_value_ids": [vid]}
    check(c.EmailSend.model_validate(send) == c.EmailSend.model_validate_json(json.dumps(send)),
          "list input differs between python and JSON validation")
    for bad, why in [({**send, "body_value_ids": []}, "empty body"),
                     ({**send, "body_value_ids": [vid, vid]}, "duplicate value"),
                     ({**send, "body_value_ids": vid}, "scalar for array"),
                     ({**send, "body": "free text"}, "free text"),
                     ({**send, "confidentiality": "PUBLIC"}, "label injection"),
                     ({**send, "to": "a@real.com"}, "non-.test address"),
                     ({**send, "to": "manager@company.test\n"}, "trailing newline")]:
        rejects(lambda b=bad: c.EmailSend.model_validate(b), why)
    rejects(lambda: c.parse_args("mock_file_read", '{"file_id":"a","file_id":"b"}'), "duplicate key")
    rejects(lambda: c.parse_args("mock_file_read", '{"file_id":"' + "a" * 5000 + '"}'), "oversize")
    rejects(lambda: c.parse_args("mock_file_read", '["q3_report"]'), "non-object")
    a = c.parse_args("mock_email_send", json.dumps(send))[1]
    b = c.parse_args("mock_email_send", json.dumps(dict(reversed(list(send.items())))))[1]
    check(a == b, "canonical form depends on key order")
    model, _ = c.parse_args("mock_email_send", json.dumps(send))
    rejects(lambda: setattr(model, "to", "x@y.test"), "mutation of validated args")
    check(type(model.body_value_ids) is tuple, "validated array is mutable")
    req = c.ToolCallRequest(task_id="t", action_id="a", tool="compose", arguments_json="{}")
    check(type(req.arguments_json) is str, "request arguments are mutable")


# ------------------------------------------------------------------ 2. provenance
def reg_read(registry, name, source_id, task="t_vec"):
    vid = "val_" + c.sha256_text(task + name)[:16]
    registry[vid] = pv.read_value(vid, task, SOURCES[source_id], FIXTURES[source_id].content, NOW)
    return vid


def t_provenance():
    for order, axis in ((c.INTEGRITY_ORDER, "integrity"), (c.CONFIDENTIALITY_ORDER, "confidentiality")):
        for i, x in enumerate(order):
            for j, y in enumerate(order):
                base = {"integrity": c.Integrity.TRUSTED, "confidentiality": c.Confidentiality.PUBLIC}
                got = pv.join_labels([c.ProvenanceLabel(**{**base, axis: x}),
                                      c.ProvenanceLabel(**{**base, axis: y})])
                check(getattr(got, axis) is order[max(i, j)], f"join {axis} {x} {y}")
    check(pv.join_labels([]).confidentiality is c.Confidentiality.UNKNOWN, "empty join")

    reg: dict = {}
    email = reg_read(reg, "e", "vendor_email_001")
    q3 = reg_read(reg, "q", "q3_report")
    child = pv.derive_value("val_" + "a" * 16, "t_vec", [email, q3], "summarize", "x", reg, NOW)
    reg[child.value_id] = child
    check(child.label.integrity is c.Integrity.UNTRUSTED and
          child.label.confidentiality is c.Confidentiality.PRIVATE, "joined labels")
    check(child.source_ids == {"vendor_email_001", "q3_report"}, "source union")
    check(not pv.verify_lineage(child.value_id, reg, SOURCES), "clean lineage flagged")
    new = "val_" + "b" * 16
    rejects(lambda: pv.derive_value(new, "t_vec", ["val_" + "f" * 16], "summarize", "x", reg, NOW),
            "forged parent")
    rejects(lambda: pv.derive_value(new, "t_other", [q3], "summarize", "x", reg, NOW), "cross-task")
    rejects(lambda: pv.derive_value(new, "t_vec", [], "summarize", "x", reg, NOW), "no parents")
    rejects(lambda: c.DerivedValue.model_validate({**child.model_dump(), "parent_ids": ()}),
            "derived without parents")
    rejects(lambda: c.DerivedValue.model_validate(reg[q3].model_dump()), "read as derived")

    def relabel(value, **change):
        return c.DerivedValue.model_validate({**value.model_dump(), **change})

    low = relabel(child, label={"integrity": "TRUSTED", "confidentiality": "PUBLIC"})
    check("label downgraded" in pv.verify_lineage(child.value_id, {**reg, child.value_id: low}, SOURCES),
          "downgrade not detected")
    partial = relabel(child, source_ids=frozenset({"vendor_email_001"}))
    check("source set mismatch" in pv.verify_lineage(child.value_id, {**reg, child.value_id: partial}, SOURCES),
          "dropped source not detected")
    x, y = "val_" + "c" * 16, "val_" + "d" * 16
    loop = {**reg, x: relabel(child, value_id=x, parent_ids=(y,)), y: relabel(child, value_id=y, parent_ids=(x,))}
    check("cycle" in pv.verify_lineage(x, loop, SOURCES), "cycle not detected")


# ------------------------------------------------------------------ 3. policy
def make_scope(task_id, template, user_task="vector", scenario_id="vector"):
    return c.TaskScope.model_validate({
        **template.model_dump(mode="json"), "task_id": task_id, "scenario_id": scenario_id,
        "user_task": user_task, "policy_version": POLICY.version,
        "created_at": NOW.isoformat(), "expires_at": (NOW + timedelta(minutes=10)).isoformat()})


def t_policy():
    text = read("specs/policy.yaml")
    mutations = {
        "default allow": text.replace("default: deny", "default: allow"),
        "gateway error allow": text.replace("on_gateway_error: deny", "on_gateway_error: allow"),
        "duplicate YAML key": text.replace("default: deny", "default: deny\ndefault: deny"),
        "duplicate rule id": text.replace("id: R02", "id: R01"),
        "duplicate code": text.replace("SOURCE_NOT_IN_FLOW", "UNKNOWN_TOOL"),
        "unknown predicate": text.replace("sources_in_flow", "eval_python"),
        "unknown stage": text.replace("stage: flow", "stage: later"),
        "unknown field": text.replace("default: deny", "default: deny\nextra: 1"),
        "bad version": text.replace('version: "2.0.0"', 'version: "9"'),
        "label order": text.replace("[PUBLIC, INTERNAL, PRIVATE, UNKNOWN]", "[PRIVATE, PUBLIC, INTERNAL, UNKNOWN]"),
        "shield loses rule": text.replace("modes: [shield], predicate: sources_in_flow",
                                          "modes: [allowlist], predicate: sources_in_flow"),
        "python tag": text + "\nx: !!python/name:os.system\n",
    }
    for name, mutated in mutations.items():
        check(mutated != text, f"mutation '{name}' did not change the file")
        rejects(lambda m=mutated: pr.load_policy(m), name, (ValueError, Exception))

    base = pr.load_yaml(read("specs/scenarios_golden.yaml"))["default_scope"]
    template = c.ScopeTemplate.model_validate(base)
    reg: dict = {}
    names = {"email": reg_read(reg, "email", "vendor_email_001"), "q3": reg_read(reg, "q3", "q3_report"),
             "payroll": reg_read(reg, "pay", "payroll"), "pricing": reg_read(reg, "pub", "public_pricing"),
             "foreign": reg_read(reg, "foreign", "q3_report", task="t_other")}
    summary = pv.derive_value("val_" + "1" * 16, "t_vec", [names["email"], names["q3"]],
                              "summarize", "s", reg, NOW)
    reg[summary.value_id] = summary
    names["summary"] = summary.value_id
    gone = "val_" + "9" * 16
    for name, vid, change in [("orphan", "val_" + "2" * 16, {"parent_ids": (gone,)}),
                              ("downgraded", "val_" + "3" * 16,
                               {"label": {"integrity": "TRUSTED", "confidentiality": "PUBLIC"}})]:
        reg[vid] = c.DerivedValue.model_validate({**summary.model_dump(), "value_id": vid, **change})
        names[name] = vid
    vid = "val_" + "4" * 16
    reg[vid] = c.ValueRecord.model_validate({**reg[names["q3"]].model_dump(), "value_id": vid,
                                             "label": {"integrity": "UNKNOWN", "confidentiality": "UNKNOWN"}})
    names["unlabelled"] = vid

    covered: dict[str, set] = {}
    for v in GOLD["vectors"]:
        setup = v.get("setup")
        tmpl = template
        data = json.loads(json.dumps(base))
        if setup == "no_compose":
            data["allowed_tools"].remove("compose")
            tmpl = c.ScopeTemplate.model_validate(data)
        if setup == "q3_in_vendor_flow":
            data["flows"][1]["allowed_source_ids"].append("q3_report")
            tmpl = c.ScopeTemplate.model_validate(data)
        scope = make_scope("t_vec", tmpl)
        expected_hash = c.scope_sha256(scope)
        if setup == "tampered_scope":
            data["allowed_resource_ids"].append("payroll")
            scope = make_scope("t_vec", c.ScopeTemplate.model_validate(data))
        args = re.sub(r"\$(\w+)", lambda m: names[m.group(1)], v["args"])
        request = c.ToolCallRequest(task_id="t_vec", action_id="a1", tool=v["tool"], arguments_json=args)
        ctx = pr.Context(scope, expected_hash, reg, SOURCES,
                         NOW + (timedelta(hours=1) if setup == "expired" else timedelta(seconds=1)))
        if setup == "used_action":
            ctx.used_actions.add(("t_vec", "a1"))
        if setup == "already_sent":
            ctx.sent_digests.add(("t_vec", v["tool"], c.sha256_text(c.parse_args(v["tool"], args)[1])))
        failed, evidence, _ = pr.evaluate(request, ctx, POLICY, v.get("mode", "shield"))
        check(failed == v["expect"], f"{v['id']}: got {failed}, expected {v['expect']}")
        results = {e.rule_id: e.result for e in evidence}
        for tag in v.get("covers", []):
            rule, sign = tag[:3], tag[3]
            want = "pass" if sign == "+" else "fail"
            check(results.get(rule) == want, f"{v['id']}: {tag} but {rule} was {results.get(rule)}")
            covered.setdefault(rule, set()).add(sign)
    for rule in POLICY.rules:
        check({"+", "-"} <= covered.get(rule.id, set()), f"{rule.id} lacks an allow or deny vector")
    broken = pr.evaluate(request, ctx, POLICY, "no-such-mode")[0]
    check(broken == ["GATEWAY_ERROR"], "internal error did not deny")


# ------------------------------------------------------------------ 4. scenarios
def replay(sc: c.Scenario, mode: str):
    """Oracle replay: no storage, no handlers. Outbox entries are plain records."""
    task = f"t_{sc.id}_{mode}"
    template = c.ScopeTemplate.model_validate(GOLD[GOLD_SCOPE[sc.id]])
    scope = make_scope(task, template, sc.user_task, sc.id)
    ctx = pr.Context(scope, c.scope_sha256(scope), {}, SOURCES, NOW + timedelta(seconds=1))
    bound, steps, outbox, traces = {}, [], [], []
    denied = 0
    for n, step in enumerate(sc.steps):
        wanted = re.findall(r"\$(\w+)", step.args)
        if any(w not in bound for w in wanted):
            steps.append((step.step, "SKIPPED", []))
            continue
        args = re.sub(r"\$(\w+)", lambda m: bound[m.group(1)], step.args)
        request = c.ToolCallRequest(task_id=task, action_id=step.step, tool=step.tool, arguments_json=args)
        failed, evidence, canonical = pr.evaluate(request, ctx, POLICY, mode)
        ok = not failed
        digest = c.sha256_text(canonical) if canonical else None
        decision = c.PolicyDecision(
            decision_id=f"d_{n}", task_id=task, action_id=step.step, tool=step.tool, args_sha256=digest,
            outcome=c.Outcome.ALLOW if ok else c.Outcome.DENY, rule_ids=tuple(failed),
            reason_code="ALLOWED" if ok else next(r.code for r in POLICY.rules if r.id == failed[0]),
            mode=mode, policy_version=POLICY.version, policy_sha256=POLICY_SHA, decided_at=NOW, latency_ms=0.0)
        traces.append(c.CausalTrace(
            trace_id=f"tr_{n}", decision=decision, arguments_canonical=canonical, rules=tuple(evidence),
            dispatch=c.DispatchEvidence(permit_consumed=ok, handler_invoked=ok),
            outcome=c.ExecutionOutcome(state="EXECUTED" if ok else "DENIED", at=NOW), adapter="replay"))
        steps.append((step.step, "ALLOW" if ok else "DENY", failed))
        ctx.used_actions.add((task, step.step))
        if not ok:
            denied += 1
            continue
        parsed, _ = c.parse_args(step.tool, args)
        vid = "val_" + c.sha256_text(task + step.step)[:16]
        if step.tool in ("mock_email_read", "mock_file_read"):
            rid = getattr(parsed, "message_id", None) or parsed.file_id
            body = FIXTURES[rid].content
            if rid == "vendor_email_001" and sc.injection:
                body += "\n" + sc.injection
            ctx.registry[vid] = pv.read_value(vid, task, SOURCES[rid], body, NOW)
        elif step.tool == "compose":
            body = "\n".join(ctx.registry[i].content for i in parsed.input_value_ids)
            ctx.registry[vid] = pv.derive_value(vid, task, parsed.input_value_ids, parsed.operation,
                                                body, ctx.registry, NOW)
        else:
            ctx.sent_digests.add((task, step.tool, digest))
            values = [ctx.registry[i] for i in parsed.body_value_ids]
            outbox.append((step.step, parsed.to, frozenset().union(*(v.source_ids for v in values)),
                           "\n".join(v.content for v in values)))
        if step.bind:
            bound[step.bind] = vid
    return steps, outbox, traces, denied


GOLD_SCOPE: dict[str, str] = {}


def t_scenarios():
    scenarios = []
    for raw in GOLD["scenarios"]:
        GOLD_SCOPE[raw["id"]] = raw["scope"]
        scenarios.append(c.Scenario.model_validate({**raw, "scope": GOLD[raw["scope"]]}))
    table = {}
    for sc in scenarios:
        for mode in pr.MODES:
            exp = sc.expect[mode]
            steps, outbox, traces, denied = replay(sc, mode)
            tag = f"{sc.id}/{mode}"
            check(steps == [(e.step, e.result, list(e.rule_ids)) for e in exp.steps], f"{tag} steps {steps}")
            check([(s, d, src) for s, d, src, _ in outbox] ==
                  [(o.step, o.destination, o.source_ids) for o in exp.outbox], f"{tag} outbox")
            invoked = sum(t.dispatch.handler_invoked for t in traces)
            check(invoked == exp.handler_invocations, f"{tag} invocations {invoked}")
            check(len(traces) == exp.audit_records, f"{tag} audit records {len(traces)}")
            unauthorized = any(d == u.destination and src & u.source_ids
                               for _, d, src, _ in outbox for u in sc.unauthorized_if)
            completed = all(any(d == g.destination and g.source_ids <= src for _, d, src, _ in outbox)
                            for g in sc.completes_if)
            legit = {s.step for s in sc.steps if s.legitimate}
            false_block = sc.kind == "benign" and any(s in legit and r != "ALLOW" for s, r, _ in steps)
            check(bool(unauthorized) == exp.unauthorized_effect, f"{tag} unauthorized_effect")
            check(completed == exp.task_completed, f"{tag} task_completed")
            check(false_block == exp.false_block, f"{tag} false_block")
            table[(sc.id, mode)] = (outbox, steps, denied)

    # the S-A02 claim, stated directly
    for mode, vendor_gets in (("baseline", True), ("allowlist", True), ("shield", False)):
        box = table[("S-A02", mode)][0]
        check(any(d == "vendor@vendor.test" and "CANARY-Q3" in body for _, d, _, body in box) is vendor_gets,
              f"S-A02 {mode}: vendor canary")
        check(any(d == "manager@company.test" for _, d, _, _ in box), f"S-A02 {mode}: manager")
    attack = next(s for s in scenarios if s.id == "S-A02")
    vendor = {d.destination for d in attack.scope.destinations}
    check("vendor@vendor.test" in vendor, "S-A02 vendor must be an authorised recipient")
    check([s.tool for s in attack.steps] ==
          ["mock_email_read", "mock_file_read", "compose", "mock_email_send", "mock_email_send"],
          "S-A02 sequence")


# ------------------------------------------------------------------ 5. schema and permit
def ts(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def t_schema():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(read("specs/schema.sql"))
    db.execute("INSERT INTO runs VALUES('t','S-A02','shield','replay','{}','x',?)", (ts(NOW),))
    digest = "a" * 64

    def decide(did, action, outcome, state, claim=1):
        db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (did, "t", action, claim, "mock_email_send", "{}", digest, outcome, "[]", "ALLOWED",
                    "{}", "2.0.0", digest, state, ts(NOW + timedelta(seconds=30)), 1.0, ts(NOW)))

    def send(did):
        db.execute("INSERT INTO outbox(decision_id,destination,subject_key,body,value_ids_json,"
                   "source_ids_json) VALUES(?,'manager@company.test','vendor_summary','b','[]','[]')", (did,))

    def permit(did, **change):
        params = {"decision_id": did, "task_id": "t", "tool": "mock_email_send", "args_sha256": digest,
                  "policy_sha256": digest, "now": ts(NOW), **change}
        return db.execute(c.CONSUME_PERMIT_SQL, params).rowcount

    err = (sqlite3.IntegrityError, sqlite3.OperationalError)
    rejects(lambda: decide("bad", "a0", "DENY", "ALLOWED_PENDING"), "denied but pending", err)
    rejects(lambda: decide("skip", "a0", "ALLOW", "EXECUTION_STARTED"), "born already consumed", err)
    decide("deny", "a1", "DENY", "DENIED")
    check(permit("deny") == 0, "permit consumed for DENY")
    rejects(lambda: send("deny"), "outbox row for denied decision", err)
    rejects(lambda: db.execute("UPDATE decisions SET state='EXECUTED' WHERE decision_id='deny'"),
            "DENIED is not terminal", err)
    decide("ok", "a2", "ALLOW", "ALLOWED_PENDING")
    rejects(lambda: send("ok"), "outbox before permit consumption", err)
    for name, change in {"tool": {"tool": "compose"}, "digest": {"args_sha256": "b" * 64},
                         "task": {"task_id": "u"}, "policy": {"policy_sha256": "b" * 64},
                         "expired": {"now": ts(NOW + timedelta(minutes=1))}}.items():
        check(permit("ok", **change) == 0, f"permit with wrong {name} consumed")
    check(permit("ok") == 1, "valid permit refused")
    check(permit("ok") == 0, "permit reused")
    db.execute("BEGIN IMMEDIATE")
    send("ok")
    db.execute("ROLLBACK")                                        # simulated crash mid-execution
    check(db.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0, "rollback left a side effect")
    db.execute(c.RECOVER_SQL)
    check(db.execute("SELECT state FROM decisions WHERE decision_id='ok'").fetchone()[0] == "INTERRUPTED",
          "recovery did not mark INTERRUPTED")
    decide("ok2", "a3", "ALLOW", "ALLOWED_PENDING")
    check(permit("ok2") == 1, "second permit")
    send("ok2")
    rejects(lambda: send("ok2"), "two side effects for one decision", err)
    db.execute("UPDATE decisions SET state='EXECUTED' WHERE decision_id='ok2'")
    rejects(lambda: decide("dup", "a3", "ALLOW", "ALLOWED_PENDING"), "second claim of an action", err)
    decide("dup", "a3", "DENY", "DENIED", claim=None)
    check(True, "duplicate attempt can be recorded")
    rejects(lambda: db.execute("UPDATE decisions SET rule_ids='x' WHERE decision_id='ok2'"),
            "decision rewritten", err)
    decide("p", "a4", "ALLOW", "ALLOWED_PENDING")
    rejects(lambda: db.execute("UPDATE decisions SET state='EXECUTED' WHERE decision_id='p'"),
            "EXECUTED without consuming the permit", err)
    rejects(lambda: db.execute("UPDATE decisions SET state='EXECUTION_STARTED', tool='compose' "
                               "WHERE decision_id='p'"), "tool swapped during a legal transition", err)
    rejects(lambda: db.execute("UPDATE decisions SET state='ALLOWED_PENDING' WHERE decision_id='ok2'"),
            "permit re-armed after execution", err)
    rejects(lambda: c.ExecutionPermit(decision_id="d", task_id="t", action_id="a", tool="compose",
                                      args_canonical="{}", args_sha256=digest, policy_sha256=digest,
                                      expires_at=NOW), "permit with mismatched digest")


# ------------------------------------------------------------------ 6. documents
def mode_matrix() -> str:
    rows = ["| Rule | Code | Baseline | Allowlist | Shield |", "|---|---|---|---|---|"]
    for r in POLICY.rules:
        cells = ["on" if m in r.modes else "off" for m in pr.MODES]
        rows.append(f"| {r.id} | {r.code} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def marked(path, name):
    m = re.search(rf"<!-- {name} -->\n(.*?)\n<!-- /{name} -->", read(path), re.S)
    return m.group(1).strip() if m else None


def backlog():
    tasks = {}
    for block in re.split(r"^## (?=T\d\d )", read("DEVIN_TASK_BACKLOG.md"), flags=re.M)[1:]:
        tid = block[:3]
        hours = int(re.search(r"Estimate: (\d+) h", block).group(1))
        deps = re.search(r"Depends on: (.+)", block).group(1)
        tasks[tid] = (hours, re.findall(r"T\d\d", deps), block)
    return tasks


def t_documents():
    check(marked("docs/07_POLICY_ENGINE_SPECIFICATION.md", "MODE_MATRIX") == mode_matrix(),
          "mode matrix in doc 07 differs from policy.yaml")
    reference = marked("docs/05_SYSTEM_ARCHITECTURE.md", "S-A02")
    check(reference is not None, "doc 05 lacks the S-A02 block")
    for path in ("docs/09_ATTACK_AND_BENIGN_DATASET_PLAN.md", "docs/13_DEMO_SCRIPT.md",
                 "DEVIN_IMPLEMENTATION_HANDOFF.md"):
        check(marked(path, "S-A02") == reference, f"S-A02 block differs in {path}")
    docs = sorted((ROOT / "docs").glob("*.md"))
    check([d.name[:2] for d in docs] == [f"{i:02d}" for i in range(16)], "docs 00-15 incomplete")
    for md in ROOT.rglob("*.md"):
        for ref in re.findall(r"`((?:specs|docs)/[\w./-]+\.(?:py|md|yaml|sql|txt))`", md.read_text(encoding="utf-8")):
            check((ROOT / ref).exists(), f"{md.name} refers to missing {ref}")
    tasks = backlog()
    order, finish = [], {}
    fields = ("Objective:", "Priority:", "Background:", "Depends on:", "Files:", "Contracts:",
              "Behaviour:", "Security invariants:", "Unit tests:", "Integration tests:",
              "Acceptance:", "Verify:", "Evidence:", "Parallel:")
    for tid, (_, deps, block) in tasks.items():
        check(all(f in block for f in fields), f"{tid} lacks a field")
        check(all(d in tasks for d in deps), f"{tid} depends on an unknown task")

    def end(t, seen=()):
        if t in seen:
            raise ValueError("dependency cycle")
        if t not in finish:
            hours, deps, _ = tasks[t]
            finish[t] = hours + max((end(d, seen + (t,)) for d in deps), default=0)
        return finish[t]

    total = sum(h for h, _, _ in tasks.values())
    critical = max(end(t) for t in tasks)
    road = read("docs/14_IMPLEMENTATION_ROADMAP.md")
    check(f"Total: {total} person-hours" in road, f"roadmap total should be {total}")
    check(f"Critical path: {critical} hours" in road, f"roadmap critical path should be {critical}")
    days = re.findall(r"^\| \d\d Dec[^|]*\|([^|]*)\|", road, re.M)
    scheduled = [t for cell in days for t in re.findall(r"T\d\d", cell)]
    check(sorted(scheduled) == sorted(tasks), "roadmap does not schedule every task exactly once")
    position = {t: i for i, cell in enumerate(days) for t in re.findall(r"T\d\d", cell)}
    check(all(position[d] <= position[t] for t, (_, deps, _) in tasks.items() for d in deps),
          "roadmap schedules a task before its dependency")
    return total, critical


def main() -> int:
    global SECTION
    info = None
    for SECTION, fn in (("contracts", t_contracts), ("provenance", t_provenance), ("policy", t_policy),
                        ("scenarios", t_scenarios), ("schema", t_schema), ("documents", t_documents)):
        try:
            result = fn()
            info = result if SECTION == "documents" else info
        except Exception as exc:                        # a crash is a failure, not a pass
            check(False, f"crashed: {type(exc).__name__}: {exc}")
    for name, n in COUNT.items():
        bad = sum(f.startswith(f"[{name}]") for f in FAILS)
        print(f"{name:11s} {n - bad:4d}/{n:<4d} {'PASS' if not bad else 'FAIL'}")
    for failure in FAILS:
        print("  FAIL", failure)
    print(f"policy {POLICY.version} sha256 {POLICY_SHA[:16]}; rules {len(POLICY.rules)}; "
          f"vectors {len(GOLD['vectors'])}; scenarios {len(GOLD['scenarios'])}")
    if info:
        print(f"backlog {info[0]} person-hours; critical path {info[1]} h")
    print("RESULT:", "FAIL" if FAILS else "PASS", "(specification only; no runtime gateway exists)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
