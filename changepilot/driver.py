"""High-level read-back driver: open a headless session and build ProjectState."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .eda_cli import EdaCLI
from .js_templates import PROBE_JS
from .state import ProjectState


def probe_session(cli: EdaCLI, session_id: str, *, timeout: float = 180.0) -> dict[str, Any]:
    value = cli.invoke(session_id, PROBE_JS, timeout=timeout)
    if not isinstance(value, dict):
        raise RuntimeError(f"probe 返回了意外类型: {type(value).__name__}")
    return value


def read_state(cli: EdaCLI, project_file: str | Path, *, mode: str = "offline", timeout: float = 180.0) -> tuple[ProjectState, dict[str, Any]]:
    sid = cli.open_project(project_file, mode=mode, headless=True)
    try:
        probe = probe_session(cli, sid, timeout=timeout)
        return ProjectState.from_probe(probe), probe
    finally:
        cli.close_session(sid, destroy=True)


def read_state_in_session(cli: EdaCLI, session_id: str, *, timeout: float = 180.0) -> ProjectState:
    return ProjectState.from_probe(probe_session(cli, session_id, timeout=timeout))