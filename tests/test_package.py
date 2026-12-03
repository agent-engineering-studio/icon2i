from __future__ import annotations

import ast
from pathlib import Path

import icon2i

SRC = Path(icon2i.__file__).parent
#: The other libraries of the project, and Limen: none is imported here (limen-common is
#: the shared base every library may use).
OTHERS = {"dpc_radar", "limen", "limen_core", "egms_client", "glofas_ewds", "rainfall_thresholds"}


def test_no_other_library_is_imported() -> None:
    for file in SRC.glob("*.py"):
        tree = ast.parse(file.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] not in OTHERS, f"{file.name} imports {name}"


def test_version() -> None:
    assert icon2i.__version__.count(".") == 2
