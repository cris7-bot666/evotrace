"""提交类型自动分类（bug 修复 / 新功能 / 文档 / 测试 / 重构 / 杂项）。

分类器完全基于提交信息与改动文件路径的可解释规则，按优先级依次判定：

1. ``merge``    合并提交（提交信息以 Merge 开头或父提交数 > 1）
2. ``release``  发布/版本号提交
3. ``docs``     文档类（主题含 typo/docs/docstring/changelog 等，或全部改动均为文档文件）
4. ``tests``    测试类（约定式前缀 test、主题以 test 开头，或全部改动位于 tests/）
5. ``chore``    工程杂项（CI、依赖、类型标注、lint、打包配置等）
6. ``bugfix``   缺陷修复（主题含 fix/bug/crash/regression/error/fail 等词）
7. ``feature``  新功能（主题含 add/support/implement/allow 等词）
8. ``refactor`` 重构/清理/弃用/移除/优化
9. ``other``    其余

规则参考软件仓库挖掘（MSR）文献中常用的关键词启发式，并在第 5 章用
人工抽样复核其准确率。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

MERGE, RELEASE, DOCS, TESTS, CHORE, BUGFIX, FEATURE, REFACTOR, OTHER = (
    "merge", "release", "docs", "tests", "chore", "bugfix", "feature", "refactor", "other",
)
COMMIT_TYPES = (MERGE, RELEASE, DOCS, TESTS, CHORE, BUGFIX, FEATURE, REFACTOR, OTHER)
TYPE_LABELS_ZH = {
    MERGE: "合并提交", RELEASE: "版本发布", DOCS: "文档", TESTS: "测试", CHORE: "工程杂项",
    BUGFIX: "缺陷修复", FEATURE: "新功能", REFACTOR: "重构/清理", OTHER: "其他",
}

_CONVENTIONAL_RE = re.compile(
    r"^(feat|fix|docs|test|tests|refactor|perf|chore|ci|build|style)(\([^)]*\))?!?:\s*(.*)$", re.I
)
_CONV_MAP = {
    "feat": FEATURE, "fix": BUGFIX, "docs": DOCS, "test": TESTS, "tests": TESTS,
    "refactor": REFACTOR, "perf": REFACTOR, "chore": CHORE, "ci": CHORE, "build": CHORE, "style": CHORE,
}

_RELEASE_RE = re.compile(
    r"^(release|bump)\b.*\bversion\b|\brelease\s+v?\d+\.\d+|^version\s+\d+\.\d+|^(preparing|prepare|prep)\b.*\brelease\b",
    re.I,
)

_DOCS_RE = re.compile(
    r"\b(typos?|documentation|docs?|readme|changelog|docstrings?|spell\w*|grammar|wording|"
    r"punctuation|api docs?|doc build|document(?:ed|ing|s)?|explain(?:ed|ing|s)?|notes?|mentions?|mispell\w*|misspell\w*)\b",
    re.I,
)
_TESTS_RE = re.compile(
    r"^(add|update|fix|remove|clean|simplify)?\s*tests?\b|\btests?\s+(for|on|coverage)\b|\btest\s+(python|suite)\b|"
    r"\btestsuite\b|\btest suite\b", re.I
)
_CHORE_RE = re.compile(
    r"\b(typing|type hints?|mypy|pyright|ruff|flake8|pre-commit|lint|format(ting)?|ci|workflows?|"
    r"github actions|dependabot|dependencies|dependenc(y|ies)|dev dependencies|tox|nox|packaging|"
    r"upload|publish|release workflow|pre-commit-ci|coverage config|dev|flake8|pyflakes|bugbear|"
    r"codespell|pep8|pycodestyle|isort|annotations?|mypy|pyright|typing|lint\w*|pip-compile|pip-tools|"
    r"constraints|black|format(?:ting|ted|s)?|python-modernize|modernize|2to3|allowed-failure)\b", re.I
)
_BUG_RE = re.compile(
    r"\b(fix(e[sd])?|fixing|bug(s)?|bugfix|hotfix|crash(es|ed|ing)?|regressions?|broken|"
    r"incorrect(ly)?|wrong(ly)?|errors?|exceptions?|tracebacks?|fail(s|ed|ing|ure|ures)?|"
    r"leak(s|ed|ing)?|deadlock|race condition|vulnerab\w*|security|cve-\d+|"
    r"doesn'?t work|does not work|not working)\b", re.I
)
_FEATURE_RE = re.compile(
    r"\b(add(s|ed|ing)?|support(s|ed|ing)?|implement(s|ed|ing|ation)?|introduce[sd]?|new|"
    r"allow(s|ed|ing)?|enable[sd]?|features?|provide[sd]?|initial|expose[sd]?|accept[sd]?)\b", re.I
)
_REFACTOR_RE = re.compile(
    r"\b(refactor\w*|clean\s?up|cleanup|simplif\w*|renam\w*|mov(e|ed|ing)|remov(e|ed|ing)|"
    r"drop(ped|ping)?|deprecat\w*|optimiz\w*|improve[sd]?|replac\w*|updat(e|ed|ing)|switch\w*|"
    r"moderniz\w*|reorganiz\w*|use|merge)\b", re.I
)
_ISSUE_RE = re.compile(r"(?:#\d{1,6}\b|\bgh-\d+\b|\bissue\s*#?\d+)", re.I)
_CHORE_TOOL_RE = re.compile(r"\b(flake8|pyflakes|bugbear|codespell|pep8|pycodestyle|isort|ruff|lint\w*)\b", re.I)
_BUG_NOUN_RE = re.compile(
    r"\b(bug(s)?|bugfix|crash(es|ed|ing)?|regressions?|broken|incorrect(ly)?|wrong(ly)?|"
    r"errors?|exceptions?|tracebacks?|fail(s|ed|ing|ure|ures)?|leak(s|ed|ing)?|deadlock|"
    r"race condition|vulnerab\w*|security|cve-\d+)\b", re.I
)

_CHORE_FILES = {
    "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "noxfile.py", ".pre-commit-config.yaml",
    ".editorconfig", ".gitignore", ".readthedocs.yaml", "requirements.txt", "uv.lock", "Makefile",
}
_DOC_SUFFIXES = (".rst", ".md", ".txt", ".png", ".svg", ".jpg", ".jpeg", ".gif", ".css", ".html")


@dataclass
class Classification:
    commit_type: str
    is_bugfix: bool
    reason: str


def _is_doc_path(path: str) -> bool:
    p = path.lower()
    base = p.rsplit("/", 1)[-1]
    return (
        p.startswith("docs/") or p.startswith("doc/")
        or base.startswith(("changes", "changelog", "authors", "readme", "license", "contributing"))
        or (p.endswith(_DOC_SUFFIXES) and not p.endswith(".py"))
    )


def _is_test_path(path: str) -> bool:
    p = path.lower()
    base = p.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{p}" or p.startswith("tests/") or "/testsuite/" in f"/{p}"
        or base.startswith("test_") or base.endswith("_test.py") or base == "conftest.py"
    )


def _is_chore_path(path: str) -> bool:
    p = path.lower()
    base = p.rsplit("/", 1)[-1]
    return (
        p.startswith(".github/") or base in _CHORE_FILES
        or p.startswith((".circleci/", "requirements/", ".devcontainer/"))
    )


def classify_files(paths: Iterable[str]) -> Optional[str]:
    """仅根据改动文件路径给出一个可能的类型（用于信息量不足的提交）。"""
    plist = list(paths)
    if not plist:
        return None
    if all(_is_test_path(p) for p in plist):
        return TESTS
    if all(_is_doc_path(p) or _is_chore_path(p) for p in plist):
        return DOCS if all(_is_doc_path(p) for p in plist) else CHORE
    if all(_is_chore_path(p) for p in plist):
        return CHORE
    return None


def classify_commit(
    subject: str,
    body: str = "",
    files: Iterable[str] = (),
    is_merge: bool = False,
    n_parents: Optional[int] = None,
) -> Classification:
    """对一个提交进行分类并返回 :class:`Classification`。"""
    subject = (subject or "").strip()
    low = subject.lower()
    files = list(files)
    if is_merge or (n_parents is not None and n_parents > 1) or low.startswith("merge "):
        return Classification(MERGE, False, "merge commit")
    if _RELEASE_RE.search(subject):
        return Classification(RELEASE, False, "release/version keyword")

    conv = _CONVENTIONAL_RE.match(subject)
    conv_type: Optional[str] = None
    conv_rest = subject
    if conv:
        conv_type = _CONV_MAP[conv.group(1).lower()]
        conv_rest = conv.group(3)
        low = conv_rest.lower()

    # 约定式 docs / tests / chore 前缀优先
    if conv_type in (DOCS, TESTS, CHORE):
        return Classification(conv_type, False, "conventional prefix")

    if _DOCS_RE.search(low):
        return Classification(DOCS, False, "docs keyword")
    file_type = classify_files(files)
    if file_type == DOCS:
        return Classification(DOCS, False, "docs-only files")

    if conv_type == TESTS or _TESTS_RE.search(low):
        return Classification(TESTS, False, "tests keyword")
    if file_type == TESTS:
        return Classification(TESTS, False, "tests-only files")

    if conv_type == CHORE or _CHORE_TOOL_RE.search(low) or (_CHORE_RE.search(low) and not _BUG_NOUN_RE.search(low)):
        return Classification(CHORE, False, "chore keyword")
    if file_type == CHORE and not _BUG_RE.search(low):
        return Classification(CHORE, False, "chore-only files")

    # "Fix #123 - Add ... option" 这类以 Fix 开头的需求实现提交，按新功能处理
    m_issue = re.match(r"^fix(?:e[sd])?\s+#?\d+\s*[-:：—]?\s*(.+)$", low)
    if m_issue and _FEATURE_RE.search(m_issue.group(1)) and not _BUG_NOUN_RE.search(m_issue.group(1)):
        return Classification(FEATURE, False, "fix-issue + feature keyword")
    # 以 Add/Implement/Introduce/Allow 开头且不含具体缺陷名词的提交视为新功能
    # （如 "Add teardown_request decorator. Fixes issue #174"、"Added support for ... This fixes #535"）
    if re.match(r"^(add(?:s|ed|ing)?(?!\s+back\b)|implement\w*|introduc\w*|allow\w*)\b", low) and not _BUG_NOUN_RE.search(low):
        return Classification(FEATURE, False, "leading feature verb")
    if conv_type == BUGFIX or _BUG_RE.search(low):
        return Classification(BUGFIX, True, "bugfix keyword")
    if conv_type == FEATURE or _FEATURE_RE.search(low):
        return Classification(FEATURE, False, "feature keyword")
    if conv_type == REFACTOR or _REFACTOR_RE.search(low):
        return Classification(REFACTOR, False, "refactor keyword")
    return Classification(OTHER, False, "no rule matched")


def has_issue_ref(text: str) -> bool:
    return bool(_ISSUE_RE.search(text or ""))


def reclassify_database(db) -> dict[str, int]:
    """用当前规则重新计算数据库中全部提交的类型（不重新挖掘 Git 历史）。"""
    from collections import defaultdict

    files_by: dict[int, list[str]] = defaultdict(list)
    for row in db.query("SELECT commit_id, path FROM commit_files"):
        files_by[row["commit_id"]].append(row["path"])
    counts: dict[str, int] = {}
    with db.transaction() as conn:
        for c in db.query("SELECT id, subject, message, is_merge FROM commits"):
            cls = classify_commit(c["subject"], c["message"] or "", files_by.get(c["id"], []), is_merge=bool(c["is_merge"]))
            conn.execute("UPDATE commits SET commit_type = ?, is_bugfix = ? WHERE id = ?",
                         (cls.commit_type, int(cls.is_bugfix), c["id"]))
            counts[cls.commit_type] = counts.get(cls.commit_type, 0) + 1
    return counts
