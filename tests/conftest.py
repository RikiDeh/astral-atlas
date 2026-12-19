from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def desktop_script():
    """Import ``scripts/run_desktop.py`` as a module for parser/flag tests."""
    path = ROOT / "scripts" / "run_desktop.py"
    spec = importlib.util.spec_from_file_location("run_desktop", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
