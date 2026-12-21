"""基于 ``libcst`` 的 Python 源码结构化解析器。

职责：从一个 Python 源文件（字符串）中提取模块级信息、类信息以及
顶层函数 / 类方法的签名、参数、装饰器、文档字符串、弃用标记等；
同时调用 :mod:`evotrace.complexity`（标准库 ``ast``）补充圈复杂度等度量。

设计要点
--------
* libcst 提供**保真语法树（CST）**，适合稳定地抽取签名、参数、装饰器；
* 标准库 ast 更快，用于计算圈复杂度、调用数等数值度量；
* 早期 Flask（0.7/0.9）含 Python 2 的 ``raise a, b, c`` 语法，libcst 只支持
  Python 3 语法，解析失败时用最小的语法垫片把这类语句改写为 Python 3 形式
  再解析（只在必要时触发，并在 ``ModuleInfo.py2_shim`` 中记录）。
"""
from __future__ import annotations

import ast
import hashlib
import re
import textwrap
from typing import Optional

import libcst as cst
from libcst.metadata import MetadataWrapper, PositionProvider

from .complexity import AstMetrics, analyze_ast_metrics
from .models import ClassInfo, FunctionInfo, ModuleInfo, ParamInfo

# Python 2 -> Python 3 的最小语法垫片（仅在直接解析失败时启用）
_PY2_RAISE_RE = re.compile(
    r"^(?P<indent>[ \t]*)raise[ \t]+[^,\n]+?[ \t]*,[ \t]*(?P<expr>[^,\n]+?)(?:[ \t]*,[ \t]*(?P<tb>[^\n]+?))?[ \t]*(?:#[^\n]*)?$",
    re.MULTILINE,
)
_PY2_EXCEPT_RE = re.compile(
    r"^(?P<indent>[ \t]*)except[ \t]+(?P<exc>[A-Za-z_][\w.]*)[ \t]*,[ \t]*(?P<name>[A-Za-z_]\w*)[ \t]*:",
    re.MULTILINE,
)
_PY2_PRINT_RE = re.compile(
    r"^(?P<indent>[ \t]*)print[ \t]+(?!>>)(?P<expr>[^\n#]+?)[ \t]*(?P<comment>#[^\n]*)?$",
    re.MULTILINE,
)


def _has_top_level_comma(text: str) -> bool:
    """判断一行代码在括号深度为 0 处是否存在逗号（Python 2 raise E, v 的特征）。"""
    stripped = re.sub(r"'[^']*'|\"[^\"]*\"", "", text)
    depth = 0
    for ch in stripped:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return False
        elif ch == "," and depth == 0:
            return True
    return False


def preprocess_py2(source: str) -> str:
    """把少量 Python 2 专有语法改写成等价的 Python 3 语法，便于 CST 解析。"""
    source = _PY2_EXCEPT_RE.sub(r"\g<indent>except \g<exc> as \g<name>:", source)

    def _raise(m: re.Match) -> str:
        # 只改写「顶层存在逗号」的整行（raise E, v[, tb]）；括号内带逗号的
        # Python 3 调用（raise Error(a, b)）与跨行 raise 语句都不改动
        if not _has_top_level_comma(m.group(0)):
            return m.group(0)
        return f"{m.group('indent')}raise {m.group('expr').strip()}"

    source = _PY2_RAISE_RE.sub(_raise, source)

    def _print(m: re.Match) -> str:
        comment = m.group("comment") or ""
        return f"{m.group('indent')}print({m.group('expr').strip()}){comment}"

    source = _PY2_PRINT_RE.sub(_print, source)
    return source


def _norm(text: str) -> str:
    return " ".join(text.split())


def _is_trivial_stmts(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return True
    for s in stmts:
        if isinstance(s, ast.Pass):
            continue
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis:
            continue
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
            continue
        return False
    return True


def _body_fingerprint(module: cst.Module, body: cst.BaseSuite, docstring: str) -> tuple[str, int, bool]:
    """函数体结构指纹：忽略格式、注释与文档字符串的 AST 规范化摘要。

    返回 ``(sha1, 语句数, 是否为平凡函数体)``；平凡函数体（仅 pass/.../文档串）
    不参与改名与搬移的相似度匹配，避免把空壳方法相互误配。
    """
    code = module.code_for_node(body)
    dedented = textwrap.dedent(code)
    try:
        tree = ast.parse(dedented.strip("\n"))
        stmts = tree.body
        if docstring and stmts:
            first = stmts[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                stmts = stmts[1:]
        dumped = "|".join(ast.dump(s, include_attributes=False) for s in stmts)
        return hashlib.sha1(dumped.encode("utf-8")).hexdigest(), len(stmts), _is_trivial_stmts(stmts)
    except SyntaxError:
        dumped = dedented
        return hashlib.sha1(dumped.encode("utf-8")).hexdigest(), 0, True


def _extract_params(params: cst.Parameters, module: cst.Module) -> list[ParamInfo]:
    result: list[ParamInfo] = []

    def ann_of(p: cst.Param) -> Optional[str]:
        if isinstance(p.annotation, cst.Annotation):
            return _norm(module.code_for_node(p.annotation.annotation))
        return None

    def has_default(p: cst.Param) -> bool:
        return p.default is not None and not isinstance(p.default, cst.MaybeSentinel)

    for p in params.posonly_params:
        result.append(ParamInfo(p.name.value, "positional_only", has_default(p), ann_of(p)))
    for p in params.params:
        result.append(ParamInfo(p.name.value, "positional_or_keyword", has_default(p), ann_of(p)))
    star = params.star_arg
    if isinstance(star, cst.Param):
        result.append(ParamInfo(star.name.value, "var_positional", False, ann_of(star)))
    for p in params.kwonly_params:
        result.append(ParamInfo(p.name.value, "keyword_only", has_default(p), ann_of(p)))
    kw = params.star_kwarg
    if isinstance(kw, cst.Param):
        result.append(ParamInfo(kw.name.value, "var_keyword", False, ann_of(kw)))
    return result


def render_signature(params: list[ParamInfo], module: cst.Module, node: cst.FunctionDef) -> str:
    """生成人类可读的签名文本，如 ``(self, rule, endpoint=None, *, methods=None) -> str``。"""
    cst_params = node.params

    def default_of(p: cst.Param) -> Optional[str]:
        if p.default is not None and not isinstance(p.default, cst.MaybeSentinel):
            return _norm(module.code_for_node(p.default))
        return None

    defs: dict[str, tuple[bool, Optional[str], Optional[str]]] = {}
    for p in list(cst_params.posonly_params) + list(cst_params.params) + list(cst_params.kwonly_params):
        defs[p.name.value] = (p.default is not None and not isinstance(p.default, cst.MaybeSentinel), default_of(p), None)
    if isinstance(cst_params.star_kwarg, cst.Param):
        p = cst_params.star_kwarg
        defs[p.name.value] = (False, None, None)

    parts: list[str] = []
    for p in params:
        if p.kind == "var_positional":
            text = f"*{p.name}"
        elif p.kind == "var_keyword":
            text = f"**{p.name}"
        else:
            text = p.name
            if p.annotation:
                text += f": {p.annotation}"
            default = defs.get(p.name, (False, None, None))[1]
            if default is not None:
                text += f"={default}"
        parts.append(text)
        if p.kind == "positional_only":
            # 仅当它是最后一个仅位置参数时插入 "/"
            idx = params.index(p)
            nxt = params[idx + 1] if idx + 1 < len(params) else None
            if nxt is None or nxt.kind != "positional_only":
                parts.append("/")
        if p.kind == "positional_or_keyword" or p.kind == "positional_only":
            idx = params.index(p)
            nxt = params[idx + 1] if idx + 1 < len(params) else None
            if (nxt is None or nxt.kind == "keyword_only") and any(q.kind == "keyword_only" for q in params):
                if "*" not in parts:
                    parts.append("*")
    sig = "(" + ", ".join(parts) + ")"
    if node.returns is not None:
        sig += " -> " + _norm(module.code_for_node(node.returns.annotation))
    return sig


def _is_dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _public_name(name: str) -> bool:
    return (not name.startswith("_")) or _is_dunder(name)


def _module_is_public(path: str) -> bool:
    stem = path.rsplit("/", 1)[-1].removesuffix(".py")
    if stem == "__init__":
        return True
    if stem == "__main__":
        return False
    return not stem.startswith("_")


def _docstring_of(tree: ast.Module) -> str:
    return ast.get_docstring(tree) or ""


def _resolve_import_module(module_name: str, current_path: str) -> str:
    """把 (可能是相对的) 导入模块名解析为规范化的点分模块名。"""
    dots = len(module_name) - len(module_name.lstrip("."))
    rest = module_name[dots:]
    if dots == 0:
        return rest
    # 当前模块所在包：flask/json/__init__.py 的包为 flask.json；flask/app.py 的包为 flask
    pkg_parts = current_path.removesuffix(".py").split("/")
    if pkg_parts[-1] == "__init__":
        pkg_parts = pkg_parts[:-1]
    else:
        pkg_parts = pkg_parts[:-1]
    base = pkg_parts[: len(pkg_parts) - (dots - 1)] if dots > 1 else pkg_parts
    parts = base + (rest.split(".") if rest else [])
    return ".".join(p for p in parts if p)


class _Collector(cst.CSTVisitor):
    def __init__(self, module: cst.Module, positions: dict, path: str, ast_metrics: dict[tuple[str, int], AstMetrics], tree: ast.Module):
        self.module = module
        self.positions = positions
        self.path = path
        self.ast_metrics = ast_metrics
        self.tree = tree
        self.module_public = _module_is_public(path)
        self.functions: list[FunctionInfo] = []
        self.classes: list[ClassInfo] = []
        self.imports: dict[str, tuple[str, str]] = {}
        self._seen_qualnames: dict[str, int] = {}
        self._all_names: list[str] = []

    # -- imports -----------------------------------------------------------
    def visit_Import(self, node: cst.Import) -> None:
        for alias in node.names:
            mod = _norm(self.module.code_for_node(alias.name))
            local = alias.asname.name.value if alias.asname else mod.split(".")[0]
            self.imports[local] = (mod, "")

    def visit_ImportFrom(self, node: cst.ImportFrom) -> None:
        if isinstance(node.names, cst.ImportStar):
            return
        mod_raw = self.module.code_for_node(node.module) if node.module is not None else ""
        dots = "." * len(node.relative)
        resolved = _resolve_import_module(dots + mod_raw.strip(), self.path)
        for alias in node.names:
            orig = self.module.code_for_node(alias.name)
            local = alias.asname.name.value if alias.asname else orig
            self.imports[local] = (resolved, orig)

    # -- module top level ----------------------------------------------------
    def visit_Module(self, node: cst.Module) -> None:
        for stmt in node.body:
            if isinstance(stmt, cst.SimpleStatementLine):
                for small in stmt.body:
                    if isinstance(small, cst.Assign):
                        for tgt in small.targets:
                            if isinstance(tgt.target, cst.Name) and tgt.target.value == "__all__":
                                try:
                                    value = ast.literal_eval(ast.unparse(ast.parse(self.module.code_for_node(small)).body[0].value))  # type: ignore[attr-defined]
                                    if isinstance(value, (list, tuple)):
                                        self._all_names = [str(v) for v in value]
                                except Exception:
                                    pass

    # -- functions / classes ---------------------------------------------------
    def _record_function(self, node: cst.FunctionDef, class_name: Optional[str], class_public: bool) -> None:
        base_qual = f"{class_name}.{node.name.value}" if class_name else node.name.value
        count = self._seen_qualnames.get(base_qual, 0) + 1
        self._seen_qualnames[base_qual] = count
        qualname = base_qual if count == 1 else f"{base_qual}#{count}"

        pos = self.positions[node]
        lineno, end_lineno = pos.start.line, pos.end.line
        decorators = [_norm(self.module.code_for_node(d.decorator)) for d in node.decorators]
        name = node.name.value
        if class_name is None:
            kind = "function"
        elif "staticmethod" in decorators:
            kind = "staticmethod"
        elif "classmethod" in decorators:
            kind = "classmethod"
        else:
            kind = "method"
        params = _extract_params(node.params, self.module)
        returns = _norm(self.module.code_for_node(node.returns.annotation)) if node.returns is not None else None
        docstring = node.get_docstring() or ""
        body_code = self.module.code_for_node(node.body)
        is_deprecated = ("deprecated" in docstring.lower()) or bool(re.search(r"\bDeprecationWarning\b", body_code))
        body_hash, body_stmts, body_trivial = _body_fingerprint(self.module, node.body, docstring)
        m = self.ast_metrics.get((base_qual, lineno))
        if m is None:
            m = AstMetrics()
        if self.module_public and (class_public if class_name is not None else True) and _public_name(name):
            is_public = True
        else:
            is_public = False
        self.functions.append(
            FunctionInfo(
                path=self.path,
                qualname=qualname,
                name=name,
                class_name=class_name,
                kind=kind,
                lineno=lineno,
                end_lineno=end_lineno,
                n_lines=end_lineno - lineno + 1,
                n_sloc=m.n_sloc,
                params=params,
                returns=returns,
                decorators=decorators,
                is_async=node.asynchronous is not None,
                is_public=is_public,
                docstring=docstring,
                has_docstring=bool(docstring),
                cyclomatic=m.cyclomatic,
                n_returns=m.n_returns,
                n_raises=m.n_raises,
                n_calls=m.n_calls,
                body_hash=body_hash,
                signature=render_signature(params, self.module, node),
                body_stmts=body_stmts,
                body_trivial=body_trivial,
                is_deprecated=is_deprecated,
            )
        )

    def _handle_class(self, node: cst.ClassDef) -> None:
        pos = self.positions[node]
        bases = [_norm(self.module.code_for_node(b.value)) for b in node.bases]
        decorators = [_norm(self.module.code_for_node(d.decorator)) for d in node.decorators]
        is_public = self.module_public and _public_name(node.name.value)
        self.classes.append(
            ClassInfo(
                path=self.path,
                name=node.name.value,
                lineno=pos.start.line,
                bases=bases,
                decorators=decorators,
                is_public=is_public,
                has_docstring=bool(node.get_docstring()),
            )
        )
        for stmt in node.body.body:
            if isinstance(stmt, cst.FunctionDef):
                # 类内嵌套类中的方法不纳入
                if any(isinstance(s, cst.ClassDef) for s in stmt.decorators):
                    continue
                self._record_function(stmt, node.name.value, is_public)

    # 只处理模块顶层的类/函数（嵌套函数不单独建档）
    def visit_FunctionDef(self, node: cst.FunctionDef) -> bool:
        self._record_function(node, None, True)
        return False  # 不进入函数体

    def visit_ClassDef(self, node: cst.ClassDef) -> bool:
        self._handle_class(node)
        return False  # 方法由 _handle_class 直接提取，不进入类体继续遍历

    @property
    def all_names(self) -> list[str]:
        return self._all_names


def _line_stats(source: str) -> tuple[int, int, int, int]:
    lines = source.splitlines()
    loc = len(lines)
    blank = sum(1 for ln in lines if not ln.strip())
    comment = sum(1 for ln in lines if ln.strip().startswith("#"))
    sloc = loc - blank - comment
    return loc, sloc, blank, comment


def parse_module(source: str, path: str) -> ModuleInfo:
    """解析一份 Python 源码，失败时返回带 ``parse_error`` 的空 ``ModuleInfo``。"""
    # 统一换行符：Windows 仓库中可能存在 CRLF，CR 会干扰 ast.parse 与正文指纹
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    loc, sloc, blank, comment = _line_stats(source)
    module: Optional[cst.Module] = None
    tree: Optional[ast.Module] = None
    py2_shim = False
    parse_error: Optional[str] = None
    used_source = source
    try:
        module = cst.parse_module(source)
        tree = ast.parse(source)
    except Exception as exc:  # libcst.ParserSyntaxError / ast.SyntaxError
        shimmed = preprocess_py2(source)
        if shimmed != source:
            try:
                module = cst.parse_module(shimmed)
                tree = ast.parse(shimmed)
                py2_shim = True
                used_source = shimmed
            except Exception as exc2:
                parse_error = f"{type(exc).__name__}: {exc2}"
        else:
            parse_error = f"{type(exc).__name__}: {exc}"
    if module is None or tree is None:
        return ModuleInfo(path=path, loc=loc, sloc=sloc, blank=blank, comment=comment, parse_error=parse_error)

    ast_metrics = analyze_ast_metrics(used_source)
    wrapper = MetadataWrapper(module, unsafe_skip_copy=True)
    positions = wrapper.resolve(PositionProvider)
    collector = _Collector(module, positions, path, ast_metrics, tree)
    module.visit(collector)
    docstring = _docstring_of(tree)
    all_names = collector.all_names
    return ModuleInfo(
        path=path,
        loc=loc,
        sloc=sloc,
        blank=blank,
        comment=comment,
        docstring=docstring,
        functions=collector.functions,
        classes=collector.classes,
        all_names=all_names,
        imports=collector.imports,
        parse_error=None,
        py2_shim=py2_shim,
    )
