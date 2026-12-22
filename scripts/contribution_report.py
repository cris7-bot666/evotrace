#!/usr/bin/env python3
"""按 Git 提交记录统计组员贡献度，生成 results/contributions.csv 与 contributions.md。

口径说明：
* 提交数与提交占比：直接来自 git log（以作者邮箱区分成员）。
* 代码行贡献：只统计 src/、tests/、scripts/ 下文本文件的增删行（来自 git log --numstat），
  不把 docs/、data/、results/ 中的报告、数据库与结果数据计入代码行，避免文档体量干扰。
* 负责模块：来自规范提交信息中的 scope（如 feat(tracker)）以及各提交改动的主要目录。

用法：python scripts/contribution_report.py [--repo .] [--out results]
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path

REC = "\x1e"
SEP = "\x1f"
CODE_PREFIXES = ("src/", "tests/", "scripts/")
SCOPE_RE = re.compile(r"^[a-z]+\(([^)]+)\)!?:\s*(.+)$")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    return proc.stdout.decode("utf-8", "replace")


def parse_commits(repo: Path):
    fmt = f"--format=format:{REC}%H{SEP}%an{SEP}%ae{SEP}%aI{SEP}%s"
    out = git(repo, "log", "--reverse", "--no-renames", "--numstat", fmt)
    commits = []
    for block in out.split(REC):
        if not block.strip():
            continue
        lines = block.split("\n")
        head = lines[0].split(SEP)
        if len(head) < 5:
            continue
        sha, an, ae, ad, subject = head[:5]
        files = []
        for ln in lines[1:]:
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            add = int(parts[0]) if parts[0].isdigit() else 0
            dele = int(parts[1]) if parts[1].isdigit() else 0
            files.append((parts[2], add, dele))
        commits.append({"sha": sha, "author": an, "email": ae.lower(), "date": ad[:10], "subject": subject, "files": files})
    return commits


def build_stats(commits):
    stats = {}
    for c in commits:
        key = (c["author"], c["email"])
        st = stats.setdefault(key, {
            "author": c["author"], "email": c["email"], "commits": 0, "code_commits": 0, "docs_commits": 0,
            "code_insertions": 0, "code_deletions": 0, "files_touched": 0, "scopes": defaultdict(int),
            "dirs": defaultdict(int), "first_commit": c["date"], "last_commit": c["date"],
        })
        st["commits"] += 1
        st["last_commit"] = c["date"]
        is_code = False
        for path, add, dele in c["files"]:
            p = path.replace("\\", "/")
            st["files_touched"] += 1
            top = p.split("/")[0] + ("/" + p.split("/")[1] if p.startswith("src/") and "/" in p else "")
            st["dirs"][top] += 1
            if p.startswith(CODE_PREFIXES):
                is_code = True
                st["code_insertions"] += add
                st["code_deletions"] += dele
        if is_code:
            st["code_commits"] += 1
        else:
            st["docs_commits"] += 1
        m = SCOPE_RE.match(c["subject"])
        scope = m.group(1) if m else c["subject"].split(":")[0]
        st["scopes"][scope] += 1
    total_commits = len(commits)
    total_code_lines = sum(s["code_insertions"] + s["code_deletions"] for s in stats.values()) or 1
    rows = []
    for st in stats.values():
        code_lines = st["code_insertions"] + st["code_deletions"]
        rows.append({
            "author": st["author"], "email": st["email"], "commits": st["commits"],
            "commit_share": round(st["commits"] / total_commits, 4),
            "code_commits": st["code_commits"], "docs_commits": st["docs_commits"],
            "code_insertions": st["code_insertions"], "code_deletions": st["code_deletions"],
            "code_lines": code_lines, "code_line_share": round(code_lines / total_code_lines, 4),
            "files_touched": st["files_touched"],
            "modules": "; ".join(f"{k}×{v}" for k, v in sorted(st["scopes"].items(), key=lambda kv: (-kv[1], kv[0]))),
            "main_dirs": "; ".join(f"{k}×{v}" for k, v in sorted(st["dirs"].items(), key=lambda kv: (-kv[1], kv[0]))[:6]),
            "first_commit": st["first_commit"], "last_commit": st["last_commit"],
        })
    rows.sort(key=lambda r: (-r["commits"], r["author"]))
    return rows, total_commits, total_code_lines


def write_outputs(out_dir: Path, rows, total_commits, total_code_lines, commits):
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "contributions.csv"
    fields = list(rows[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    total_insertions = sum(r["code_insertions"] for r in rows)
    total_deletions = sum(r["code_deletions"] for r in rows)
    lines = [
        "# 组员贡献度统计（由 scripts/contribution_report.py 依据 Git 提交记录自动生成）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 提交总数：{total_commits}；代码行（仅统计 src/、tests/、scripts/）新增 {total_insertions} 行、删除 {total_deletions} 行，合计 {total_code_lines} 行",
        "",
        "## 1. 总体贡献",
        "",
        "| 组员 | 邮箱 | 提交数 | 提交占比 | 代码提交 | 文档/数据提交 | 代码新增行 | 代码删除行 | 代码行占比 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(f"| {r['author']} | {r['email']} | {r['commits']} | {r['commit_share']:.1%} | {r['code_commits']} | "
                     f"{r['docs_commits']} | {r['code_insertions']} | {r['code_deletions']} | {r['code_line_share']:.1%} |")
    lines += ["", "## 2. 负责模块（按提交 scope 统计）", "", "| 组员 | 负责模块（提交数） | 主要改动目录（文件次数） |", "|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['author']} | {r['modules']} | {r['main_dirs']} |")
    lines += ["", "## 3. 提交明细", "", "| # | 提交 | 日期 | 作者 | 提交信息 | 改动文件数 | 代码增删行 |", "|---:|---|---|---|---|---:|---:|"]
    per_author_seq = defaultdict(int)
    for i, c in enumerate(commits, 1):
        key = (c["author"], c["email"])
        per_author_seq[key] += 1
        code_add = sum(a for p, a, _ in c["files"] if p.replace("\\", "/").startswith(CODE_PREFIXES))
        code_del = sum(d for p, _, d in c["files"] if p.replace("\\", "/").startswith(CODE_PREFIXES))
        sha_label = "HEAD" if i == len(commits) else c["sha"][:7]
        lines.append(f"| {i} | {sha_label} | {c['date']} | {c['author']} | {c['subject']} | {len(c['files'])} | +{code_add} / -{code_del} |")
    md_path = out_dir / "contributions.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, md_path


def main() -> None:
    ap = argparse.ArgumentParser(description="按 Git 提交记录统计组员贡献度")
    ap.add_argument("--repo", default=".", help="Git 仓库路径")
    ap.add_argument("--out", default="results", help="输出目录")
    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    commits = parse_commits(repo)
    rows, total_commits, total_code_lines = build_stats(commits)
    csv_path, md_path = write_outputs(Path(args.out), rows, total_commits, total_code_lines, commits)
    print("已生成：", csv_path, "、", md_path)
    for r in rows:
        print(f"  {r['author']}: 提交 {r['commits']} 个（{r['commit_share']:.1%}），代码行 {r['code_lines']} 行（{r['code_line_share']:.1%}），模块：{r['modules']}")


if __name__ == "__main__":
    main()
