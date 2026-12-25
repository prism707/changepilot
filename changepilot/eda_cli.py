"""Thin, dependency-free wrapper around the official 嘉立创 EDA CLI.

Every write/read against a project goes through the official `lceda-pro`
command line interface (>= 4.1.70; validated on 4.1.140).  The wrapper
intentionally does not emulate EDA behaviour: it opens headless sessions,
executes typed API calls in the real editor process, and parses the JSON
responses.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence


class EdaCliError(RuntimeError):
    """Raised when the CLI cannot be executed or returns ``ok: false``."""

    def __init__(self, message: str, *, code: str | None = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


def find_eda_exe(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Locate the 嘉立创 EDA Pro executable without requiring a GUI session."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("CHANGEPILOT_EDA_EXE")
    if env:
        candidates.append(Path(env))
    # Default install locations on Windows (workspace policy: tools live on D:).
    candidates.extend(
        [
            Path(r"D:\Apps\lceda-pro\lceda-pro.exe"),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\lceda-pro\lceda-pro.exe")),
            Path(r"C:\Program Files\lceda-pro\lceda-pro.exe"),
        ]
    )
    which = shutil.which("lceda-pro")
    if which:
        candidates.append(Path(which))
    for p in candidates:
        if p.exists():
            return p
    raise EdaCliError(
        "未找到嘉立创 EDA 可执行文件 lceda-pro.exe。请安装嘉立创 EDA 专业版 (>=4.1.70)，"
        "或设置环境变量 CHANGEPILOT_EDA_EXE 指向 lceda-pro.exe。"
    )


def extract_json_object(stdout: str, stderr: str = "") -> dict[str, Any]:
    """Extract the JSON response from CLI output.

    lceda-pro occasionally prints Chromium/crashpad lines before the JSON
    object (and exit code stays 0 even when the command fails), therefore we
    decode the last line that looks like a JSON object, with a fallback that
    scans for a balanced object containing ``"ok"``.
    """
    text = (stdout or "").replace("\ufeff", "")
    decoder = json.JSONDecoder()
    for raw_line in reversed(text.splitlines()):
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and ("ok" in obj or "error" in obj or "value" in obj):
                return obj
        except json.JSONDecodeError:
            continue
    # Fallback: scan from each '{' occurrence from the end.
    idx = text.rfind('{"ok"')
    if idx == -1:
        idx = text.rfind("{")
    while idx != -1:
        try:
            obj, _ = decoder.raw_decode(text[idx:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        idx = text.rfind("{", 0, idx)
    detail = (text or stderr or "").strip()[-800:]
    raise EdaCliError(f"无法解析 lceda-pro CLI 输出: {detail}")


def _default_tmpdir() -> Path:
    """Keep transient invoke scripts beside the repo instead of the system temp drive.

    The project lives on D: while Windows %TEMP% is on C:, and C: is space
    constrained.  ``CHANGEPILOT_TMPDIR`` overrides the default if needed.
    """
    env = os.environ.get("CHANGEPILOT_TMPDIR")
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parent.parent / ".tmp"


class EdaCLI:
    """Stateful launcher for the official CLI.  Sessions are explicit."""

    def __init__(
        self,
        exe: str | os.PathLike[str] | None = None,
        tmpdir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.exe = find_eda_exe(exe)
        self.tmpdir = Path(tmpdir).expanduser() if tmpdir else _default_tmpdir()
        self.tmpdir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # low-level process helper
    # ------------------------------------------------------------------
    def _exec(self, args: Sequence[str], timeout: float = 120.0) -> dict[str, Any]:
        cmd = [str(self.exe), *map(str, args)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            cp = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=flags,
            )
        except subprocess.TimeoutExpired as exc:
            raise EdaCliError(f"lceda-pro 命令超时 ({timeout:.0f}s): {' '.join(args)}") from exc
        except OSError as exc:
            raise EdaCliError(f"无法启动 lceda-pro: {exc}") from exc
        payload = extract_json_object(cp.stdout, cp.stderr)
        return payload

    @staticmethod
    def _require_ok(payload: dict[str, Any], action: str) -> Any:
        if payload.get("ok") is True:
            return payload.get("value")
        err = payload.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise EdaCliError(f"{action} 失败: {msg or payload}", code=err.get("code") if isinstance(err, dict) else None, payload=payload)

    # ------------------------------------------------------------------
    # commands
    # ------------------------------------------------------------------
    def doctor(self) -> dict[str, Any]:
        payload = self._exec(["doctor"], timeout=30)
        return payload

    def ensure_bridge(self) -> dict[str, Any]:
        """Check the CLI bridge; launch the desktop app if it is not ready.

        A visible main window is required for the CLI result channel to work
        (``doctor.value.resultChannel == true``).  Starting a hidden CLI
        process alone yields a connected endpoint without a result channel
        and newly opened projects never finish loading, so we explicitly
        launch the desktop app when needed.
        """
        info = self.doctor()
        value = info.get("value") if isinstance(info, dict) else None
        if info.get("ok") and isinstance(value, dict) and value.get("connected") and value.get("resultChannel") is True:
            return value

        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen([str(self.exe)], close_fds=True, creationflags=flags)
        except OSError:
            pass
        import time

        last = info
        for _ in range(30):
            time.sleep(1.0)
            last = self.doctor()
            lv = last.get("value") if isinstance(last, dict) else None
            if last.get("ok") and isinstance(lv, dict) and lv.get("connected") and lv.get("resultChannel") is True:
                return lv
        raise EdaCliError(
            "嘉立创 EDA CLI 结果通道未就绪。请确认嘉立创 EDA 专业版主程序已打开并完成加载"
            f"（doctor 检查结果: {last}）。"
        )

    def open_project(
        self,
        project_file: str | os.PathLike[str],
        *,
        mode: str = "offline",
        headless: bool = True,
        timeout: float = 120.0,
    ) -> str:
        project_file = Path(project_file).resolve()
        if not project_file.is_file():
            raise EdaCliError(f"工程文件不存在: {project_file}")
        self.ensure_bridge()
        last_payload: Any = None
        for attempt in range(1, 4):
            payload = self._exec(
                [
                    "open",
                    "--path",
                    str(project_file),
                    "--headless",
                    "true" if headless else "false",
                    "--mode",
                    mode,
                ],
                timeout=timeout,
            )
            last_payload = payload
            value = self._require_ok(payload, "打开工程")
            session_id = value.get("sessionId") if isinstance(value, dict) else None
            if not session_id:
                raise EdaCliError(f"打开工程未返回 sessionId: {payload}")
            # A headless session can return before the project document has loaded;
            # poll getCurrentProjectInfo (waitForReady can return false even
            # after the project is usable) and retry a blank session.
            exists = self.invoke(
                str(session_id),
                "for (let i = 0; i < 60; i++) {\n"
                "  try { const info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) return true; } catch (e) {}\n"
                "  await new Promise(r => setTimeout(r, 300));\n"
                "}\n"
                "return false;",
                timeout=30,
            )
            if exists is True:
                return str(session_id)
            self.close_session(str(session_id), destroy=True)
            import time

            time.sleep(1.5 * attempt)
        raise EdaCliError(f"工程在 3 次尝试后仍未就绪: {project_file} (最后响应: {last_payload})")

    def close_session(self, session_id: str | None, *, destroy: bool = True) -> None:
        if not session_id:
            return
        try:
            self._exec(
                ["session", "close", "--session", str(session_id), "--destroy", "true" if destroy else "false"],
                timeout=30,
            )
        except EdaCliError:
            # Closing must never mask the primary result.
            pass

    def list_sessions(self) -> list[dict[str, Any]]:
        payload = self._exec(["session", "list"], timeout=30)
        value = self._require_ok(payload, "列出会话")
        return value if isinstance(value, list) else value.get("sessions", [])

    def invoke(self, session_id: str, code: str, *, timeout: float = 120.0) -> Any:
        """Run a JS async function body inside the real EDA editor session."""
        fd, name = tempfile.mkstemp(prefix="cp_", suffix=".js", dir=str(self.tmpdir))
        os.close(fd)
        path = Path(name)
        try:
            path.write_text(code, encoding="utf-8")
            payload = self._exec(
                [
                    "invoke",
                    "--session",
                    str(session_id),
                    "--code-file",
                    str(path),
                    "--timeout",
                    str(int(timeout * 1000)),
                ],
                timeout=timeout + 20,
            )
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return self._require_ok(payload, "EDA invoke")

    def invoke_with_meta(self, session_id: str, code: str, *, timeout: float = 120.0) -> dict[str, Any]:
        """Like :meth:`invoke` but keeps duration/logs metadata from the CLI."""
        fd, name = tempfile.mkstemp(prefix="cp_", suffix=".js", dir=str(self.tmpdir))
        os.close(fd)
        path = Path(name)
        try:
            path.write_text(code, encoding="utf-8")
            payload = self._exec(
                [
                    "invoke",
                    "--session",
                    str(session_id),
                    "--code-file",
                    str(path),
                    "--timeout",
                    str(int(timeout * 1000)),
                ],
                timeout=timeout + 20,
            )
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self._require_ok(payload, "EDA invoke")
        return payload

    def validate_format(self, file_path: str | os.PathLike[str], *, lenient: bool = False) -> dict[str, Any]:
        payload = self._exec(
            [
                "format",
                "validate",
                "--file",
                str(Path(file_path).resolve()),
                "--lenient",
                "true" if lenient else "false",
                "--max-problems",
                "50",
            ],
            timeout=60,
        )
        return payload