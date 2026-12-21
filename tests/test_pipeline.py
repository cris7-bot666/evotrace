import json
from pathlib import Path

from click.testing import CliRunner

from evotrace import metrics
from evotrace.cli import cli
from evotrace.db import EvotraceDB
from evotrace.figures import generate_all
from evotrace.git_miner import GitMiner
from evotrace.report import generate_markdown
from evotrace.z3_verify import R1_0X, R2


def run_pipeline(demo_repo, workdir: Path):
    runner = CliRunner()
    res = runner.invoke(cli, ["run-all", "--repo", str(demo_repo), "--package", "demo",
                              "--workdir", str(workdir), "--force"])
    assert res.exit_code == 0, res.output
    return res


def test_run_all_cli_end_to_end(demo_repo, tmp_path):
    res = run_pipeline(demo_repo, tmp_path)
    db_path = tmp_path / "evotrace.db"
    assert db_path.exists()
    db = EvotraceDB(db_path)
    try:
        counts = db.table_counts()
        assert counts["commits"] == 11
        assert counts["releases"] == 9
        assert counts["functions"] >= 6
        assert counts["release_metrics"] == 9
        assert counts["release_facts"] == 9
        assert counts["removals"] >= 1

        facts = {r["tag"]: dict(r) for r in db.query(
            "SELECT r.tag, f.* FROM release_facts f JOIN releases r ON r.id = f.release_id")}
        status = {t: f["z3_status"] for t, f in facts.items()}
        assert status["0.1.0"] == "skipped"
        assert status["0.2.0"] == "consistent"
        assert status["0.2.1"] == "violation"
        assert status["0.2.2"] == "consistent"
        assert status["0.3.0"] == "consistent"
        assert status["0.3.1"] == "violation"
        assert status["1.0.0"] == "consistent"
        assert status["1.1.0"] == "consistent"
        assert status["1.1.1"] == "violation"
        # 0.x 阶段使用 R1_0x 规则：破坏性变更至少需要递增次版本号
        assert R1_0X in facts["0.2.1"]["z3_unsat_core"]
        assert R1_0X in facts["0.3.1"]["z3_unsat_core"]
        assert R2 in facts["1.1.1"]["z3_unsat_core"]
        assert "反事实查询" in facts["0.2.1"]["z3_explanation"]

        removals = {r["qualname"]: dict(r) for r in db.query("SELECT * FROM removals")}
        assert len(removals) == 1
        assert removals["helper"]["deprecated_before"] == 1
        assert removals["helper"]["z3_status"] == "consistent"
        assert "0.2.2" in removals["helper"]["deprecated_tags"]
    finally:
        db.close()

    out = tmp_path / "results"
    for name in ["yearly_stats.csv", "authors.csv", "hotspots.csv", "function_lifetimes.csv",
                 "survival.csv", "bugfix_phase.csv", "releases.csv", "z3_semver.csv",
                 "z3_deprecation.csv", "breaking_changes.csv", "commit_types.csv",
                 "summary.json", "report.md"]:
        assert (out / name).exists(), name
    figs = sorted((out / "figures").glob("*.png"))
    assert len(figs) == 12
    assert all(p.stat().st_size > 5000 for p in figs)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["overall"]["total_commits"] == 11
    assert summary["table_counts"]["releases"] == 9
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "evotrace 分析报告摘要" in md and "0.2.1" in md


def test_collect_requires_force_when_db_exists(demo_repo, tmp_path):
    runner = CliRunner()
    args = ["collect", "--repo", str(demo_repo), "--package", "demo", "--db", str(tmp_path / "evotrace.db")]
    assert runner.invoke(cli, args).exit_code == 0
    res2 = runner.invoke(cli, args)
    assert res2.exit_code != 0
    assert "--force" in res2.output


def test_info_and_report_commands(demo_repo, tmp_path):
    runner = CliRunner()
    assert runner.invoke(cli, ["info", "--db", str(tmp_path / "missing.db")]).exit_code != 0
    run_pipeline(demo_repo, tmp_path)
    res = runner.invoke(cli, ["info", "--db", str(tmp_path / "evotrace.db")])
    assert res.exit_code == 0
    assert "commits" in res.output and "11" in res.output
    res2 = runner.invoke(cli, ["report", "--db", str(tmp_path / "evotrace.db"), "--out", str(tmp_path / "r2")])
    assert res2.exit_code == 0
    assert (tmp_path / "r2" / "report.md").exists()


def test_metrics_helpers_on_pipeline_db(demo_repo, tmp_path):
    run_pipeline(demo_repo, tmp_path)
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        yearly = metrics.yearly_stats(db)
        assert [y["year"] for y in yearly] == [2019, 2020, 2021]
        assert sum(y["commits"] for y in yearly) == 11
        authors = metrics.author_stats(db)
        assert len(authors) == 1 and authors[0]["commits"] == 11 and authors[0]["share"] == 1.0
        conc = metrics.concentration_stats(db)
        assert conc["n_authors"] == 1 and conc["top1_share"] == 1.0
        hotspots = metrics.hotspot_stats(db, top=5)
        assert hotspots and hotspots[0]["changes"] >= 3
        life = metrics.lifetime_stats(db)
        assert life["n_functions"] >= 6 and life["n_died"] >= 1
        assert life["survival"][0]["eligible"] >= life["survival"][0]["survived"]
        phase = metrics.bugfix_release_phase(db)
        assert len(phase) == 5
        assert sum(p["commits"] for p in phase) == 11
        overall = metrics.overall_summary(db)
        assert overall["total_commits"] == 11
        assert overall["first_release"] == "0.1.0" and overall["last_release"] == "1.1.1"
    finally:
        db.close()


def test_figures_and_markdown_direct(demo_repo, tmp_path):
    run_pipeline(demo_repo, tmp_path)
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        miner = GitMiner(demo_repo)
        metrics.compute_release_metrics(db, miner, "demo")
        miner.close()
        figs = generate_all(db, tmp_path / "figs")
        assert len(figs) == 12
        md = generate_markdown(db, tmp_path / "md")
        assert "SemVer 规则违规明细" in md.read_text(encoding="utf-8")
    finally:
        db.close()


def test_reclassify_command_restores_types(demo_repo, tmp_path):
    run_pipeline(demo_repo, tmp_path)
    db_path = tmp_path / "evotrace.db"
    db = EvotraceDB(db_path)
    try:
        db.conn.execute("UPDATE commits SET commit_type = 'other', is_bugfix = 0 WHERE subject LIKE 'Fix crash%'")
        db.conn.commit()
    finally:
        db.close()
    res = CliRunner().invoke(cli, ["reclassify", "--db", str(db_path)])
    assert res.exit_code == 0
    assert "bugfix=" in res.output
    db = EvotraceDB(db_path)
    try:
        row = db.query_one("SELECT commit_type, is_bugfix FROM commits WHERE subject LIKE 'Fix crash%'")
        assert row["commit_type"] == "bugfix" and row["is_bugfix"] == 1
    finally:
        db.close()
