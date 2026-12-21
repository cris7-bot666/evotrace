"""pytest 公共夹具：在临时目录构造一个带完整演化情节的微型 Git 仓库。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _git(repo: Path, *args: str, date: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Alice", "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "Alice", "GIT_COMMITTER_EMAIL": "alice@example.com",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {args} failed: {proc.stderr}")
    return proc


def commit_files(repo: Path, files: dict[str, str | None], message: str, date: str) -> str:
    for rel, content in files.items():
        p = repo / rel
        if content is None:
            if p.exists():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message, date=date)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def tag(repo: Path, name: str, date: str) -> None:
    _git(repo, "tag", "-a", name, "-m", name, date=date)


CORE_V1 = '''"""Demo core module."""
import warnings

class Engine:
    """Engine."""

    def start(self, mode="fast"):
        if mode:
            return 1
        return 0

def compute(x, y):
    """Compute sum."""
    return x + y

def helper():
    return 42

def _private(x):
    return x
'''

CORE_BUGFIX = '''"""Demo core module."""
import warnings

class Engine:
    """Engine."""

    def start(self, mode="fast"):
        if mode:
            return 1
        return 0

def compute(x, y):
    """Compute sum."""
    if x is None or y is None:
        raise ValueError("None")
    return x + y

def helper():
    return 42

def _private(x):
    return x
'''

CORE_FEATURE = CORE_BUGFIX + '''
def multiply(a, b=2):
    return a * b
'''

CORE_BREAK = CORE_FEATURE.replace("def compute(x, y):\n    \"\"\"Compute sum.\"\"\"\n    if x is None or y is None:\n        raise ValueError(\"None\")\n    return x + y",
                                  "def compute(x):\n    \"\"\"Compute sum.\"\"\"\n    if x is None:\n        raise ValueError(\"None\")\n    return x")

CORE_DEPRECATE = CORE_BREAK.replace(
    "def helper():\n    return 42",
    "def helper():\n    \"\"\".. deprecated:: 0.3\"\"\"\n    warnings.warn(\"helper is deprecated\", DeprecationWarning)\n    return 42",
)

CORE_REMOVE_HELPER = CORE_DEPRECATE.replace(
    "def helper():\n    \"\"\".. deprecated:: 0.3\"\"\"\n    warnings.warn(\"helper is deprecated\", DeprecationWarning)\n    return 42\n\n", ""
)

EXTRA_MULT = '''"""Extra helpers."""
def multiply(a, b=2):
    return a * b
'''

EXTRA_RENAMED = '''"""Extra helpers."""
def mult(a, b=2):
    return a * b
'''

CORE_MOVED = CORE_REMOVE_HELPER.replace("\ndef multiply(a, b=2):\n    return a * b\n", "")

BASE_PY = '''"""Base classes."""
class Base:
    def start(self, mode="fast"):
        if mode:
            return 1
        return 0
'''

CORE_INHERIT = CORE_MOVED.replace(
    "class Engine:\n    \"\"\"Engine.\"\"\"\n\n    def start(self, mode=\"fast\"):\n        if mode:\n            return 1\n        return 0\n",
    "from .base import Base\n\nclass Engine(Base):\n    \"\"\"Engine.\"\"\"\n",
)

CORE_OPTIONAL_PARAM = CORE_INHERIT.replace(
    "def compute(x):\n    \"\"\"Compute sum.\"\"\"\n    if x is None:\n        raise ValueError(\"None\")\n    return x",
    "def compute(x, scale=1):\n    \"\"\"Compute sum.\"\"\"\n    if x is None:\n        raise ValueError(\"None\")\n    return x * scale",
) + '''
def reset():
    return None
'''


@pytest.fixture(scope="session")
def demo_repo(tmp_path_factory) -> Path:
    repo = tmp_path_factory.mktemp("demo_repo")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Alice")
    _git(repo, "config", "user.email", "alice@example.com")
    _git(repo, "config", "core.autocrlf", "false")
    commit_files(repo, {
        "demo/__init__.py": '"""Demo package."""\n',
        "demo/core.py": CORE_V1,
        "README.md": "# Demo\n",
    }, "Initial import", "2019-01-01T10:00:00+00:00")
    tag(repo, "0.1.0", "2019-01-02T10:00:00+00:00")

    commit_files(repo, {"demo/core.py": CORE_BUGFIX}, "Fix crash in compute when inputs are None", "2019-06-01T10:00:00+00:00")
    commit_files(repo, {"docs/changelog.rst": "typo fixed\n"}, "Fix typo in documentation", "2019-09-01T10:00:00+00:00")
    commit_files(repo, {"demo/core.py": CORE_FEATURE}, "Add multiply function", "2020-01-01T10:00:00+00:00")
    tag(repo, "0.2.0", "2020-01-02T10:00:00+00:00")

    commit_files(repo, {"demo/core.py": CORE_BREAK}, "Remove y parameter from compute", "2020-03-01T10:00:00+00:00")
    tag(repo, "0.2.1", "2020-03-02T10:00:00+00:00")

    commit_files(repo, {"demo/core.py": CORE_DEPRECATE}, "Deprecate helper", "2020-06-01T10:00:00+00:00")
    tag(repo, "0.2.2", "2020-06-02T10:00:00+00:00")
    commit_files(repo, {"demo/core.py": CORE_REMOVE_HELPER}, "Remove deprecated helper", "2020-09-01T10:00:00+00:00")
    tag(repo, "0.3.0", "2020-09-02T10:00:00+00:00")

    # 函数搬移到新文件
    commit_files(repo, {"demo/core.py": CORE_MOVED, "demo/extra.py": EXTRA_MULT},
                 "Move multiply to extra module", "2020-12-01T10:00:00+00:00")
    tag(repo, "0.3.1", "2020-12-02T10:00:00+00:00")

    # 改名
    commit_files(repo, {"demo/extra.py": EXTRA_RENAMED}, "Rename multiply to mult", "2021-01-01T10:00:00+00:00")
    tag(repo, "1.0.0", "2021-01-02T10:00:00+00:00")

    # 方法搬到基类（通过继承仍可访问，非破坏性）
    commit_files(repo, {"demo/base.py": BASE_PY, "demo/core.py": CORE_INHERIT}, "Split Engine into Base", "2021-06-01T10:00:00+00:00")
    tag(repo, "1.1.0", "2021-06-02T10:00:00+00:00")

    # 新增可选参数（非破坏）+ 新增公开函数，但只升 patch -> 违反 R2
    commit_files(repo, {"demo/core.py": CORE_OPTIONAL_PARAM}, "Add reset function", "2021-09-01T10:00:00+00:00")
    tag(repo, "1.1.1", "2021-09-02T10:00:00+00:00")
    return repo


@pytest.fixture()
def demo_db(tmp_path, demo_repo):
    from evotrace.db import EvotraceDB
    from evotrace.git_miner import GitMiner, collect_commits
    from evotrace.tracker import EvolutionTracker

    db = EvotraceDB(tmp_path / "evotrace.db")
    miner = GitMiner(demo_repo)
    collect_commits(miner, db, package="demo")
    tr = EvolutionTracker(miner, db, package="demo")
    tr.run()
    yield db, tr, miner
    miner.close()
    db.close()
