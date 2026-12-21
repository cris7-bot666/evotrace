from evotrace.cst_parser import parse_module
from evotrace.tracker import EvolutionTracker, analyze_signature_change, effective_params


def fn(src, qual="f"):
    return parse_module(src, "demo/x.py").function_map()[qual]


def test_effective_params_strips_self_and_cls():
    m = fn("class C:\n    def m(self, a):\n        return a\n\n    @classmethod\n    def c(cls, a):\n        return a\n\n    @staticmethod\n    def s(a):\n        return a\n", "C.m")
    mm = parse_module("class C:\n    def m(self, a):\n        return a\n\n    @classmethod\n    def c(cls, a):\n        return a\n\n    @staticmethod\n    def s(a):\n        return a\n", "demo/x.py").function_map()
    assert [p.name for p in effective_params(mm["C.m"])] == ["a"]
    assert [p.name for p in effective_params(mm["C.c"])] == ["a"]
    assert [p.name for p in effective_params(mm["C.s"])] == ["a"]


def test_signature_change_optional_and_required_params():
    old = fn("def f(a, b=1):\n    return a\n")
    new = fn("def f(a, b=1, c=2, d=3):\n    return a\n")
    d = analyze_signature_change(old, new)
    assert d.breaking is False and d.params_added == 2
    kinds = {k for k, _, _ in d.events}
    assert kinds == {"optional_param_added"}

    new_req = fn("def f(a, b=1, *, c):\n    return a\n")
    d = analyze_signature_change(old, new_req)
    assert d.breaking is True
    assert ("required_param_added", "c", True) in d.events


def test_signature_change_removed_and_renamed_params():
    old = fn("def f(a, b, c=1):\n    return a\n")
    new = fn("def f(a, c=1):\n    return a\n")
    d = analyze_signature_change(old, new)
    assert d.breaking is True and ("param_removed", "b", True) in d.events

    renamed = fn("def f(a, bb, c=1):\n    return a\n")
    d2 = analyze_signature_change(old, renamed)
    assert d2.breaking is True
    assert ("param_renamed", "b -> bb", True) in d2.events


def test_signature_change_kind_and_default():
    old = fn("def f(a, b=1):\n    return a\n")
    kwonly = fn("def f(a, *, b=1):\n    return a\n")
    d = analyze_signature_change(old, kwonly)
    assert d.breaking is True
    assert any(k == "param_kind_changed" for k, _, _ in d.events)

    nodefault = fn("def f(a, b):\n    return a\n")
    d2 = analyze_signature_change(old, nodefault)
    assert d2.breaking is True and any(k == "default_removed" for k, _, _ in d2.events)


def test_signature_change_return_annotation_not_breaking():
    old = fn("def f(a):\n    return a\n")
    new = fn("def f(a) -> int:\n    return a\n")
    d = analyze_signature_change(old, new)
    assert d.breaking is False
    assert any(k == "return_annotation_changed" for k, _, _ in d.events)


def test_var_params_added_non_breaking():
    old = fn("def f(a):\n    return a\n")
    new = fn("def f(a, *args, **kwargs):\n    return a\n")
    d = analyze_signature_change(old, new)
    assert d.breaking is False
    kinds = {k for k, _, _ in d.events}
    assert kinds == {"var_positional_added", "var_keyword_added"}


def test_tracker_on_demo_repo(demo_db):
    db, tr, _miner = demo_db
    st = tr.stats
    assert st.mainline_commits == 10
    assert st.parse_errors == 0
    assert st.breaking_events > 0
    assert st.inherited_moves >= 1

    # 提交类型
    types = {r["subject"]: r["commit_type"] for r in db.query("SELECT subject, commit_type FROM commits")}
    assert types["Fix crash in compute when inputs are None"] == "bugfix"
    assert types["Fix typo in documentation"] == "docs"
    assert types["Add multiply function"] == "feature"

    # 函数演化：multiply 从 core 搬到 extra，再改名 mult，应是同一个函数实体
    rows = db.query("SELECT * FROM functions WHERE name IN ('multiply', 'mult')")
    assert len(rows) == 1
    f = rows[0]
    assert f["path"] == "demo/extra.py" and f["qualname"] == "mult"
    changes = db.query("SELECT change_type FROM function_changes WHERE function_id = ? ORDER BY id", (f["id"],))
    cts = [c["change_type"] for c in changes]
    assert "moved" in cts and "renamed" in cts

    # 破坏性变更种类
    kinds = {r["kind"] for r in db.query("SELECT DISTINCT kind FROM breaking_changes")}
    assert {"removed", "moved", "renamed", "param_removed"} <= kinds

    # 搬到基类的 start 不算破坏性变更：Engine.start 迁移为同一实体 Base.start
    start_rows = db.query("SELECT * FROM functions WHERE name = 'start'")
    assert len(start_rows) == 1
    assert start_rows[0]["qualname"] == "Base.start" and start_rows[0]["path"] == "demo/base.py"
    bc = db.query("SELECT * FROM breaking_changes WHERE function_id IN (SELECT id FROM functions WHERE qualname = 'Base.start')")
    assert bc == []

    # 私有函数的变化不计为破坏性
    priv = db.query("SELECT * FROM breaking_changes WHERE qualname LIKE '%private%'")
    assert priv == []

    # 新增可选参数不算破坏性
    compute_changes = db.query(
        """SELECT c.change_type, c.is_breaking, c.breaking_kind FROM function_changes c
           JOIN functions f ON f.id = c.function_id WHERE f.qualname = 'compute' ORDER BY c.id"""
    )
    assert any(c["change_type"] == "body_and_signature" and c["breaking_kind"] == "param_removed" for c in compute_changes)
    assert compute_changes[-1]["is_breaking"] == 0

    # 弃用标记与消亡记录
    helper = db.query_one("SELECT * FROM functions WHERE qualname = 'helper'")
    assert helper["ever_deprecated"] == 1
    assert helper["died_date"] == "2020-09-01"
    assert helper["death_kind"] == "removed"


def test_import_aware_base_class_resolution():
    """模拟 Flask 3.0：旧类同名新类通过 import 别名继承（class Blueprint(SansioBlueprint)）。"""
    from evotrace.models import ClassInfo

    tr = EvolutionTracker.__new__(EvolutionTracker)
    tr.class_state = {
        "flask/blueprints.py": {"Blueprint": ClassInfo("flask/blueprints.py", "Blueprint", 1, ["SansioBlueprint"], [], True, False)},
        "flask/sansio/blueprints.py": {"Blueprint": ClassInfo("flask/sansio/blueprints.py", "Blueprint", 1, ["Scaffold"], [], True, False)},
        "flask/sansio/scaffold.py": {"Scaffold": ClassInfo("flask/sansio/scaffold.py", "Scaffold", 1, [], [], True, False)},
    }
    tr.imports_state = {
        "flask/blueprints.py": {"SansioBlueprint": ("flask.sansio.blueprints", "Blueprint")},
        "flask/sansio/blueprints.py": {"Scaffold": ("flask.sansio.scaffold", "Scaffold")},
    }
    assert tr._is_base_of("flask/sansio/blueprints.py", "Blueprint", "flask/blueprints.py", "Blueprint") is True
    assert tr._is_base_of("flask/sansio/scaffold.py", "Scaffold", "flask/blueprints.py", "Blueprint") is True
    assert tr._is_base_of("flask/sansio/scaffold.py", "Scaffold", "flask/sansio/blueprints.py", "Blueprint") is True
    assert tr._is_base_of("flask/blueprints.py", "Blueprint", "flask/sansio/blueprints.py", "Blueprint") is False
