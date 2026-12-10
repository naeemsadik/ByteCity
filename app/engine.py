"""Rule evaluation: operators with strict missing/type semantics (Rule Language 1.3-1.4),
priority ordering, stop, and the combination of several matched rules."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from .facts import MISSING, get_path, json_tag
from .keywords import GRADED_FACTS

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


@dataclass
class CompiledRule:
    id: str
    priority: int
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool
    facts: list = field(default_factory=list)  # graded facts (built-ins / features) the rule reads


@dataclass
class Ruleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list  # enabled CompiledRule, sorted by (priority, id)
    fact_names: list  # ordered union of graded facts read by enabled rules


def empty_ruleset(rs_json) -> Ruleset:
    """The night's ruleset when compilation failed: no rules, only the JSON default."""
    d = rs_json.get("default") if isinstance(rs_json, dict) else None
    d = d if isinstance(d, dict) else {}
    return Ruleset(
        version=str(rs_json.get("version", "")) if isinstance(rs_json, dict) else "",
        default_decision=d.get("decision", "APPROVE"),
        default_reason=d.get("reason", "NONE"),
        rules=[],
        fact_names=[],
    )


def collect_facts(cond, out: list) -> None:
    """Append graded fact names read by a condition tree (dedup, in order)."""
    if not isinstance(cond, dict):
        return
    if "fact" in cond:
        name = cond.get("fact")
        if name in GRADED_FACTS and name not in out:
            out.append(name)
        return
    for k in ("all", "any"):
        if k in cond and isinstance(cond[k], list):
            for c in cond[k]:
                collect_facts(c, out)
            return
    if "not" in cond:
        collect_facts(cond["not"], out)


def build_ruleset(rs_json: dict, compiled: dict) -> Ruleset:
    """compiled: rule id -> {"when","then","stop"} for every ENABLED rule."""
    d = rs_json.get("default") or {}
    rules = []
    for r in rs_json.get("rules", []):
        if not isinstance(r, dict) or r.get("enabled") is False:
            continue
        c = compiled[r["id"]]
        then = c["then"]
        dec = then["decision"]
        facts: list = []
        collect_facts(c["when"], facts)
        rules.append(CompiledRule(
            id=r["id"], priority=r.get("priority", 0), when=c["when"], decision=dec,
            reason=then["reason"], freeze=bool(then.get("freeze")) and dec == "DECLINE",
            stop=bool(c["stop"]), facts=facts,
        ))
    rules.sort(key=lambda x: (x.priority, x.id))
    names: list = []
    for r in rules:
        for n in r.facts:
            if n not in names:
                names.append(n)
    return Ruleset(
        version=str(rs_json.get("version", "")),
        default_decision=d.get("decision", "APPROVE"),
        default_reason=d.get("reason", "NONE"),
        rules=rules,
        fact_names=names,
    )


# ------------------------------------------------------------------ operators
def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fv, op, value) -> bool:
    if op == "is_missing":
        return fv is MISSING or fv is None
    if fv is MISSING or fv is None:
        return False
    if op == "eq" or op == "neq":
        if json_tag(fv) != json_tag(value) or value is None:
            return False
        return (fv == value) if op == "eq" else (fv != value)
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_num(fv) or not _is_num(value):
            return False
        if op == "gt":
            return fv > value
        if op == "gte":
            return fv >= value
        if op == "lt":
            return fv < value
        return fv <= value
    if op == "in" or op == "not_in":
        if not isinstance(value, list):
            return False
        tag = json_tag(fv)
        found = any(json_tag(x) == tag and x == fv for x in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(fv, str) or not isinstance(value, list):
            return False
        hay = _fold(fv)
        return any(isinstance(x, str) and _fold(x) in hay for x in value)
    return False


def eval_cond(cond, resolve) -> bool:
    """resolve(fact_name) -> value or MISSING. Never raises on malformed trees."""
    if not isinstance(cond, dict):
        return False
    if "fact" in cond:
        return eval_leaf(resolve(cond.get("fact")), cond.get("op"), cond.get("value"))
    if "all" in cond:
        items = cond["all"]
        return isinstance(items, list) and all(eval_cond(c, resolve) for c in items)
    if "any" in cond:
        items = cond["any"]
        return isinstance(items, list) and any(eval_cond(c, resolve) for c in items)
    if "not" in cond:
        return not eval_cond(cond["not"], resolve)
    return False


def make_resolver(ev: dict, facts: dict):
    def resolve(name):
        if not isinstance(name, str):
            return MISSING
        if name in facts:
            return facts[name]
        if name.startswith("event."):
            return get_path(ev, name[6:].split("."))
        return MISSING  # unknown.* and anything the keyword table does not define

    return resolve


# ------------------------------------------------------------------ evaluation
@dataclass
class EngineResult:
    decision: str
    reason_codes: list
    matched: list  # rule ids, evaluation order
    freeze: bool


def combine(matched: list) -> tuple[str, list, bool]:
    """ASSUMPTION (not specified by the documents, see ASSUMPTIONS.md):
    final decision = most severe matched decision (DECLINE > HOLD > APPROVE);
    reason_codes = deduplicated reasons, in evaluation order, of the matched rules whose
    decision equals the final decision; freeze = any matched DECLINE rule has freeze."""
    final = max(matched, key=lambda r: SEVERITY.get(r.decision, 0)).decision
    reasons: list = []
    for r in matched:
        if r.decision == final and r.reason not in reasons:
            reasons.append(r.reason)
    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched)
    return final, reasons, freeze


def evaluate(ruleset: Ruleset, resolve) -> EngineResult:
    matched = []
    for rule in ruleset.rules:
        if eval_cond(rule.when, resolve):
            matched.append(rule)
            if rule.stop:
                break
    if not matched:
        return EngineResult(ruleset.default_decision, [ruleset.default_reason], [], False)
    decision, reasons, freeze = combine(matched)
    return EngineResult(decision, reasons, [r.id for r in matched], freeze)
