import textwrap

from evotrace.complexity import analyze_ast_metrics, cyclomatic_of


def test_basic_cyclomatic_counts():
    src = textwrap.dedent('''
        def simple():
            return 1

        def branches(a, b):
            if a and b or a:
                return 1
            elif a:
                return 2
            else:
                return 3

        def loops(xs):
            total = 0
            for x in xs:
                while x > 0:
                    x -= 1
                total += 1
            return total

        def comp(xs):
            return [x for x in xs if x > 0]

        def tryer():
            try:
                risky()
            except ValueError:
                raise
            finally:
                pass

        def ternary(a):
            return 1 if a else 0
    ''').strip()
    m = analyze_ast_metrics(src)
    cc = {q: v.cyclomatic for (q, _ln), v in m.items()}
    assert cc["simple"] == 1
    # 1 + if + elif + BoolOp(and) + BoolOp(or)
    assert cc["branches"] == 5
    # 1 + for + while
    assert cc["loops"] == 3
    # 1 + comprehension for + if filter
    assert cc["comp"] == 3
    # 1 + except
    assert cc["tryer"] == 2
    # 1 + if-exp
    assert cc["ternary"] == 2


def test_nested_function_not_counted_into_parent():
    src = textwrap.dedent('''
        def outer(a):
            if a:
                def inner(b):
                    if b:
                        for _ in range(3):
                            pass
                    return b
                return inner(a)
            return 0
    ''').strip()
    m = analyze_ast_metrics(src)
    cc = {q: v.cyclomatic for (q, _ln), v in m.items()}
    assert cc["outer"] == 2
    assert cc["outer.inner"] == 3


def test_methods_classes_and_returns_calls():
    src = textwrap.dedent('''
        class C:
            def m(self, x):
                if x:
                    self.helper()
                    raise ValueError("x")
                assert x is not None
                return x

            def helper(self):
                return 2
    ''').strip()
    m = analyze_ast_metrics(src)
    key = next(k for k in m if k[0] == "C.m")
    metrics = m[key]
    assert metrics.cyclomatic == 3  # 1 + if + assert（raise 不计入判定点）
    assert metrics.n_raises == 1
    assert metrics.n_calls == 2  # self.helper() 与 ValueError("x")
    assert metrics.n_returns == 1
    assert metrics.n_sloc >= 6


def test_syntax_error_returns_empty():
    assert analyze_ast_metrics("def broken(:\n    pass") == {}


def test_cyclomatic_of_helper():
    src = "def f(a):\n    if a:\n        return 1\n    return 0\n"
    assert cyclomatic_of(src, "f") == 2
    assert cyclomatic_of(src, "missing") == 1
    assert cyclomatic_of(src, "f", lineno=1) == 2
