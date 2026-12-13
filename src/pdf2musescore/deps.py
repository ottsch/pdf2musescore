"""Detection and installation of MuseScore."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

from .config import is_msix_package

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    exe_names: Sequence[str]
    install_dir_globs: Sequence[str]
    winget_id: str


def _program_dirs() -> list[Path]:
    dirs = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        val = os.environ.get(var)
        if val:
            dirs.append(Path(val))
    return dirs


MUSESCORE = ToolSpec(
    name="MuseScore",
    exe_names=("MuseScore4.exe", "MuseScore3.exe"),
    install_dir_globs=("MuseScore*",),
    winget_id="Musescore.Musescore",
)


WINGET_TIMEOUT_SEC = 600
_WINGET_CANCELLED_CODES = frozenset(
    {3221225786, -1073741510, 1602, 1223, 2147943623, -2147023673}
)
_WINGET_PROGRESS_CHARS = frozenset(r"-\|/█▒▓░▏▎▍▌▋▊▉ ")


class ToolNotFoundError(RuntimeError):
    pass


class InstallError(RuntimeError):
    """Raised when installing an external tool via winget fails."""

    def __init__(
        self,
        message: str,
        *,
        returncode: Optional[int] = None,
        cancelled: bool = False,
        output_tail: str = "",
    ) -> None:
        super().__init__(message)
        self.returncode = returncode
        self.cancelled = cancelled
        self.output_tail = output_tail


def find_tool(spec: ToolSpec, configured: Optional[Path] = None,
              search_dirs: Optional[Iterable[Path]] = None) -> Optional[Path]:
    """Locate a tool: configured path > install folders > PATH."""
    if configured:
        configured = Path(configured)
        if configured.is_file():
            log.info("%s: using configured path %s", spec.name, configured)
            return configured
        log.warning("%s: configured path %s does not exist - falling back to auto-detect", spec.name, configured)

    for base in (search_dirs if search_dirs is not None else _program_dirs()):
        for pattern in spec.install_dir_globs:
            for folder in sorted(Path(base).glob(pattern)):
                for exe in spec.exe_names:
                    for candidate in (folder / exe, folder / "bin" / exe):
                        log.debug("%s: probing %s", spec.name, candidate)
                        if candidate.is_file():
                            log.info("%s: found at %s", spec.name, candidate)
                            return candidate

    for exe in spec.exe_names:
        found = shutil.which(exe)
        if found:
            log.info("%s: found on PATH at %s", spec.name, found)
            return Path(found)

    log.info("%s: not found", spec.name)
    return None


Runner = Callable[..., subprocess.CompletedProcess]


def _format_exit_code(code: int) -> str:
    """Format an exit code, appending 32-bit hex for negative/NTSTATUS/HRESULT values."""
    if code < 0 or code >= 0x80000000:
        return f"{code} (0x{code & 0xFFFFFFFF:08X})"
    return str(code)


def _clean_winget_output(
    stdout: Optional[str],
    stderr: Optional[str],
    max_lines: int = 10,
) -> str:
    """Extract the last meaningful lines from winget stdout/stderr, stripping spinners."""
    if max_lines <= 0:
        return ""
    meaningful: list[str] = []
    for chunk in (stdout, stderr):
        if not chunk:
            continue
        for raw_line in chunk.replace("\r", "\n").splitlines():
            line = raw_line.strip()
            if not line or all(ch in _WINGET_PROGRESS_CHARS for ch in line):
                continue
            meaningful.append(line)
    return " | ".join(meaningful[-max_lines:])


def _run_winget_install(
    spec: ToolSpec,
    runner: Runner = subprocess.run,
    *,
    timeout_sec: int = WINGET_TIMEOUT_SEC,
) -> tuple[bool, Optional[int], str]:
    """Run silent winget install and return (succeeded, returncode, cleaned_output_tail)."""
    cmd = [
        "winget",
        "install",
        "--id",
        spec.winget_id,
        "-e",
        "--silent",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]
    run_kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_sec,
    }
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            run_kwargs["creationflags"] = flags
    log.info("%s: installing via winget: %s", spec.name, " ".join(cmd))
    try:
        res = runner(cmd, **run_kwargs)
    except FileNotFoundError:
        log.warning("winget not available")
        return (False, None, "")
    except subprocess.TimeoutExpired:
        log.warning("%s: winget timed out after %ds", spec.name, timeout_sec)
        return (False, None, f"timed out after {timeout_sec}s")
    except OSError as exc:
        log.warning("%s: winget launch failed: %s", spec.name, exc)
        return (False, None, str(exc))
    log.debug("winget stdout:\n%s", res.stdout)
    if res.returncode != 0:
        tail = _clean_winget_output(res.stdout, res.stderr)
        log.warning(
            "%s: winget failed (code %s): %s",
            spec.name,
            _format_exit_code(res.returncode),
            tail or "<no output>",
        )
        return (False, res.returncode, tail)
    return (True, 0, "")


def install_with_winget(spec: ToolSpec, runner: Runner = subprocess.run) -> bool:
    """Install a tool silently via winget; returns True on success."""
    return _run_winget_install(spec, runner)[0]


def ensure_tool(spec: ToolSpec, configured: Optional[Path] = None,
                confirm: Callable[[str], bool] = lambda msg: False,
                runner: Runner = subprocess.run, search_dirs: Optional[Iterable[Path]] = None,
                allow_winget: Optional[bool] = None) -> Path:
    """Return tool path, installing via winget (outside Store MSIX builds) if missing."""
    path = find_tool(spec, configured, search_dirs)
    if path:
        return path
    winget_ok = (not is_msix_package()) if allow_winget is None else bool(allow_winget)
    if not winget_ok:
        log.info("%s: external winget install disabled in Microsoft Store MSIX mode", spec.name)
        raise ToolNotFoundError(
            f"{spec.name} is not installed (install {spec.name} from musescore.org or save as MusicXML)"
        )
    if not confirm(f"{spec.name} is not installed. Install it now?"):
        raise ToolNotFoundError(f"{spec.name} is required but not installed")
    ok, rc, tail = _run_winget_install(spec, runner)
    if not ok:
        raise InstallError(
            f"Could not install {spec.name}",
            returncode=rc,
            cancelled=(rc in _WINGET_CANCELLED_CODES),
            output_tail=tail,
        )
    path = find_tool(spec, configured, search_dirs)
    if not path:
        raise InstallError(f"{spec.name} installed but executable not found")
    return path
