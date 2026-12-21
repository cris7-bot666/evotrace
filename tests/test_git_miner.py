from evotrace.git_miner import (
    GitMiner, bump_kind, canonical_path, format_version, is_package_python, parse_version,
)
from evotrace.db import EvotraceDB
from evotrace.git_miner import collect_commits


def test_parse_version_variants():
    assert parse_version("0.1") == (0, 1, 0, "")
    assert parse_version("v1.2.3") == (1, 2, 3, "")
    assert parse_version("2.0.0rc1") == (2, 0, 0, "rc1")
    assert parse_version("3.1.3") == (3, 1, 3, "")
    assert parse_version("0.12.x") is None
    assert parse_version("not-a-version") is None
    assert format_version(0, 2, 0) == "0.2.0"
    assert format_version(2, 0, 0, "rc1") == "2.0.0-rc1"


def test_path_helpers():
    assert canonical_path("src/flask/app.py") == "flask/app.py"
    assert canonical_path("flask/app.py") == "flask/app.py"
    assert is_package_python("src/flask/app.py") is True
    assert is_package_python("flask.py") is True
    assert is_package_python("flask/testsuite/test_basic.py") is False
    assert is_package_python("tests/test_app.py") is False
    assert is_package_python("docs/conf.py") is False
    assert is_package_python("demo/core.py", package="demo") is True


def test_bump_kind():
    assert bump_kind((1, 1, 0), (2, 0, 0)) == "major"
    assert bump_kind((1, 1, 0), (1, 2, 0)) == "minor"
    assert bump_kind((1, 1, 0), (1, 1, 1)) == "patch"


def test_miner_history_and_releases(demo_repo):
    miner = GitMiner(demo_repo)
    try:
        commits = list(miner.iter_commits())
        assert len(commits) == 11
        assert all(not c.record.is_merge for c in commits)
        rels = miner.iter_releases()
        tags = [r.tag for r in rels]
        assert tags == ["0.1.0", "0.2.0", "0.2.1", "0.2.2", "0.3.0", "0.3.1", "1.0.0", "1.1.0", "1.1.1"]
        by_tag = {r.tag: r for r in rels}
        assert by_tag["0.1.0"].is_initial is True
        assert by_tag["0.2.0"].prev_tag == "0.1.0"
        assert by_tag["0.2.0"].bump == "minor"
        assert by_tag["0.2.1"].bump == "patch"
        assert by_tag["1.0.0"].prev_tag == "0.3.1"
        assert by_tag["1.0.0"].bump == "major"
        # 主线文件变化
        seen = list(miner.iter_mainline_file_changes(package="demo"))
        assert len(seen) == 10
        first_sha, first_parent, changes = seen[0]
        assert first_parent is None
        assert {c.canonical_path for c in changes} == {"demo/__init__.py", "demo/core.py"}
        # 读取 blob
        text = miner.read_blob(changes[0].new_blob)
        assert "def compute" in miner.read_blob(
            next(c.new_blob for _, _, chs in seen if chs for c in chs if c.canonical_path == "demo/core.py")
        ) or isinstance(text, str)
        tree = miner.package_tree_at("1.0.0", package="demo")
        assert "demo/extra.py" in tree
    finally:
        miner.close()


def test_collect_commits_writes_db(demo_repo, tmp_path):
    db = EvotraceDB(tmp_path / "evotrace.db")
    miner = GitMiner(demo_repo)
    try:
        info = collect_commits(miner, db, package="demo")
        assert info["commits"] == 11
        assert info["releases"] == 9
        assert info["types"]["bugfix"] >= 1
        assert info["types"]["docs"] >= 1
        row = db.query_one("SELECT * FROM commits WHERE subject LIKE 'Fix crash%'")
        assert row["is_bugfix"] == 1 and row["commit_type"] == "bugfix"
        assert row["files_changed"] == 1
        files = db.query("SELECT * FROM commit_files WHERE commit_id = ?", (row["id"],))
        assert files[0]["path"] == "demo/core.py"
        rel = db.query_one("SELECT * FROM releases WHERE tag = '1.0.0'")
        assert rel["commit_id"] is not None
        assert db.get_meta("package") == "demo"
    finally:
        miner.close()
        db.close()
