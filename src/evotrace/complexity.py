"""基于标准库 ``ast`` 的函数级度量：圈复杂度、返回/抛出/调用计数。

圈复杂度（McCabe, 1976）采用如下可复现的计数口径::

    CC = 1 + #if + #for + #async for + #while + #if-exp
           + #except + #assert + #match-case(非通配)
           + Σ(BoolOp 额外操作数) + #lambda
           + 每个推导式的 for 子句及其 if 过滤

嵌套函数与嵌套类各自独立计算，不把其判定点计入外层函数。
"""
from __future__ import annotations

import ast
from dataclasses import dataclass


@dataclass
class AstMetrics:
    cyclomatic: int = 1
    n_returns: int = 0
    n_raises: int = 0
    n_calls: int = 0
    n_sloc: int = 0


class _FuncMetrics(ast.NodeVisitor):
    """在单个函数体内计数，遇到嵌套函数/类定义时停止下钻。"""

    def __init__(self) -> None:
        self.cc = 1
        self.returns = 0
        self.raises = 0
        self.calls = 0

    # -- 判定点 ------------------------------------------------------------
    def visit_If(self, node: ast.If) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.cc += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self.cc += 1 + len(node.ifs)
        self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.cc += 1
        self.generic_visit(node)

    def visit_match_case(self, node: ast.match_case) -> None:  # type: ignore[attr-defined]
        pattern = node.pattern
        is_wildcard = isinstance(pattern, ast.MatchAs) and pattern.name is None and pattern.pattern is None
        if node.guard is not None or not is_wildcard:
            self.cc += 1
        self.generic_visit(node)

    # -- 其他计数 ----------------------------------------------------------
    def visit_Return(self, node: ast.Return) -> None:
        self.returns += 1
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self.raises += 1
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        self.calls += 1
        self.generic_visit(node)

    # -- 不下钻的作用域边界 -------------------------------------------------
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # 嵌套函数
        return

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        return

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        return


def _function_metrics(node: ast.FunctionDef | ast.AsyncFunctionDef, lines: list[str]) -> AstMetrics:
    m = _FuncMetrics()
    for stmt in node.body:
        m.visit(stmt)
    end = getattr(node, "end_lineno", None) or node.lineno
    sloc = 0
    for line in lines[node.lineno - 1:end]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            sloc += 1
    return AstMetrics(m.cc, m.returns, m.raises, m.calls, sloc)


def analyze_ast_metrics(source: str) -> dict[tuple[str, int], AstMetrics]:
    """返回 ``{(qualname, lineno): AstMetrics}``。

    仅包含模块顶层函数、类方法（以及它们内部嵌套的函数，后者的 qualname
    以 ``父函数.子函数`` 形式出现，由调用方决定是否使用）。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    lines = source.splitlines()
    out: dict[tuple[str, int], AstMetrics] = {}

    def walk(body: list[ast.stmt], scope: list[str]) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = ".".join(scope + [node.name])
                out[(qual, node.lineno)] = _function_metrics(node, lines)
                walk(node.body, scope + [node.name])
            elif isinstance(node, ast.ClassDef):
                walk(node.body, scope + [node.name])
            else:
                # if/try/with 块内出现的函数定义（较罕见），继续下钻
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        walk([child], scope)  # type: ignore[arg-type]

    walk(tree.body, [])
    return out


def cyclomatic_of(source: str, qualname: str, lineno: int | None = None) -> int:
    """便捷函数：取单个函数的圈复杂度。"""
    metrics = analyze_ast_metrics(source)
    if lineno is not None and (qualname, lineno) in metrics:
        return metrics[(qualname, lineno)].cyclomatic
    for (q, _ln), m in metrics.items():
        if q == qualname:
            return m.cyclomatic
    return 1
