import textwrap

from evotrace.cst_parser import parse_module, preprocess_py2


SRC = textwrap.dedent('''
    """Module docstring."""
    from .sansio.app import App as AppBase
    from flask.helpers import get_flashed_messages
    import os

    __all__ = ["public_fn", "PublicClass"]

    class PublicClass(AppBase):
        """A public class."""

        def __init__(self, a: int = 1, /, b=2, *args, c=None, d=1, **kw) -> "PublicClass":
            """Init doc."""
            self.a = a
            return None

        @staticmethod
        def static(x, y=2):
            return x + y

        @classmethod
        def build(cls, x):
            return cls(x)

        @property
        def size(self):
            return 1

        @size.setter
        def size(self, value):
            pass

        def _internal(self):
            return 0

    class _Hidden:
        def method(self):
            pass

    def public_fn(x, y):
        """Do something.

        .. deprecated:: 2.0
        """
        import warnings
        warnings.warn("old", DeprecationWarning)
        return x

    def _private_fn():
        return 1

    async def async_fn(a):
        if a:
            return 1
        return 0
''').lstrip()


def test_module_structure_and_imports():
    mi = parse_module(SRC, "flask/app.py")
    assert mi.parse_error is None
    assert mi.docstring == "Module docstring."
    assert mi.all_names == ["public_fn", "PublicClass"]
    assert mi.imports["AppBase"] == ("flask.sansio.app", "App")
    assert mi.imports["get_flashed_messages"] == ("flask.helpers", "get_flashed_messages")
    assert mi.imports["os"] == ("os", "")
    cls = mi.class_map()["PublicClass"]
    assert cls.bases == ["AppBase"]
    assert cls.is_public and cls.has_docstring
    assert mi.class_map()["_Hidden"].is_public is False
    assert mi.loc > mi.sloc > 0


def test_signature_rendering_and_params():
    mi = parse_module(SRC, "flask/app.py")
    fm = mi.function_map()
    init = fm["PublicClass.__init__"]
    by_name = {p.name: p for p in init.params}
    assert by_name["self"].kind == "positional_only"
    assert by_name["a"].kind == "positional_only"
    assert by_name["a"].has_default is True
    assert by_name["a"].annotation == "int"
    assert by_name["b"].kind == "positional_or_keyword"
    assert [p.kind for p in init.params].count("var_positional") == 1
    assert [p.kind for p in init.params].count("keyword_only") == 2
    assert init.params[-1].kind == "var_keyword"
    assert init.signature == '(self, a: int=1, /, b=2, *args, c=None, d=1, **kw) -> "PublicClass"'
    assert init.kind == "method"
    assert fm["PublicClass.static"].kind == "staticmethod"
    assert fm["PublicClass.build"].kind == "classmethod"
    assert fm["PublicClass.build"].signature == "(cls, x)"
    assert fm["public_fn"].signature == "(x, y)"


def test_public_private_deprecated_flags():
    mi = parse_module(SRC, "flask/app.py")
    fm = mi.function_map()
    assert fm["public_fn"].is_public is True
    assert fm["_private_fn"].is_public is False
    assert fm["PublicClass.__init__"].is_public is True       # 双下划线方法视为公开接口
    assert fm["PublicClass._internal"].is_public is False
    assert fm["_Hidden.method"].is_public is False             # 私有类的方法不是公开 API
    assert fm["public_fn"].is_deprecated is True
    assert fm["PublicClass.__init__"].is_deprecated is False

    # 下划线模块中的函数不算公开 API
    private_mod = parse_module("def f():\n    return 1\n", "flask/_compat.py")
    assert private_mod.function_map()["f"].is_public is False


def test_overloaded_qualname_suffix_and_async():
    mi = parse_module(SRC, "flask/app.py")
    fm = mi.function_map()
    assert "PublicClass.size" in fm and "PublicClass.size#2" in fm
    assert fm["async_fn"].is_async is True
    assert fm["async_fn"].cyclomatic == 2


def test_body_fingerprint_ignores_formatting_comments_and_docstring():
    a = parse_module('def f(x):\n    """doc A"""\n    return x + 1\n', "flask/a.py").function_map()["f"]
    b = parse_module('def f(x):\n    """doc B"""\n    # comment\n    return x+1\n', "flask/a.py").function_map()["f"]
    c = parse_module('def f(x):\n    return x + 2\n', "flask/a.py").function_map()["f"]
    assert a.body_hash == b.body_hash
    assert a.body_hash != c.body_hash
    assert a.docstring != b.docstring
    assert a.body_stmts == 1 and a.body_trivial is False


def test_trivial_bodies_are_marked():
    mi = parse_module("def a():\n    pass\n\ndef b(): ...\n", "flask/x.py")
    assert all(f.body_trivial for f in mi.functions)


def test_parse_error_is_reported_not_raised():
    mi = parse_module("def broken(:\n    pass\n", "flask/bad.py")
    assert mi.parse_error
    assert mi.functions == []


def test_python2_shim_allows_old_syntax():
    src = textwrap.dedent('''
        def old_style():
            try:
                something()
            except ValueError, e:
                raise ValueError, e, None
    ''').lstrip()
    mi = parse_module(src, "flask/legacy.py")
    assert mi.parse_error is None
    assert mi.py2_shim is True
    assert "old_style" in mi.function_map()
    assert "except ValueError as e:" in preprocess_py2(src)


def test_python2_shim_handles_print_statement_and_subscript_raise():
    src = textwrap.dedent('''
        def run():
            print ' * Serving %s' % name
            if broken:
                raise exc_info[0], exc_info[1], exc_info[2]
    ''').lstrip()
    mi = parse_module(src, "flask/legacy_run.py")
    assert mi.parse_error is None and mi.py2_shim is True
    assert "run" in mi.function_map()


def test_function_inside_top_level_if_is_captured():
    mi = parse_module("if True:\n    def hidden():\n        return 1\n", "flask/x.py")
    assert mi.parse_error is None
    assert "hidden" in mi.function_map()


def test_py2_shim_keeps_multiline_raise_intact():
    src = (
        "def f(x):\n"
        "    if x:\n"
        "        raise TypeError('filename unavailable, required for '\n"
        "                        'sending as attachment')\n"
        "    y = 1.0 / 2\n"
    )
    assert "TypeError('filename unavailable, required for '" in preprocess_py2(src)
    py2 = "def g():\n    print 'hello, world'\n" + src
    mi = parse_module(py2, "flask/legacy_mod.py")
    assert mi.parse_error is None and mi.py2_shim is True
    assert "f" in mi.function_map()


def test_py2_shim_keeps_python3_raise_call_with_comma():
    src = "raise DebugFilesKeyError(request, key)\nraise exc_info[0], exc_info[1], exc_info[2]\n"
    out = preprocess_py2(src)
    assert "raise DebugFilesKeyError(request, key)" in out
    assert "raise exc_info[1]" in out
