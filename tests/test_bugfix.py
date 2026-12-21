from evotrace.bugfix import (
    BUGFIX, CHORE, DOCS, FEATURE, MERGE, OTHER, REFACTOR, RELEASE, TESTS,
    classify_commit, classify_files, has_issue_ref,
)


def c(subject, body="", files=()):
    return classify_commit(subject, body, files)


def test_merge_detection():
    assert c("Merge branch 'stable'").commit_type == MERGE
    assert classify_commit("anything", is_merge=True).commit_type == MERGE


def test_release_detection():
    assert c("release version 3.1.3").commit_type == RELEASE
    assert c("Bump version to 2.0").commit_type == RELEASE


def test_conventional_prefixes():
    assert c("feat: add streaming support").commit_type == FEATURE
    r = c("fix(cli): correct exit code")
    assert r.commit_type == BUGFIX and r.is_bugfix
    assert c("docs: update install guide").commit_type == DOCS
    assert c("test: add regression tests").commit_type == TESTS
    assert c("chore: bump dependencies").commit_type == CHORE
    assert c("refactor: simplify context stack").commit_type == REFACTOR


def test_docs_keywords_and_docs_only_files():
    assert c("Fix typo in docs").commit_type == DOCS
    assert c("add docstring for send_file").commit_type == DOCS
    assert c("update changelog").commit_type == DOCS
    assert c("Some change", files=["docs/api.rst", "CHANGES.rst"]).commit_type == DOCS
    assert c("Updated 'declarative' link", files=["docs/patterns/sqlalchemy.rst"]).commit_type == DOCS


def test_tests_detection():
    assert c("add tests for blueprint nesting").commit_type == TESTS
    assert c("test Python 3.13").commit_type == TESTS
    assert c("adjust behaviour", files=["tests/test_app.py", "tests/conftest.py"]).commit_type == TESTS


def test_chore_detection():
    assert c("fix typing").commit_type == CHORE
    assert c("update dev dependencies").commit_type == CHORE
    assert c("fix pre-commit findings").commit_type == CHORE
    assert c("bump action versions", files=[".github/workflows/tests.yaml"]).commit_type == CHORE
    assert c("configure project", files=["pyproject.toml"]).commit_type == CHORE


def test_bugfix_detection():
    for subject in [
        "Fix IPv6 session transactions",
        "fix crash on empty blueprint",
        "handle regression in url_for",
        "resolve flaky teardown errors",
        "Correct wrong status code",
        "fix super call in list comprehension",
    ]:
        r = c(subject)
        assert r.commit_type == BUGFIX, subject
        assert r.is_bugfix is True
    # docs 里的 fix 不算缺陷修复
    assert c("fix typo in README").commit_type == DOCS
    assert c("fix docstring of route").commit_type == DOCS


def test_feature_refactor_other():
    assert c("add app.query route decorator").commit_type == FEATURE
    assert c("support async views").commit_type == FEATURE
    assert c("Allow Iterable responses").commit_type == FEATURE
    assert c("deprecate should_ignore_error").commit_type == REFACTOR
    assert c("remove previously deprecated code").commit_type == REFACTOR
    assert c("optimize template lookup").commit_type == REFACTOR
    assert c("werkzeug 3.2 compat").commit_type == OTHER
    assert c("anything unmatched zzz").commit_type == OTHER


def test_classify_files_and_issue_ref():
    assert classify_files([]) is None
    assert classify_files(["docs/a.rst"]) == DOCS
    assert classify_files(["tests/test_x.py"]) == TESTS
    assert classify_files([".github/workflows/ci.yml"]) == CHORE
    assert classify_files(["demo/core.py"]) is None
    assert has_issue_ref("Fix crash (#1234)") is True
    assert has_issue_ref("Fix crash") is False
    assert has_issue_ref("see gh-42") is True


def test_refined_rules_from_manual_audit():
    # 以 Add 开头且不含具体缺陷名词：新功能，而非缺陷修复
    assert c("Add teardown_request decorator. Fixes issue #174").commit_type == FEATURE
    assert c("Added support for unicode json dumping. This fixes #535").commit_type == FEATURE
    # 但 "Add back ... fixes #618" 属于回归修复
    assert c("Add back path=None argument into find_module. This fixes #618").commit_type == BUGFIX
    # 文档类：解释、说明、拼写
    assert c("Explained Flask constructor better. This fixes #70").commit_type == DOCS
    assert c("Added note on teardown in debug mode").commit_type == DOCS
    assert c("Document parameter description error").commit_type == DOCS
    assert c("few mispelling errors").commit_type == DOCS
    # 发布准备、工具链、测试套件
    assert c("Preparing for a 0.5.1 bugfix release").commit_type == RELEASE
    assert c("fix min python for pip-compile").commit_type == CHORE
    assert c("fix string concats left over by black").commit_type == CHORE
    assert c("automated change using python-modernize: fix methodattrs").commit_type == CHORE
    assert c("Split up testsuite and moved it to flask.testsuite. This fixes #246").commit_type == TESTS
