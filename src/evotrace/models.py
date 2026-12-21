"""evotrace 的核心数据模型（纯数据类，不依赖数据库）。

命名说明：按照课程要求「将项目中的某个实体/类/数据库名称设置为 evotrace」，
本项目把 **数据库** 命名为 ``evotrace``（SQLite 文件 ``evotrace.db``），
同时 Python 包与命令行入口也统一命名为 ``evotrace``。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Git 层
# --------------------------------------------------------------------------- #
@dataclass
class CommitRecord:
    sha: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: str          # ISO-8601 日期时间
    committed_at: str
    subject: str
    message: str
    is_merge: bool
    lines_added: int = 0
    lines_deleted: int = 0
    files_changed: int = 0

    @property
    def author_date(self) -> date:
        return date.fromisoformat(self.authored_at[:10])


@dataclass
class FileChangeRecord:
    path: str                  # 仓库内原始路径
    canonical_path: str        # 归一化后的包内路径（去掉 src/ 前缀）
    status: str                # A / M / D
    old_blob: str
    new_blob: str
    additions: int = 0
    deletions: int = 0
    is_python: bool = False
    is_test: bool = False
    is_docs: bool = False

    @property
    def is_package_python(self) -> bool:
        return self.is_python and self.canonical_path.startswith("flask/")


@dataclass
class ReleaseRecord:
    tag: str
    version: str
    major: int
    minor: int
    patch: int
    prerelease: str
    is_prerelease: bool
    date: str
    commit_sha: str
    prev_tag: Optional[str] = None
    prev_version: Optional[str] = None
    bump: Optional[str] = None          # major / minor / patch / None
    is_initial: bool = False


# --------------------------------------------------------------------------- #
# 静态分析层
# --------------------------------------------------------------------------- #
@dataclass
class ParamInfo:
    name: str
    kind: str                  # positional_only / positional_or_keyword / var_positional / keyword_only / var_keyword
    has_default: bool
    annotation: Optional[str] = None


@dataclass
class FunctionInfo:
    path: str
    qualname: str
    name: str
    class_name: Optional[str]
    kind: str                  # function / method / staticmethod / classmethod
    lineno: int
    end_lineno: int
    n_lines: int
    n_sloc: int
    params: list[ParamInfo]
    returns: Optional[str]
    decorators: list[str]
    is_async: bool
    is_public: bool
    docstring: str
    has_docstring: bool
    cyclomatic: int
    n_returns: int
    n_raises: int
    n_calls: int
    body_hash: str
    signature: str
    body_stmts: int = 0
    body_trivial: bool = False
    is_deprecated: bool = False

    def param_names(self) -> list[str]:
        return [p.name for p in self.params]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ClassInfo:
    path: str
    name: str
    lineno: int
    bases: list[str]
    decorators: list[str]
    is_public: bool
    has_docstring: bool


@dataclass
class ModuleInfo:
    path: str
    loc: int = 0
    sloc: int = 0
    blank: int = 0
    comment: int = 0
    docstring: str = ""
    functions: list[FunctionInfo] = field(default_factory=list)
    classes: list[ClassInfo] = field(default_factory=list)
    all_names: list[str] = field(default_factory=list)
    imports: dict[str, tuple[str, str]] = field(default_factory=dict)
    parse_error: Optional[str] = None
    py2_shim: bool = False

    def function_map(self) -> dict[str, FunctionInfo]:
        return {f.qualname: f for f in self.functions}

    def class_map(self) -> dict[str, ClassInfo]:
        return {c.name: c for c in self.classes}

    def public_function_count(self) -> int:
        return sum(1 for f in self.functions if f.is_public)

    def public_class_count(self) -> int:
        return sum(1 for c in self.classes if c.is_public)


# --------------------------------------------------------------------------- #
# 演化分析层
# --------------------------------------------------------------------------- #
@dataclass
class SignatureDelta:
    events: list[tuple[str, str, bool]] = field(default_factory=list)
    # 每个元素: (kind, detail, is_breaking)
    params_added: int = 0
    params_removed: int = 0
    kind_changed: int = 0
    defaults_removed: int = 0
    breaking: bool = False

    def breaking_events(self) -> list[tuple[str, str]]:
        return [(k, d) for k, d, b in self.events if b]


@dataclass
class ReleaseFacts:
    tag: str
    version: str
    prev_tag: Optional[str]
    prev_version: Optional[str]
    major: int
    minor: int
    patch: int
    bump: Optional[str]
    breaking_count: int
    public_added_count: int
    public_removed_count: int
    is_prerelease: bool = False


@dataclass
class CheckResult:
    subject: str
    status: str                # consistent / violation / skipped
    rules: list[str] = field(default_factory=list)
    unsat_core: list[str] = field(default_factory=list)
    explanation: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
