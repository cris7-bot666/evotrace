"""函数级演化追踪：沿主线（first-parent 链）逐提交比较包内函数的变化。

核心流程（每个主线提交）：

1. 对发生变化的 Python 文件，分别解析父提交版本与当前版本（libcst）；
2. 同名同限定名（qualname）的函数逐一比对签名、函数体指纹、文档串、装饰器，
   得到 ``added / body_changed / signature_changed / body_and_signature /
   doc_changed / decorator_changed`` 等变更类型；
3. 消失的函数与新出现的函数按「函数体 AST 指纹」匹配，识别**改名**与**搬移**；
   若方法被搬到旧类的**基类**中（子类仍可通过继承访问），不视为破坏性变更；
4. 对公开函数的签名变化做参数级破坏性判定（删参、改名、新增必填参数、
   参数种类变化、默认值移除）；
5. 把函数、函数版本、变更事件、破坏性变更写入 ``evotrace.db``。
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Optional

from .cst_parser import parse_module
from .models import ClassInfo, FileChangeRecord, FunctionInfo, ModuleInfo, SignatureDelta


@dataclass
class ActiveFunction:
    function_id: int
    info: FunctionInfo


@dataclass
class TrackerStats:
    mainline_commits: int = 0
    files_processed: int = 0
    files_skipped_parse_error: int = 0
    blobs_parsed: int = 0
    parse_errors: int = 0
    py2_shim_used: int = 0
    functions_born: int = 0
    functions_died: int = 0
    functions_moved: int = 0
    functions_renamed: int = 0
    inherited_moves: int = 0
    versions_recorded: int = 0
    changes_recorded: int = 0
    breaking_events: int = 0


@dataclass
class _AddedItem:
    path: str
    info: FunctionInfo
    handled: bool = False


@dataclass
class _RemovedItem:
    path: str
    info: FunctionInfo
    active: Optional[ActiveFunction]
    moved: bool = False


ParamKey = tuple[str, str, bool, Optional[str]]


def _param_keys(f: FunctionInfo) -> list[ParamKey]:
    return [(p.name, p.kind, p.has_default, p.annotation) for p in f.params]


def effective_params(f: FunctionInfo) -> list:
    """对外暴露的有效参数（普通方法与类方法去掉 self / cls）。"""
    params = f.params
    if f.kind in ("method", "classmethod") and params and params[0].name in ("self", "cls"):
        return params[1:]
    return params


def analyze_signature_change(old: FunctionInfo, new: FunctionInfo) -> SignatureDelta:
    """比较两个版本的参数表，给出参数级变更事件及是否破坏兼容性。"""
    delta = SignatureDelta()
    op = effective_params(old)
    np_ = effective_params(new)
    old_names = [p.name for p in op]
    new_names = [p.name for p in np_]
    old_by = {p.name: p for p in op}
    new_by = {p.name: p for p in np_}

    def add_param(p) -> None:
        delta.params_added += 1
        if p.kind in ("var_positional", "var_keyword"):
            delta.events.append((f"{p.kind}_added", p.name, False))
        elif p.has_default:
            delta.events.append(("optional_param_added", p.name, False))
        else:
            delta.events.append(("required_param_added", p.name, True))

    def remove_param(p) -> None:
        delta.params_removed += 1
        delta.events.append(("param_removed", p.name, True))

    sm = difflib.SequenceMatcher(None, old_names, new_names, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for name in old_names[i1:i2]:
                p, q = old_by[name], new_by[name]
                if p.kind != q.kind:
                    delta.kind_changed += 1
                    delta.events.append(("param_kind_changed", f"{name}: {p.kind} -> {q.kind}", True))
                if p.has_default and not q.has_default and q.kind not in ("var_positional", "var_keyword"):
                    delta.defaults_removed += 1
                    delta.events.append(("default_removed", name, True))
        elif tag == "delete":
            for p in op[i1:i2]:
                remove_param(p)
        elif tag == "insert":
            for p in np_[j1:j2]:
                add_param(p)
        elif tag == "replace":
            a, b = op[i1:i2], np_[j1:j2]
            common = min(len(a), len(b))
            for k in range(common):
                # 同一位置上的参数被改名：视为破坏性变更
                delta.params_removed += 1
                delta.params_added += 1
                delta.events.append(("param_renamed", f"{a[k].name} -> {b[k].name}", True))
            for p in a[common:]:
                remove_param(p)
            for p in b[common:]:
                add_param(p)
    if old.returns != new.returns:
        delta.events.append(("return_annotation_changed", f"{old.returns} -> {new.returns}", False))
    delta.breaking = any(b for _, _, b in delta.events)
    return delta


class EvolutionTracker:
    def __init__(self, miner, db, package: str = "flask") -> None:
        self.miner = miner
        self.db = db
        self.package = package
        self.state: dict[str, dict[str, ActiveFunction]] = {}
        self.class_state: dict[str, dict[str, ClassInfo]] = {}
        self.imports_state: dict[str, dict[str, tuple[str, str]]] = {}
        self.parse_cache: dict[tuple[str, str], ModuleInfo] = {}
        self.stats = TrackerStats()
        self.error_examples: list[dict] = []
        self.shim_examples: list[dict] = []
        self.commit_index: dict[str, tuple[int, str]] = {
            row["sha"]: (row["id"], row["authored_at"][:10])
            for row in db.query("SELECT id, sha, authored_at FROM commits")
        }

    # -- 解析缓存 --------------------------------------------------------------
    def _parse(self, blob_sha: str, path: str) -> ModuleInfo:
        key = (blob_sha, path)
        mi = self.parse_cache.get(key)
        if mi is None:
            src = self.miner.read_blob(blob_sha)
            mi = parse_module(src, path)
            self.parse_cache[key] = mi
            self.stats.blobs_parsed += 1
            if mi.parse_error:
                self.stats.parse_errors += 1
                if len(self.error_examples) < 30:
                    self.error_examples.append({"path": path, "blob": blob_sha, "error": mi.parse_error[:300]})
            elif mi.py2_shim:
                self.stats.py2_shim_used += 1
                if len(self.shim_examples) < 30:
                    self.shim_examples.append({"path": path, "blob": blob_sha})
        return mi

    # -- 继承关系 --------------------------------------------------------------
    def _module_to_path(self, module_name: str) -> Optional[str]:
        """把点分模块名映射到当前类注册表中的规范源文件路径。"""
        rel = module_name.replace(".", "/")
        for cand in (f"{rel}.py", f"{rel}/__init__.py"):
            if cand in self.class_state:
                return cand
        return None

    def _resolve_base(self, from_path: str, raw: str) -> Optional[tuple[str, str]]:
        """把类的基类表达式解析为 ``(源文件路径, 类名)``；无法解析返回 ``None``。"""
        text = raw.split("[")[0].strip()
        if not text or text in ("object", "Generic", "Protocol", "ABC"):
            return None
        imports = self.imports_state.get(from_path, {})
        module_part: Optional[str] = None
        name = text
        if "." in text:
            head, name = text.rsplit(".", 1)
            first = head.split(".")[0]
            if first in imports and imports[first][1] == "":
                module_part = imports[first][0] + head[len(first):]
            else:
                module_part = head
        elif text in imports:
            mod, orig = imports[text]
            if not orig:
                return None
            module_part, name = mod, orig
        if module_part is None:
            return (from_path, name) if name in self.class_state.get(from_path, {}) else None
        path = self._module_to_path(module_part)
        if path is None:
            return None
        return (path, name) if name in self.class_state.get(path, {}) else None

    def _is_base_of(self, base_path: str, base_name: str, cls_path: str, cls_name: str) -> bool:
        """在子版本类注册表中判断 ``base_path::base_name`` 是否为 ``cls_path::cls_name`` 的（传递）基类。"""
        if base_name not in self.class_state.get(base_path, {}):
            return False
        seen: set[tuple[str, str]] = set()
        stack: list[tuple[str, str]] = [(cls_path, cls_name)]
        while stack:
            path, name = stack.pop()
            ci = self.class_state.get(path, {}).get(name)
            if ci is None:
                continue
            for raw in ci.bases:
                resolved = self._resolve_base(path, raw)
                if resolved is not None:
                    if resolved == (base_path, base_name):
                        return True
                    if resolved not in seen:
                        seen.add(resolved)
                        stack.append(resolved)
                else:
                    # 无法解析导入时退回到「按类名匹配」的宽松启发式
                    bname = raw.split("[")[0].split(".")[-1].strip()
                    if bname == base_name:
                        return True
        return False

    def _is_inherited_relocation(self, old: FunctionInfo, new: FunctionInfo) -> bool:
        if old.class_name is None or new.class_name is None or old.name != new.name:
            return False
        if (old.path, old.class_name) == (new.path, new.class_name):
            return False
        return self._is_base_of(new.path, new.class_name, old.path, old.class_name)

    # -- 数据库写入辅助 ----------------------------------------------------------
    def _insert_version(self, conn, function_id: int, info: FunctionInfo, commit_id: int, commit_date: str,
                        blob_sha: str, change_kind: str) -> None:
        conn.execute(
            """INSERT INTO function_versions (function_id, commit_id, commit_date, blob_sha, path, qualname,
                   lineno, end_lineno, n_lines, n_sloc, cyclomatic, n_params, signature, returns,
                   has_docstring, docstring_len, is_deprecated, is_public, body_hash, change_kind)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                function_id, commit_id, commit_date, blob_sha, info.path, info.qualname,
                info.lineno, info.end_lineno, info.n_lines, info.n_sloc, info.cyclomatic,
                len(effective_params(info)), info.signature, info.returns,
                int(info.has_docstring), len(info.docstring or ""), int(info.is_deprecated),
                int(info.is_public), info.body_hash, change_kind,
            ),
        )
        self.stats.versions_recorded += 1

    def _insert_breaking(self, conn, function_id: int, commit_id: int, commit_sha: str, commit_date: str,
                         info: FunctionInfo, kind: str, detail: str) -> None:
        conn.execute(
            """INSERT INTO breaking_changes (function_id, commit_id, commit_sha, commit_date, path, qualname,
                   is_public, kind, detail) VALUES (?,?,?,?,?,?,?,?,?)""",
            (function_id, commit_id, commit_sha, commit_date, info.path, info.qualname,
             int(info.is_public), kind, detail),
        )
        self.stats.breaking_events += 1

    def _insert_change(self, conn, function_id: int, commit_id: int, change_type: str,
                       old_info: Optional[FunctionInfo], new_info: Optional[FunctionInfo],
                       old_path: Optional[str], new_path: Optional[str],
                       *, old_q: Optional[str], new_q: Optional[str],
                       sig_changed: int = 0, body_changed: int = 0, doc_changed: int = 0,
                       decorator_changed: int = 0, delta: Optional[SignatureDelta] = None,
                       cc_before: Optional[int] = None, cc_after: Optional[int] = None,
                       is_breaking: int = 0, breaking_kind: str = "", detail: str = "") -> None:
        conn.execute(
            """INSERT INTO function_changes (function_id, commit_id, change_type, old_qualname, new_qualname,
                   old_path, new_path, sig_changed, body_changed, doc_changed, decorator_changed,
                   params_added, params_removed, complexity_before, complexity_after, complexity_delta,
                   is_breaking, breaking_kind, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                function_id, commit_id, change_type, old_q, new_q, old_path, new_path,
                sig_changed, body_changed, doc_changed, decorator_changed,
                delta.params_added if delta else 0, delta.params_removed if delta else 0,
                cc_before, cc_after, (cc_after - cc_before) if (cc_before is not None and cc_after is not None) else None,
                is_breaking, breaking_kind, detail,
            ),
        )
        self.stats.changes_recorded += 1

    def _create_function(self, conn, info: FunctionInfo, commit_id: int, commit_date: str, blob_sha: str) -> int:
        cur = conn.execute(
            """INSERT INTO functions (path, qualname, name, class_name, kind, first_commit_id, born_date,
                   n_versions, is_public, is_async, first_complexity, last_complexity, max_complexity,
                   min_complexity, first_n_lines, last_n_lines, max_n_lines, ever_deprecated)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                info.path, info.qualname, info.name, info.class_name, info.kind, commit_id, commit_date,
                1, int(info.is_public), int(info.is_async), info.cyclomatic, info.cyclomatic,
                info.cyclomatic, info.cyclomatic, info.n_lines, info.n_lines, info.n_lines,
                int(info.is_deprecated),
            ),
        )
        fid = int(cur.lastrowid)
        self._insert_version(conn, fid, info, commit_id, commit_date, blob_sha, "added")
        self._insert_change(
            conn, fid, commit_id, "added", None, info, None, info.path,
            old_q=None, new_q=info.qualname, body_changed=1, cc_after=info.cyclomatic,
        )
        self.stats.functions_born += 1
        return fid

    def _update_function_aggregates(self, conn, fid: int, info: FunctionInfo, cc_before: Optional[int] = None) -> None:
        row = conn.execute(
            "SELECT n_versions, max_complexity, min_complexity, max_n_lines, ever_deprecated FROM functions WHERE id = ?",
            (fid,),
        ).fetchone()
        n_versions, max_cc, min_cc, max_lines, ever_dep = row
        conn.execute(
            """UPDATE functions SET n_versions = ?, last_complexity = ?, max_complexity = ?, min_complexity = ?,
                   last_n_lines = ?, max_n_lines = ?, ever_deprecated = ?, is_public = ?
               WHERE id = ?""",
            (
                n_versions + 1, info.cyclomatic,
                max(max_cc if max_cc is not None else info.cyclomatic, info.cyclomatic),
                min(min_cc if min_cc is not None else info.cyclomatic, info.cyclomatic),
                info.n_lines, max(max_lines or 0, info.n_lines),
                int(bool(ever_dep) or info.is_deprecated), int(info.is_public), fid,
            ),
        )

    # -- 同名函数的版本变化 --------------------------------------------------------
    def _handle_matched(self, conn, act: ActiveFunction, pf: FunctionInfo, cf: FunctionInfo,
                        commit_id: int, commit_sha: str, commit_date: str, blob_sha: str) -> None:
        sig_changed = (_param_keys(pf) != _param_keys(cf)) or (pf.returns != cf.returns) or (pf.kind != cf.kind)
        body_changed = pf.body_hash != cf.body_hash
        doc_changed = pf.docstring != cf.docstring
        decor_changed = (pf.decorators != cf.decorators) or (pf.kind != cf.kind)
        if not (sig_changed or body_changed or doc_changed or decor_changed):
            return
        if body_changed and sig_changed:
            primary = "body_and_signature"
        elif sig_changed:
            primary = "signature_changed"
        elif body_changed:
            primary = "body_changed"
        elif decor_changed:
            primary = "decorator_changed"
        else:
            primary = "doc_changed"

        delta = analyze_signature_change(pf, cf) if sig_changed else SignatureDelta()
        public = pf.is_public or cf.is_public
        breaking_events = delta.breaking_events() if (sig_changed and public) else []
        is_breaking = int(bool(breaking_events))
        kinds = ",".join(k for k, _ in breaking_events)
        detail = "; ".join(f"{k}: {d}" for k, d in breaking_events)

        self._insert_version(conn, act.function_id, cf, commit_id, commit_date, blob_sha, primary)
        self._update_function_aggregates(conn, act.function_id, cf)
        self._insert_change(
            conn, act.function_id, commit_id, primary, pf, cf, pf.path, cf.path,
            old_q=pf.qualname, new_q=cf.qualname,
            sig_changed=int(sig_changed), body_changed=int(body_changed),
            doc_changed=int(doc_changed), decorator_changed=int(decor_changed),
            delta=delta, cc_before=pf.cyclomatic, cc_after=cf.cyclomatic,
            is_breaking=is_breaking, breaking_kind=kinds, detail=detail,
        )
        for kind, det in breaking_events:
            self._insert_breaking(conn, act.function_id, commit_id, commit_sha, commit_date, cf, kind, det)

    # -- 函数消失 / 改名 / 搬移 / 死亡 ---------------------------------------------
    def _handle_move(self, conn, r: _RemovedItem, a: _AddedItem, commit_id: int, commit_sha: str,
                     commit_date: str, blob_sha: str) -> ActiveFunction:
        old, new = r.info, a.info
        assert r.active is not None
        fid = r.active.function_id
        same_name = old.name == new.name
        same_place = (r.path == a.path and old.class_name == new.class_name)
        inherited = self._is_inherited_relocation(old, new)
        if same_place and not same_name:
            change_type = "renamed"
            self.stats.functions_renamed += 1
        elif inherited:
            change_type = "moved_to_base"
            self.stats.functions_moved += 1
            self.stats.inherited_moves += 1
        else:
            change_type = "moved"
            self.stats.functions_moved += 1
        base_detail = f"{old.path}::{old.qualname} -> {new.path}::{new.qualname}"
        detail = base_detail

        sig_changed = (
            (_param_keys(old) != _param_keys(new)) or (old.returns != new.returns) or (old.kind != new.kind)
        )
        body_changed = old.body_hash != new.body_hash
        doc_changed = old.docstring != new.docstring
        decor_changed = (old.decorators != new.decorators) or (old.kind != new.kind)
        delta = analyze_signature_change(old, new) if sig_changed else SignatureDelta()
        param_breaking = delta.breaking_events()

        events: list[tuple[str, str]] = []
        if old.is_public:
            if inherited:
                # 方法搬到旧类的基类：子类通过继承仍可访问，搬移本身不算破坏性变更；
                # 但若同时改动了参数表，参数级的破坏性变更仍然生效。
                detail += " (relocated to base class; still reachable via inheritance)"
                events = [(k, d) for k, d in param_breaking]
            else:
                events = [(change_type, base_detail)] + [(k, d) for k, d in param_breaking]
        if param_breaking:
            detail += "; " + "; ".join(f"{k}: {d}" for k, d in param_breaking)
        is_breaking = int(bool(events))
        breaking_kind = ",".join(k for k, _ in events)

        conn.execute(
            """UPDATE functions SET path = ?, qualname = ?, name = ?, class_name = ?, kind = ? WHERE id = ?""",
            (new.path, new.qualname, new.name, new.class_name, new.kind, fid),
        )
        self._insert_version(conn, fid, new, commit_id, commit_date, blob_sha, change_type)
        self._update_function_aggregates(conn, fid, new)
        self._insert_change(
            conn, fid, commit_id, change_type, old, new, old.path, new.path,
            old_q=old.qualname, new_q=new.qualname, sig_changed=int(sig_changed),
            body_changed=int(body_changed), doc_changed=int(doc_changed),
            decorator_changed=int(decor_changed), delta=delta,
            cc_before=old.cyclomatic, cc_after=new.cyclomatic,
            is_breaking=is_breaking, breaking_kind=breaking_kind, detail=detail,
        )
        for kind, det in events:
            self._insert_breaking(conn, fid, commit_id, commit_sha, commit_date, old, kind, det)
        return ActiveFunction(fid, new)

    def _handle_removed(self, conn, r: _RemovedItem, commit_id: int, commit_sha: str, commit_date: str) -> None:
        if r.active is None:
            return
        old = r.info
        fid = r.active.function_id
        conn.execute(
            "UPDATE functions SET died_commit_id = ?, died_date = ?, death_kind = 'removed' WHERE id = ?",
            (commit_id, commit_date, fid),
        )
        self._insert_change(
            conn, fid, commit_id, "removed", old, None, old.path, None,
            old_q=old.qualname, new_q=None, cc_before=old.cyclomatic,
            is_breaking=int(old.is_public), breaking_kind="removed" if old.is_public else "",
            detail=f"public API removed: {old.name}{old.signature}" if old.is_public else "",
        )
        if old.is_public:
            self._insert_breaking(
                conn, fid, commit_id, commit_sha, commit_date, old, "removed",
                f"public API removed: {old.name}{old.signature}",
            )
        self.stats.functions_died += 1

    # -- 提交处理 ----------------------------------------------------------------
    def _process_commit(self, conn, commit_id: int, commit_sha: str, commit_date: str,
                        changes: list[FileChangeRecord]) -> None:
        # 先把同一规范路径上的 A/D 对合并：例如仓库从 flask/ 迁移到 src/flask/ 布局时，
        # git 看到的是 flask/app.py 被删除、src/flask/app.py 被新增，但两者规范路径相同，
        # 语义上只是「同一个文件」，不应被误判为函数整体搬移。
        merged: dict[str, dict[str, str]] = {}
        order: list[str] = []
        for ch in changes:
            path = ch.canonical_path
            if path not in merged:
                merged[path] = {"old_blob": "", "new_blob": ""}
                order.append(path)
            if ch.old_blob:
                merged[path]["old_blob"] = ch.old_blob
            if ch.new_blob:
                merged[path]["new_blob"] = ch.new_blob

        contexts: list[tuple[str, str, Optional[ModuleInfo], Optional[ModuleInfo]]] = []
        # 先解析全部改动文件并刷新类注册表（供继承判定使用）
        for path in order:
            old_blob, new_blob = merged[path]["old_blob"], merged[path]["new_blob"]
            parent_mod = self._parse(old_blob, path) if old_blob else None
            child_mod = self._parse(new_blob, path) if new_blob else None
            self.stats.files_processed += 1
            if (parent_mod is not None and parent_mod.parse_error) or (child_mod is not None and child_mod.parse_error):
                self.stats.files_skipped_parse_error += 1
                continue
            if child_mod is not None:
                self.class_state[path] = {c.name: c for c in child_mod.classes}
                self.imports_state[path] = child_mod.imports
            else:
                self.class_state.pop(path, None)
                self.imports_state.pop(path, None)
            contexts.append((path, new_blob, parent_mod, child_mod))

        pending: dict[str, dict[str, ActiveFunction]] = {}
        removed_pool: list[_RemovedItem] = []
        added_pool: list[_AddedItem] = []
        deleted_paths: list[str] = []

        for path, new_blob, parent_mod, child_mod in contexts:
            p_funcs = parent_mod.function_map() if parent_mod is not None else {}
            c_funcs = child_mod.function_map() if child_mod is not None else {}
            active_parent = self.state.get(path, {})
            new_active: dict[str, ActiveFunction] = {}
            if child_mod is None:
                deleted_paths.append(path)
            for q, cf in c_funcs.items():
                if q in p_funcs:
                    pf = p_funcs[q]
                    act = active_parent.get(q)
                    if act is None:
                        # 状态缺失（理论上不应发生）：以新增处理，保证数据自洽
                        fid = self._create_function(conn, cf, commit_id, commit_date, new_blob)
                    else:
                        self._handle_matched(conn, act, pf, cf, commit_id, commit_sha, commit_date, new_blob)
                        fid = act.function_id
                    new_active[q] = ActiveFunction(fid, cf)
                else:
                    added_pool.append(_AddedItem(path, cf))
            for q, pf in p_funcs.items():
                if q not in c_funcs:
                    removed_pool.append(_RemovedItem(path, pf, active_parent.get(q)))
            pending[path] = new_active

        # 在同一个提交内做「函数体指纹」相似度匹配，识别改名/搬移
        for r in removed_pool:
            if r.active is None or r.info.body_trivial:
                continue
            best: Optional[_AddedItem] = None
            best_score = -1
            for a in added_pool:
                if a.handled or a.info.body_trivial or a.info.body_hash != r.info.body_hash:
                    continue
                score = 0
                if a.info.name == r.info.name:
                    score += 4
                if a.info.class_name == r.info.class_name:
                    score += 2
                if a.path == r.path:
                    score += 1
                if score > best_score:
                    best, best_score = a, score
            if best is not None:
                best.handled = True
                r.moved = True
                act = self._handle_move(conn, r, best, commit_id, commit_sha, commit_date, best_blob(best, contexts))
                pending.setdefault(best.path, {})[best.info.qualname] = act

        # 第二遍：函数体同时被修改的「方法上移到基类」。例如 Flask 3.0 把 Flask 的方法
        # 拆分到新建的 sansio 基类 App 并顺带改写实现——新旧函数体指纹不同，但旧类的
        # 子类仍通过继承暴露同名方法。判据：同名的类方法出现在旧类的基类中。
        for r in removed_pool:
            if r.moved or r.active is None or r.info.class_name is None:
                continue
            for a in added_pool:
                if a.handled or a.info.class_name is None or a.info.name != r.info.name:
                    continue
                if self._is_inherited_relocation(r.info, a.info):
                    a.handled = True
                    r.moved = True
                    act = self._handle_move(conn, r, a, commit_id, commit_sha, commit_date, best_blob(a, contexts))
                    pending.setdefault(a.path, {})[a.info.qualname] = act
                    break

        for r in removed_pool:
            if r.moved:
                continue
            self._handle_removed(conn, r, commit_id, commit_sha, commit_date)

        for a in added_pool:
            if a.handled:
                continue
            new_blob = best_blob(a, contexts)
            fid = self._create_function(conn, a.info, commit_id, commit_date, new_blob)
            pending.setdefault(a.path, {})[a.info.qualname] = ActiveFunction(fid, a.info)

        for path in deleted_paths:
            self.state.pop(path, None)
            pending.pop(path, None)
        for path, active in pending.items():
            self.state[path] = active

    def run(self) -> TrackerStats:
        with self.db.transaction() as conn:
            for sha, _parent_sha, changes in self.miner.iter_mainline_file_changes(self.package):
                if not changes or sha not in self.commit_index:
                    continue
                commit_id, commit_date = self.commit_index[sha]
                self._process_commit(conn, commit_id, sha, commit_date, changes)
                self.stats.mainline_commits += 1
        return self.stats


def best_blob(item: _AddedItem, contexts) -> str:
    for path, new_blob, _p, child in contexts:
        if path == item.path and child is not None:
            return new_blob
    return ""
