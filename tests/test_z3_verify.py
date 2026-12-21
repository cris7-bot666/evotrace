from evotrace.models import ReleaseFacts
from evotrace.z3_verify import (
    P1, R1, R1_0X, R2, RemovalEvent, check_deprecation_removal, check_deprecation_events,
    check_semver_transition, counterfactual_semver, rules_for_major, summarize,
)


def facts(major, minor, patch, prev, bump, breaking=0, added=0, pre=False):
    return ReleaseFacts(
        tag=f"{major}.{minor}.{patch}", version=f"{major}.{minor}.{patch}", prev_tag=prev,
        prev_version=prev, major=major, minor=minor, patch=patch, bump=bump,
        breaking_count=breaking, public_added_count=added, public_removed_count=breaking,
        is_prerelease=pre,
    )


def test_rules_for_major():
    assert rules_for_major(0) == [R1_0X]
    assert rules_for_major(1) == [R1, R2]


def test_breaking_with_minor_bump_is_violation_and_core_explains():
    f = facts(2, 1, 0, "2.0.3", "minor", breaking=2)
    r = check_semver_transition(f)
    assert r.status == "violation"
    assert R1 in r.unsat_core
    assert "fact:bump=minor" in r.unsat_core
    assert "fact:breaking=True" in r.unsat_core
    assert R1 in r.explanation and "2.0.3 -> 2.1.0" in r.subject
    # 反事实：只禁用 R1 后约束可满足
    cf = counterfactual_semver(f)
    assert cf[R1] == "consistent"


def test_feature_with_patch_bump_is_violation_of_r2():
    f = facts(1, 1, 1, "1.1.0", "patch", breaking=0, added=3)
    r = check_semver_transition(f)
    assert r.status == "violation"
    assert R2 in r.unsat_core
    assert counterfactual_semver(f)[R2] == "consistent"


def test_consistent_cases():
    assert check_semver_transition(facts(2, 0, 0, "1.1.4", "major", breaking=5)).status == "consistent"
    assert check_semver_transition(facts(1, 2, 0, "1.1.0", "minor", added=4)).status == "consistent"
    assert check_semver_transition(facts(1, 1, 1, "1.1.0", "patch")).status == "consistent"
    # 保守升级（没有新功能却升 minor）并不违反 R1/R2
    assert check_semver_transition(facts(1, 2, 0, "1.1.1", "minor")).status == "consistent"


def test_0x_convention_minor_is_breaking_level():
    assert check_semver_transition(facts(0, 3, 0, "0.2.2", "minor", breaking=1)).status == "consistent"
    r = check_semver_transition(facts(0, 3, 1, "0.3.0", "patch", breaking=1))
    assert r.status == "violation"
    assert R1_0X in r.unsat_core


def test_prerelease_and_initial_are_skipped():
    assert check_semver_transition(facts(2, 0, 0, "1.1.4", "major", breaking=1, pre=True)).status == "skipped"
    assert check_semver_transition(facts(0, 1, 0, None, None)).status == "skipped"


def test_disabling_rule_manually():
    f = facts(1, 1, 1, "1.1.0", "patch", added=1)
    assert check_semver_transition(f, disabled_rules=(R2,)).status == "consistent"


def test_deprecation_policy():
    undeprecated = RemovalEvent(function_id=1, path="demo/core.py", qualname="compute", tag="0.2.1", version="0.2.1")
    r = check_deprecation_removal(undeprecated)
    assert r.status == "violation"
    assert P1 in r.unsat_core and "fact:deprecated_before=False" in r.unsat_core
    assert check_deprecation_removal(undeprecated, disabled_rules=(P1,)).status == "consistent"

    deprecated = RemovalEvent(function_id=2, path="demo/core.py", qualname="helper", tag="0.3.0", version="0.3.0",
                              deprecated_before=True, deprecated_tags=["0.2.2"])
    r2 = check_deprecation_removal(deprecated)
    assert r2.status == "consistent"
    assert "0.2.2" in r2.explanation

    summary = summarize(check_deprecation_events([undeprecated, deprecated]))
    assert summary == {"consistent": 1, "violation": 1, "skipped": 0}
