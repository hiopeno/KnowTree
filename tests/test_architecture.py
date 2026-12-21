"""Static package-boundary and top-level cleanliness checks."""
from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "knowtree"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_package_dependencies_are_one_directional() -> None:
    forbidden = {
        "core": ("knowtree.briefing", "knowtree.dashboard", "knowtree.setup", "knowtree.agent_runner", "knowtree.cli", "knowtree.mcp_server"),
        "agent_runner": ("knowtree.briefing", "knowtree.dashboard", "knowtree.setup", "knowtree.cli", "knowtree.mcp_server"),
    }
    allowed = {
        "briefing": ("knowtree", "knowtree.core", "knowtree.agent_runner", "knowtree.briefing"),
        "setup": ("knowtree", "knowtree.core", "knowtree.agent_runner", "knowtree.dashboard.render", "knowtree.setup"),
        "dashboard": ("knowtree", "knowtree.core", "knowtree.briefing", "knowtree.dashboard"),
    }
    for path in PACKAGE.rglob("*.py"):
        relative = path.relative_to(PACKAGE)
        group = relative.parts[0] if relative.parts[0] in {"core", "briefing", "dashboard", "setup"} else relative.stem
        imports = _imports(path)
        for prefix in forbidden.get(group, ()):
            assert not any(module == prefix or module.startswith(prefix + ".") for module in imports), (
                f"{relative} imports forbidden dependency {prefix}"
            )
        if group in allowed:
            for module in imports:
                if module == "knowtree" or module.startswith("knowtree."):
                    assert any(module == prefix or module.startswith(prefix + ".") for prefix in allowed[group]), (
                        f"{relative} imports disallowed KnowTree module {module}"
                    )


def test_package_top_level_contains_only_public_entries_and_subpackages() -> None:
    expected = {"__init__.py", "cli.py", "mcp_server.py", "agent_runner.py", "core", "briefing", "dashboard", "setup", "__pycache__"}
    actual = {path.name for path in PACKAGE.iterdir()}
    assert actual <= expected
    assert {"__init__.py", "cli.py", "mcp_server.py", "agent_runner.py", "core", "briefing", "dashboard", "setup"} <= actual


def test_package_never_references_scripts_directory() -> None:
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docstring_nodes: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                        and isinstance(body[0].value.value, str):
                    docstring_nodes.add(id(body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstring_nodes:
                assert "scripts/" not in node.value and node.value != "scripts", (
                    f"{path.relative_to(PACKAGE)} references scripts/ in a code string"
                )
