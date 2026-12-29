"""Assertions shared by tests of each module's import boundary."""

import ast
from tests.support.paths import LAMBDA


def assert_inward_dependencies(case, relative_path, forbidden):
    tree = ast.parse((LAMBDA / relative_path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = (
            [node.module]
            if isinstance(node, ast.ImportFrom) and node.module
            else [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else []
        )
        with case.subTest(module=relative_path, line=getattr(node, "lineno", None)):
            case.assertFalse({name.split(".")[0] for name in names} & forbidden)
