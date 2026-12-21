"""Git 仓库挖掘：提取提交历史、文件改动、发布标签与主线代码变化。

实现采用「GitPython 提供仓库对象 + 批量 git 命令读取历史」的混合方式：
GitPython 负责仓库/标签/祖先关系等对象模型操作；大规模历史遍历使用
``git log --numstat`` 一次性输出，避免逐提交启动子进程带来的性能损耗。
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import git

from .bugfix import classify_commit, has_issue_ref
from .models import CommitRecord, FileChangeRecord, ReleaseRecord

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:(a|b|rc)(\d+))?$", re.I)

REC = "\x1e"
SEP = "\x1f"


def parse_version(tag: str) -> Optional[tuple[int, int, int, str]]:
    """解析语义化版本标签；``0.12.x`` 之类非版本标签返回 ``None``。"""
    m = _VERSION_RE.match(tag.strip())
    if not m:
        return None
    major, minor = int(m.group(1)), int(m.group(2))
    patch = int(m.group(3) or 0)
    pre = ""
    if m.group(4):
        pre = f"{m.group(4).lower()}{m.group(5)}"
    return major, minor, patch, pre


def format_version(major: int, minor: int, patch: int, pre: str = "") -> str:
    return f"{major}.{minor}.{patch}{('-' + pre) if pre else ''}"


def canonical_path(path: str) -> str:
    """去掉 ``src/`` 布局前缀，使 ``flask/`` 与 ``src/flask/`` 两个时代的路径连续。"""
    p = path.replace("\\", "/")
    if p.startswith("src/"):
        p = p[len("src/"):]
    return p


def is_package_python(path: str, package: str = "flask") -> bool:
    p = canonical_path(path)
    if not p.endswith(".py"):
        return False
    if p == f"{package}.py":
        return True
    if not p.startswith(package + "/"):
        return False
    # 0.9/0.10 的 flask/testsuite/ 是随包发布的测试代码，不计入库代码
    if p.startswith(package + "/testsuite/"):
        return False
    return True


def bump_kind(prev: tuple[int, int, int], cur: tuple[int, int, int]) -> str:
    if cur[0] != prev[0]:
        return "major"
    if cur[1] != prev[1]:
        return "minor"
    return "patch"


_PRE_NUM_RE = re.compile(r"[a-z]+(\d+)$")


def _date_key(r: ReleaseRecord) -> tuple:
    return (r.date or "9999-99-99", r.major, r.minor, r.patch, r.is_prerelease, r.prerelease)


def _precedence_key(r: ReleaseRecord) -> tuple:
    """SemVer 优先级：主/次/修订号，正式版高于同号预发布版，预发布序号递增。"""
    m = _PRE_NUM_RE.search(r.prerelease or "")
    pre_num = int(m.group(1)) if m else 0
    return (r.major, r.minor, r.patch, 1 if not r.is_prerelease else 0, pre_num)


@dataclass
class _RawCommit:
    record: CommitRecord
    files: list[tuple[str, int, int]]  # (path, additions, deletions)


class GitMiner:
    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path)
        self.repo = git.Repo(str(self.repo_path))
        self._cat: Optional[subprocess.Popen[bytes]] = None

    # -- 基础命令 --------------------------------------------------------------
    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            ["git", "-C", str(self.repo_path), *args],
            capture_output=True,
        )
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')[:400]}"
            )
        return proc

    def _git_text(self, *args: str, check: bool = True) -> str:
        return self._git(*args, check=check).stdout.decode("utf-8", "replace")

    def head_info(self) -> tuple[str, str]:
        out = self._git_text("log", "-1", "--format=%H" + SEP + "%aI", "HEAD").strip()
        sha, date = out.split(SEP)
        return sha, date

    def read_blob(self, sha: str) -> str:
        """按 blob SHA 读取文本内容（常驻 ``git cat-file --batch`` 进程，带内存缓存）。"""
        if not hasattr(self, "_blob_cache"):
            self._blob_cache: dict[str, str] = {}
        cached = self._blob_cache.get(sha)
        if cached is not None:
            return cached
        if self._cat is None:
            self._cat = subprocess.Popen(
                ["git", "-C", str(self.repo_path), "cat-file", "--batch"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            )
        assert self._cat.stdin is not None and self._cat.stdout is not None
        self._cat.stdin.write((sha + "\n").encode("ascii"))
        self._cat.stdin.flush()
        header = self._cat.stdout.readline().decode("ascii", "replace").strip()
        parts = header.split()
        if len(parts) < 3 or parts[1] == "missing":
            raise KeyError(f"blob not found: {sha}")
        size = int(parts[2])
        data = self._cat.stdout.read(size)
        self._cat.stdout.read(1)  # trailing newline
        text = data.decode("utf-8", "replace")
        self._blob_cache[sha] = text
        return text

    def close(self) -> None:
        if self._cat is not None:
            try:
                if self._cat.stdin:
                    self._cat.stdin.close()
                self._cat.wait(timeout=5)
            except Exception:
                self._cat.kill()
            self._cat = None
        try:
            self.repo.close()
        except Exception:
            pass

    # -- 提交历史 --------------------------------------------------------------
    def _iter_raw_commits(self) -> Iterator[_RawCommit]:
        proc = subprocess.Popen(
            [
                "git", "-C", str(self.repo_path), "log", "HEAD", "--no-renames",
                "--numstat", f"--format=format:{REC}%H{SEP}%P{SEP}%an{SEP}%ae{SEP}%aI{SEP}%cI{SEP}%s{SEP}%b",
            ],
            stdout=subprocess.PIPE,
        )
        assert proc.stdout is not None
        buf = b""
        chunk_size = 1 << 20
        while True:
            chunk = proc.stdout.read(chunk_size)
            if not chunk:
                break
            buf += chunk
        proc.wait()
        text = buf.decode("utf-8", "replace")
        for block in text.split(REC):
            if not block.strip():
                continue
            lines = block.split("\n")
            header = lines[0].split(SEP)
            if len(header) < 8:
                continue
            sha, parents_s, an, ae, ad, cd, subject, body = header[:8]
            parents = tuple(parents_s.split()) if parents_s.strip() else ()
            files: list[tuple[str, int, int]] = []
            add_sum = del_sum = 0
            for ln in lines[1:]:
                if not ln.strip():
                    continue
                parts = ln.split("\t")
                if len(parts) < 3:
                    continue
                add_s, del_s, path = parts[0], parts[1], "\t".join(parts[2:])
                adds = int(add_s) if add_s.isdigit() else 0
                dels = int(del_s) if del_s.isdigit() else 0
                files.append((path, adds, dels))
                add_sum += adds
                del_sum += dels
            rec = CommitRecord(
                sha=sha, parents=parents, author_name=an, author_email=ae,
                authored_at=ad, committed_at=cd, subject=subject, message=body.strip(),
                is_merge=len(parents) > 1, lines_added=add_sum, lines_deleted=del_sum,
                files_changed=len(files),
            )
            yield _RawCommit(rec, files)

    def iter_commits(self) -> Iterator[_RawCommit]:
        return self._iter_raw_commits()

    # -- 发布标签 --------------------------------------------------------------
    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        if ancestor == descendant:
            return True
        proc = self._git("merge-base", "--is-ancestor", ancestor, descendant, check=False)
        return proc.returncode == 0

    def iter_releases(self) -> list[ReleaseRecord]:
        fmt = f"%(refname:short){SEP}%(objecttype){SEP}%(objectname){SEP}%(*objectname){SEP}%(creatordate:iso-strict)"
        out = self._git_text("for-each-ref", "refs/tags", f"--format={fmt}")
        raw: list[ReleaseRecord] = []
        for line in out.splitlines():
            if not line.strip():
                continue
            tag, otype, oname, deref, cdate = (line.split(SEP) + [""] * 5)[:5]
            parsed = parse_version(tag)
            if parsed is None:
                continue
            major, minor, patch, pre = parsed
            commit_sha = deref if otype == "tag" and deref else oname
            date_str = cdate[:10]
            raw.append(
                ReleaseRecord(
                    tag=tag, version=format_version(major, minor, patch, pre),
                    major=major, minor=minor, patch=patch, prerelease=pre,
                    is_prerelease=bool(pre), date=date_str, commit_sha=commit_sha,
                )
            )

        raw.sort(key=_date_key)
        # 前驱发布（版本谱系还原）：
        # 1) 若存在同一 major.minor 版本线、发布日期不晚于当前版本、且优先级更低的发布
        #    （例如 3.0.0 -> 3.0.1、0.12.3 -> 0.12.4、2.2.4 -> 2.2.5），取其中优先级最高者；
        # 2) 否则（minor / major 发布）在当前提交的祖先发布中取优先级最高者；
        # 3) 仍没有则取日期更早的发布中优先级最高者。
        # 这样维护分支补丁发布与主线发布交错（如 2.3.0 与 2.2.5）时不会错配谱系。
        anc_cache: dict[str, set[str]] = {}
        for cur in raw:
            cur_key = _precedence_key(cur)
            same_line = [
                r for r in raw
                if r.tag != cur.tag and r.major == cur.major and r.minor == cur.minor
                and r.date <= cur.date and _precedence_key(r) < cur_key
            ]
            prev: Optional[ReleaseRecord] = None
            if same_line:
                prev = max(same_line, key=_precedence_key)
            else:
                if cur.commit_sha not in anc_cache:
                    anc_cache[cur.commit_sha] = set(self._git_text("rev-list", cur.commit_sha).split())
                anc_cur = anc_cache[cur.commit_sha]
                anc_cands = [r for r in raw if r.tag != cur.tag and r.commit_sha in anc_cur]
                if anc_cands:
                    prev = max(anc_cands, key=_precedence_key)
                else:
                    earlier = [r for r in raw if r.tag != cur.tag and r.date <= cur.date]
                    if earlier:
                        prev = max(earlier, key=_precedence_key)
            if prev is None:
                cur.is_initial = True
                continue
            cur.prev_tag = prev.tag
            cur.prev_version = prev.version
            if cur.is_prerelease or prev.is_prerelease:
                # 预发布谱系（rc1 -> rc2 -> 正式版）不纳入 SemVer 增量校验
                cur.bump = None
            else:
                cur.bump = bump_kind((prev.major, prev.minor, prev.patch), (cur.major, cur.minor, cur.patch))
        return raw

    # -- 主线代码变化 ----------------------------------------------------------
    def iter_mainline_file_changes(self, package: str = "flask") -> Iterator[tuple[str, Optional[str], list[FileChangeRecord]]]:
        """按时间正序产出主线（first-parent 链）上每次提交对包内 Python 文件的改动。

        每个元素为 ``(commit_sha, first_parent_sha, [FileChangeRecord, ...])``；
        合并提交与其第一父提交比较，即该合并节点实际带入主线的代码变化。
        """
        paths = [package, f"src/{package}", f"{package}.py"]
        out = self._git_text(
            "log", "--first-parent", "--reverse", "--root", "--raw", "--no-renames",
            f"--format=format:{REC}%H{SEP}%P", "HEAD", "--", *paths,
        )
        for block in out.split(REC):
            if not block.strip():
                continue
            lines = block.split("\n")
            head = lines[0].split(SEP)
            sha = head[0]
            parents = head[1].split() if len(head) > 1 and head[1].strip() else []
            first_parent = parents[0] if parents else None
            changes: list[FileChangeRecord] = []
            for ln in lines[1:]:
                if not ln.startswith(":"):
                    continue
                meta, _, path = ln.partition("\t")
                if not path:
                    continue
                fields = meta[1:].split()
                if len(fields) < 5:
                    continue
                old_blob, new_blob, status = fields[2], fields[3], fields[4][0]
                if not is_package_python(path, package):
                    continue
                changes.append(
                    FileChangeRecord(
                        path=path, canonical_path=canonical_path(path), status=status,
                        old_blob=old_blob if set(old_blob) != {"0"} else "",
                        new_blob=new_blob if set(new_blob) != {"0"} else "",
                        is_python=True,
                    )
                )
            yield sha, first_parent, changes

    # -- 发布快照 --------------------------------------------------------------
    def package_tree_at(self, rev: str, package: str = "flask") -> dict[str, str]:
        """返回某个修订下包内 Python 文件的 ``{canonical_path: blob_sha}``。"""
        out = self._git("ls-tree", "-r", "-z", rev).stdout
        result: dict[str, str] = {}
        for item in out.split(b"\x00"):
            if not item:
                continue
            meta, _, path_b = item.partition(b"\t")
            path = path_b.decode("utf-8", "replace")
            if not is_package_python(path, package):
                continue
            fields = meta.decode("ascii", "replace").split()
            if len(fields) >= 3 and fields[1] == "blob":
                result[canonical_path(path)] = fields[2]
        return result

    def ancestor_set(self, sha: str) -> set[str]:
        out = self._git_text("rev-list", sha)
        return set(out.split())


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def collect_commits(miner: GitMiner, db, package: str = "flask", repo_name: Optional[str] = None) -> dict[str, int]:
    """把提交历史、改动文件、发布标签写入数据库，返回统计信息。"""
    from .db import EvotraceDB  # noqa: F401  (仅用于类型提示)

    head_sha, head_date = miner.head_info()
    repo_id = db.insert("repos", {
        "name": repo_name or miner.repo_path.name, "path": str(miner.repo_path),
        "head_sha": head_sha, "head_date": head_date, "commit_count": 0, "collected_at": now_iso(),
    })
    n_commits = 0
    type_counter: dict[str, int] = {}
    sha_to_id: dict[str, int] = {}
    with db.transaction() as conn:
        for raw in miner.iter_commits():
            rec = raw.record
            dt = datetime.fromisoformat(rec.authored_at)
            paths = [p for p, _, _ in raw.files]
            cls = classify_commit(rec.subject, rec.message, paths, is_merge=rec.is_merge, n_parents=len(rec.parents))
            type_counter[cls.commit_type] = type_counter.get(cls.commit_type, 0) + 1
            cur = conn.execute(
                """INSERT INTO commits (repo_id, sha, parents, is_merge, author_name, author_email,
                       authored_at, committed_at, year, month, weekday, hour, subject, message,
                       lines_added, lines_deleted, files_changed, commit_type, is_bugfix, is_release, has_issue_ref)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    repo_id, rec.sha, " ".join(rec.parents), int(rec.is_merge), rec.author_name, rec.author_email,
                    rec.authored_at, rec.committed_at, dt.year, dt.month, dt.weekday(), dt.hour,
                    rec.subject, rec.message, rec.lines_added, rec.lines_deleted, rec.files_changed,
                    cls.commit_type, int(cls.is_bugfix), 0, int(has_issue_ref(rec.subject + " " + rec.message)),
                ),
            )
            cid = int(cur.lastrowid)
            sha_to_id[rec.sha] = cid
            if raw.files:
                conn.executemany(
                    """INSERT INTO commit_files (commit_id, path, canonical_path, status, additions, deletions,
                           is_python, is_test, is_docs) VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        (
                            cid, p, canonical_path(p), "M", a, d,
                            int(p.endswith(".py")), int("/tests/" in f"/{p}" or p.startswith("tests/")),
                            int(p.startswith("docs/") or p.endswith((".rst", ".md"))),
                        )
                        for p, a, d in raw.files
                    ],
                )
            n_commits += 1

        releases = miner.iter_releases()
        for rel in releases:
            cid = sha_to_id.get(rel.commit_sha)
            if cid is None:
                row = conn.execute("SELECT id FROM commits WHERE sha = ?", (rel.commit_sha,)).fetchone()
                cid = row[0] if row else None
            conn.execute(
                """INSERT OR IGNORE INTO releases (tag, version, major, minor, patch, prerelease, is_prerelease,
                       date, commit_sha, commit_id, prev_tag, prev_version, bump, is_initial)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rel.tag, rel.version, rel.major, rel.minor, rel.patch, rel.prerelease, int(rel.is_prerelease),
                    rel.date, rel.commit_sha, cid, rel.prev_tag, rel.prev_version, rel.bump, int(rel.is_initial),
                ),
            )
        conn.execute("UPDATE repos SET commit_count = ? WHERE id = ?", (n_commits, repo_id))
        # 标记发布提交
        conn.execute("UPDATE commits SET is_release = 1 WHERE id IN (SELECT commit_id FROM releases WHERE commit_id IS NOT NULL)")
    db.set_meta("package", package)
    db.set_meta("repo_path", str(miner.repo_path))
    db.set_meta("repo_head", {"sha": head_sha, "date": head_date})
    return {"commits": n_commits, "releases": len(releases), "types": type_counter}
