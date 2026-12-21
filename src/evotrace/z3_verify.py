"""基于 z3-solver 的发布规则形式化校验。

将「语义化版本（SemVer）升级规则」和「公开 API 移除前须先弃用」两条发布
纪律写成 z3 的一阶约束，并把从一个版本到下一个版本观测到的事实
（是否含破坏性变更、是否新增公开 API、实际版本号增量等）作为断言加入求解器：

* ``sat``   —— 事实与规则相容，该次发布符合规则；
* ``unsat`` —— 事实与规则冲突，该次发布违规。借助 ``assert_and_track`` 给每条
  事实与规则命名后，``unsat_core()`` 会给出导致冲突的最小断言集合，直接说明
  「哪条事实违反了哪条规则」；
* 还可以禁用某条规则做**反事实查询**：若只放宽被违反的那条规则即可满足，
  说明该规则正是冲突的唯一来源。

规则集
------
新版本主版本号 >= 1 时（SemVer 2.0.0 第 8 条）::

    R1_breaking_requires_major :  有破坏性变更        -> 递增主版本号
    R2_feature_requires_minor  :  无破坏性变更且有新功能 -> 至少递增次版本号

新版本仍处于 0.x 阶段时（SemVer 规定 0.y.z 一切皆可变，社区惯例把次版本号
当作「可能破坏兼容」的层级）::

    R1_0x_breaking_requires_minor : 有破坏性变更 -> 至少递增次版本号

弃用纪律::

    P1_removal_requires_prior_deprecation : 移除公开 API -> 移除前至少有一个
                                            已发布版本将其标记为 deprecated
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from z3 import And, Bool, Implies, Int, Not, Solver, sat, unsat

from .models import CheckResult, ReleaseFacts

BUMP_LEVEL = {"patch": 0, "minor": 1, "major": 2}
LEVEL_BUMP = {v: k for k, v in BUMP_LEVEL.items()}

R1 = "R1_breaking_requires_major"
R2 = "R2_feature_requires_at_least_minor"
R1_0X = "R1_0x_breaking_requires_at_least_minor"
P1 = "P1_removal_requires_prior_deprecation"

RULE_TEXT = {
    R1: "SemVer R1：存在破坏性 API 变更时必须递增主版本号",
    R2: "SemVer R2：无破坏性变更但新增了公开 API 时，至少递增次版本号",
    R1_0X: "0.x 约定 R1：存在破坏性 API 变更时，至少递增次版本号（0.x 阶段次版本号等价于主版本号）",
    P1: "弃用纪律 P1：移除公开 API 之前，至少应有一个已发布版本将其标记为 deprecated",
}


@dataclass
class RemovalEvent:
    function_id: int
    path: str
    qualname: str
    tag: str
    version: str
    kind: str = "removed"
    detail: str = ""
    deprecated_before: bool = False
    deprecated_tags: list[str] = field(default_factory=list)


def rules_for_major(major: int) -> list[str]:
    return [R1_0X] if major == 0 else [R1, R2]


def _facts_cn(facts: ReleaseFacts) -> dict[str, object]:
    return {
        "prev_version": facts.prev_version,
        "version": facts.version,
        "bump": facts.bump,
        "breaking_count": facts.breaking_count,
        "public_added_count": facts.public_added_count,
        "public_removed_count": facts.public_removed_count,
    }


def _format_core_facts(core: Iterable[str], facts: ReleaseFacts) -> str:
    msgs = []
    for name in core:
        if not name.startswith("fact:"):
            continue
        key, _, val = name[len("fact:"):].partition("=")
        if key == "bump":
            msgs.append(f"实际版本由 {facts.prev_version} 升至 {facts.version}（{val}）")
        elif key == "breaking":
            msgs.append(f"是否含破坏性变更 = {val}（检出 {facts.breaking_count} 项）")
        elif key == "feature":
            msgs.append(f"是否新增公开 API = {val}（新增 {facts.public_added_count} 个公开函数/方法）")
    return "；".join(msgs)


def check_semver_transition(facts: ReleaseFacts, disabled_rules: Iterable[str] = ()) -> CheckResult:
    """检查一次发布跃迁是否符合 SemVer 规则。"""
    disabled = set(disabled_rules)
    if (
        facts.is_prerelease
        or facts.prev_version is None
        or facts.bump is None
        or "-" in facts.prev_version
    ):
        return CheckResult(
            subject=f"{facts.prev_version or '∅'} -> {facts.version}",
            status="skipped",
            explanation="预发布版本或首个版本，不纳入 SemVer 校验",
            facts=_facts_cn(facts),
        )
    level = BUMP_LEVEL[facts.bump]
    breaking_val = facts.breaking_count > 0
    feature_val = facts.public_added_count > 0

    s = Solver()
    breaking = Bool("breaking")
    feature = Bool("feature")
    bump = Int("bump")
    s.assert_and_track(bump == level, f"fact:bump={facts.bump}")
    s.assert_and_track(breaking == breaking_val, f"fact:breaking={breaking_val}")
    s.assert_and_track(feature == feature_val, f"fact:feature={feature_val}")
    active_rules = rules_for_major(facts.major)
    for rule in active_rules:
        if rule in disabled:
            continue
        if rule == R1:
            s.assert_and_track(Implies(breaking, bump == 2), R1)
        elif rule == R2:
            s.assert_and_track(Implies(And(Not(breaking), feature), bump >= 1), R2)
        elif rule == R1_0X:
            s.assert_and_track(Implies(breaking, bump >= 1), R1_0X)

    subject = f"{facts.prev_version} -> {facts.version}"
    result = s.check()
    active = [r for r in active_rules if r not in disabled]
    if result == sat:
        return CheckResult(
            subject=subject, status="consistent", rules=active,
            explanation="事实与语义化版本规则相容", facts=_facts_cn(facts),
        )
    core = sorted(str(c) for c in s.unsat_core())
    violated_rules = [c for c in core if not c.startswith("fact:")]
    fact_text = _format_core_facts(core, facts)
    rule_text = "；".join(RULE_TEXT.get(r, r) for r in violated_rules)
    explanation = f"违反 {', '.join(violated_rules)}。冲突事实：{fact_text}。规则：{rule_text}"
    return CheckResult(
        subject=subject, status="violation", rules=active, unsat_core=core,
        explanation=explanation, facts=_facts_cn(facts),
    )


def counterfactual_semver(facts: ReleaseFacts) -> dict[str, str]:
    """反事实查询：逐条禁用规则，观察约束系统是否变为可满足。"""
    out: dict[str, str] = {}
    for rule in rules_for_major(facts.major):
        res = check_semver_transition(facts, disabled_rules=(rule,))
        out[rule] = res.status
    return out


def check_deprecation_removal(event: RemovalEvent, disabled_rules: Iterable[str] = ()) -> CheckResult:
    """弃用纪律校验：公开 API 在被移除前是否曾在已发布版本中标记弃用。"""
    disabled = set(disabled_rules)
    s = Solver()
    removed = Bool("removed")
    deprecated_before = Bool("deprecated_before")
    s.assert_and_track(removed, "fact:api_removed=True")
    s.assert_and_track(deprecated_before == event.deprecated_before, f"fact:deprecated_before={event.deprecated_before}")
    if P1 not in disabled:
        s.assert_and_track(Implies(removed, deprecated_before), P1)
    subject = f"{event.tag}: {event.qualname}"
    facts = {
        "path": event.path, "qualname": event.qualname, "release": event.tag,
        "deprecated_before": event.deprecated_before, "deprecated_tags": event.deprecated_tags,
    }
    result = s.check()
    if result == sat:
        note = (
            f"移除前已在 {', '.join(event.deprecated_tags)} 标记为 deprecated"
            if event.deprecated_tags else "事实与规则相容"
        )
        return CheckResult(subject=subject, status="consistent", rules=[P1] if P1 not in disabled else [],
                           explanation=note, facts=facts)
    core = sorted(str(c) for c in s.unsat_core())
    explanation = (
        f"违反 {P1}：{event.path}::{event.qualname} 在 {event.tag} 中被移除，"
        f"但此前任何已发布版本均未将其标记为 deprecated。冲突事实：API 已移除；移除前已弃用 = False"
    )
    return CheckResult(subject=subject, status="violation", rules=[P1] if P1 not in disabled else [],
                       unsat_core=core, explanation=explanation, facts=facts)


def check_deprecation_events(events: Iterable[RemovalEvent]) -> list[CheckResult]:
    return [check_deprecation_removal(e) for e in events]


def summarize(results: Iterable[CheckResult]) -> dict[str, int]:
    out = {"consistent": 0, "violation": 0, "skipped": 0}
    for r in results:
        out[r.status] = out.get(r.status, 0) + 1
    return out
