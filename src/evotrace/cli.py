"""evotrace 命令行入口（基于 click）。"""
from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path
from typing import Optional

import click
from rich.console import Console

from . import __version__
from .bugfix import reclassify_database
from .db import DB_FILENAME, EvotraceDB
from .figures import generate_all
from .git_miner import GitMiner, collect_commits, now_iso
from .metrics import (
    compute_release_facts,
    compute_release_metrics,
    export_results,
    overall_summary,
)
from .report import generate_markdown
from .tracker import EvolutionTracker

console = Console()


def _require_db(db_path: str) -> EvotraceDB:
    p = Path(db_path)
    if not p.exists():
        raise click.ClickException(f"数据库 {db_path} 不存在，请先运行 evotrace collect")
    return EvotraceDB(p)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="evotrace")
def cli() -> None:
    """evotrace —— 开源 Python 项目演化规律分析工具。

    数据库固定命名为 evotrace.db（数据库名 evotrace）。
    """


@cli.command("collect")
@click.option("--repo", required=True, type=click.Path(exists=True, file_okay=False), help="待分析 Git 仓库路径")
@click.option("--package", default="flask", show_default=True, help="被分析的 Python 包名")
@click.option("--db", "db_path", default=DB_FILENAME, show_default=True, help="SQLite 数据库文件（evotrace）")
@click.option("--force", is_flag=True, help="若数据库已存在则删除重建")
def collect_cmd(repo: str, package: str, db_path: str, force: bool) -> None:
    """阶段 1：挖掘 Git 历史并追踪函数级演化，写入 evotrace.db。"""
    db_file = Path(db_path)
    if db_file.exists():
        if not force:
            raise click.ClickException(f"{db_path} 已存在；如需重建请加 --force")
        for suffix in ("", "-journal", "-wal", "-shm"):
            f = Path(str(db_file) + suffix)
            if f.exists():
                f.unlink()
    started = now_iso()
    t0 = time.time()
    db = EvotraceDB(db_file)
    miner = GitMiner(repo)
    try:
        info = collect_commits(miner, db, package, repo_name=Path(repo).resolve().name)
        console.print(f"[cyan]提交历史[/] collected {info['commits']} commits, {info['releases']} releases in {time.time() - t0:.1f}s")
        t1 = time.time()
        tracker = EvolutionTracker(miner, db, package)
        stats = tracker.run()
        console.print(f"[cyan]函数演化[/] tracked {stats.mainline_commits} mainline commits in {time.time() - t1:.1f}s")
        db.set_meta("tracker_stats", json.dumps(dataclasses.asdict(stats), ensure_ascii=False))
        db.set_meta("tracker_errors", json.dumps(tracker.error_examples, ensure_ascii=False))
        db.set_meta("tracker_shims", json.dumps(tracker.shim_examples, ensure_ascii=False))
        db.conn.execute(
            "INSERT INTO analysis_runs (repo, package, started_at, finished_at, stats_json) VALUES (?,?,?,?,?)",
            (str(repo), package, started, now_iso(), json.dumps({"collect": info, "tracker": dataclasses.asdict(stats)}, ensure_ascii=False)),
        )
        db.conn.commit()
    finally:
        miner.close()
        db.close()
    console.print(f"[green]收集完成[/]，耗时 {time.time() - t0:.1f}s，数据库：{db_path}")


@cli.command("analyze")
@click.option("--repo", required=True, type=click.Path(exists=True, file_okay=False), help="待分析 Git 仓库路径")
@click.option("--package", default="flask", show_default=True)
@click.option("--db", "db_path", default=DB_FILENAME, show_default=True)
@click.option("--out", "out_dir", default="results", show_default=True, help="CSV/JSON 导出目录")
def analyze_cmd(repo: str, package: str, db_path: str, out_dir: str) -> None:
    """阶段 2：发布快照度量、发布事实提取、z3 规则校验、结果导出。"""
    db = _require_db(db_path)
    miner = GitMiner(repo)
    try:
        t0 = time.time()
        rel_metrics = compute_release_metrics(db, miner, package)
        console.print(f"[cyan]发布快照[/] {len(rel_metrics)} releases in {time.time() - t0:.1f}s")
        t1 = time.time()
        facts = compute_release_facts(db, miner, package)
        semver = facts["semver"]
        counts = {"consistent": 0, "violation": 0, "skipped": 0}
        for s in semver:
            counts[s["status"]] = counts.get(s["status"], 0) + 1
        console.print(f"[cyan]z3 校验[/] SemVer: {counts}；弃用纪律移除事件 {len(facts['removals'])} 起 in {time.time() - t1:.1f}s")
        written = export_results(db, out_dir)
        console.print(f"[green]结果已导出[/] {len(written)} 个文件 -> {out_dir}")
    finally:
        miner.close()
        db.close()


@cli.command("report")
@click.option("--db", "db_path", default=DB_FILENAME, show_default=True)
@click.option("--out", "out_dir", default="results", show_default=True)
def report_cmd(db_path: str, out_dir: str) -> None:
    """阶段 3：渲染图表与 Markdown 摘要。"""
    db = _require_db(db_path)
    try:
        figures = generate_all(db, Path(out_dir) / "figures")
        md = generate_markdown(db, out_dir)
        console.print(f"[green]图表已生成[/] {len(figures)} 张 -> {Path(out_dir) / 'figures'}")
        console.print(f"[green]摘要已生成[/] {md}")
    finally:
        db.close()


@cli.command("run-all")
@click.option("--repo", required=True, type=click.Path(exists=True, file_okay=False))
@click.option("--package", default="flask", show_default=True)
@click.option("--workdir", default=".", show_default=True, help="工作目录：数据库与结果均写入其中")
@click.option("--force", is_flag=True, help="删除已有 evotrace.db 后重建")
def run_all_cmd(repo: str, package: str, workdir: str, force: bool) -> None:
    """一键执行 collect → analyze → report。"""
    wd = Path(workdir)
    wd.mkdir(parents=True, exist_ok=True)
    db_path = str(wd / DB_FILENAME)
    out_dir = str(wd / "results")
    ctx = click.Context(collect_cmd)
    ctx.invoke(collect_cmd, repo=repo, package=package, db_path=db_path, force=force)
    ctx.invoke(analyze_cmd, repo=repo, package=package, db_path=db_path, out_dir=out_dir)
    ctx.invoke(report_cmd, db_path=db_path, out_dir=out_dir)


@cli.command("reclassify")
@click.option("--db", "db_path", default=DB_FILENAME, show_default=True)
def reclassify_cmd(db_path: str) -> None:
    """用当前分类规则重新标注 commits.commit_type（不重新挖掘历史）。"""
    db = _require_db(db_path)
    try:
        counts = reclassify_database(db)
        console.print("[green]已重新分类[/] " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    finally:
        db.close()


@cli.command("info")
@click.option("--db", "db_path", default=DB_FILENAME, show_default=True)
def info_cmd(db_path: str) -> None:
    """显示数据库概况。"""
    db = _require_db(db_path)
    try:
        counts = db.table_counts()
        console.print("[bold]evotrace.db 表记录数[/]")
        for k, v in counts.items():
            console.print(f"  {k:20s} {v}")
        if counts["commits"]:
            s = overall_summary(db)
            console.print(f"\n提交 {s['total_commits']}，非合并 {s['non_merge_commits']}，发布 {s['n_releases']}，"
                          f"缺陷修复占非合并提交 {s['non_merge_bugfix_ratio']:.1%}")
    finally:
        db.close()


if __name__ == "__main__":  # pragma: no cover
    cli()
