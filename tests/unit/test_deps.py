import logging
import subprocess
from pathlib import Path

import pytest

from pdf2musescore import deps
from pdf2musescore.deps import (MUSESCORE, InstallError, ToolNotFoundError,
                                ensure_tool, find_tool, install_with_winget)


def _cp(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def _make_exe(base: Path, folder: str, exe: str, sub: str = "") -> Path:
    d = base / folder / sub if sub else base / folder
    d.mkdir(parents=True)
    p = d / exe
    p.write_text("x")
    return p


def test_find_configured(tmp_path):
    exe = tmp_path / "M.exe"
    exe.write_text("x")
    assert find_tool(MUSESCORE, exe, search_dirs=[]) == exe


def test_find_bad_configured_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    exe = _make_exe(tmp_path, "MuseScore 4", "MuseScore4.exe", "bin")
    assert find_tool(MUSESCORE, tmp_path / "nope.exe", search_dirs=[tmp_path]) == exe


def test_find_in_install_dir(tmp_path):
    exe = _make_exe(tmp_path, "MuseScore 4", "MuseScore4.exe", "bin")
    assert find_tool(MUSESCORE, search_dirs=[tmp_path]) == exe


def test_find_on_path(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: r"C:\x\MuseScore4.exe")
    assert find_tool(MUSESCORE, search_dirs=[]) == Path(r"C:\x\MuseScore4.exe")


def test_not_found(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    assert find_tool(MUSESCORE, search_dirs=[]) is None


def test_program_dirs(monkeypatch):
    monkeypatch.setenv("ProgramFiles", r"C:\PF")
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert deps._program_dirs() == [Path(r"C:\PF")]


def test_winget_success_and_failure():
    calls = []
    assert install_with_winget(MUSESCORE, lambda c, **k: calls.append(c) or _cp(0))
    assert "Musescore.Musescore" in calls[0]
    assert not install_with_winget(MUSESCORE, lambda c, **k: _cp(1, err="boom"))


def test_winget_missing():
    def raiser(*a, **k):
        raise FileNotFoundError
    assert not install_with_winget(MUSESCORE, raiser)


def test_ensure_found(tmp_path):
    exe = _make_exe(tmp_path, "MuseScore 4", "MuseScore4.exe")
    assert ensure_tool(MUSESCORE, search_dirs=[tmp_path]) == exe


def test_ensure_declined(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    with pytest.raises(ToolNotFoundError):
        ensure_tool(MUSESCORE, search_dirs=[])


def test_ensure_installs(tmp_path, monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)

    def runner(cmd, **k):
        _make_exe(tmp_path, "MuseScore 4", "MuseScore4.exe")
        return _cp(0)
    assert ensure_tool(MUSESCORE, confirm=lambda m: True, runner=runner,
                       search_dirs=[tmp_path]).name == "MuseScore4.exe"


def test_ensure_install_fails(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    with pytest.raises(InstallError):
        ensure_tool(MUSESCORE, confirm=lambda m: True, runner=lambda c, **k: _cp(1), search_dirs=[])


def test_ensure_installed_but_missing(monkeypatch):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    with pytest.raises(InstallError):
        ensure_tool(MUSESCORE, confirm=lambda m: True, runner=lambda c, **k: _cp(0), search_dirs=[])


def test_winget_passes_creationflags_and_timeout(monkeypatch):
    recorded: list[dict] = []

    def fake_runner(cmd, **kwargs):
        recorded.append(kwargs)
        return _cp(0)

    monkeypatch.setattr(deps.sys, "platform", "win32")
    monkeypatch.setattr(deps.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert install_with_winget(MUSESCORE, fake_runner) is True
    assert recorded[-1]["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert recorded[-1]["timeout"] == deps.WINGET_TIMEOUT_SEC
    assert recorded[-1]["encoding"] == "utf-8"
    assert recorded[-1]["errors"] == "replace"

    monkeypatch.setattr(deps.sys, "platform", "linux")
    assert install_with_winget(MUSESCORE, fake_runner) is True
    assert "creationflags" not in recorded[-1]
    assert recorded[-1]["timeout"] == deps.WINGET_TIMEOUT_SEC
    assert recorded[-1]["encoding"] == "utf-8"
    assert recorded[-1]["errors"] == "replace"


def test_winget_timeout_handling(monkeypatch, caplog):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)

    def timeout_runner(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    with caplog.at_level(logging.WARNING, logger=deps.log.name):
        assert install_with_winget(MUSESCORE, timeout_runner) is False
    assert any("timed out" in rec.message for rec in caplog.records)

    with pytest.raises(InstallError) as exc_info:
        ensure_tool(
            MUSESCORE,
            confirm=lambda m: True,
            runner=timeout_runner,
            search_dirs=[],
            allow_winget=True,
        )
    assert exc_info.value.returncode is None
    assert exc_info.value.cancelled is False
    assert "timed out" in exc_info.value.output_tail


def test_winget_oserror_handling(monkeypatch, caplog):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)

    def blocked_runner(cmd, **kwargs):
        raise PermissionError("blocked")

    with caplog.at_level(logging.WARNING, logger=deps.log.name):
        assert install_with_winget(MUSESCORE, blocked_runner) is False
    assert any("winget launch failed" in rec.message and "blocked" in rec.message for rec in caplog.records)

    with pytest.raises(InstallError) as exc_info:
        ensure_tool(
            MUSESCORE,
            confirm=lambda m: True,
            runner=blocked_runner,
            search_dirs=[],
            allow_winget=True,
        )
    assert exc_info.value.returncode is None
    assert exc_info.value.cancelled is False
    assert "blocked" in exc_info.value.output_tail


def test_clean_winget_output_and_failure_logging(caplog):
    noisy_stdout = "-\r\\\r|\r/\r   \r██████▒▒▒▒░░░░\rDownloading MuseScore\rInstaller failed with error\r"
    noisy_stderr = "▏▎▍▌▋▊▉\nFatal elevation error\n"
    cleaned = deps._clean_winget_output(noisy_stdout, noisy_stderr)
    assert cleaned == "Downloading MuseScore | Installer failed with error | Fatal elevation error"
    assert deps._clean_winget_output(noisy_stdout, noisy_stderr, max_lines=0) == ""
    assert deps._clean_winget_output("", None) == ""

    many_lines = "\n".join(f"line-{i}" for i in range(1, 13))
    truncated = deps._clean_winget_output(many_lines, None)
    assert truncated == " | ".join(f"line-{i}" for i in range(3, 13))

    with caplog.at_level(logging.WARNING, logger=deps.log.name):
        ok = install_with_winget(
            MUSESCORE,
            lambda cmd, **k: _cp(3221225786, out=noisy_stdout, err=noisy_stderr),
        )
    assert ok is False
    warnings = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "0xC000013A" in warnings[0]
    assert "Installer failed with error" in warnings[0]
    assert "Fatal elevation error" in warnings[0]
    assert "██████" not in warnings[0]


@pytest.mark.parametrize(
    "returncode,expected_cancelled",
    [
        (3221225786, True),
        (1602, True),
        (1223, True),
        (2147943623, True),
        (-2147023673, True),
        (1, False),
    ],
)
def test_ensure_install_cancelled_vs_failed(monkeypatch, returncode: int, expected_cancelled: bool):
    monkeypatch.setattr(deps.shutil, "which", lambda e: None)
    with pytest.raises(InstallError) as exc_info:
        ensure_tool(
            MUSESCORE,
            confirm=lambda m: True,
            runner=lambda c, **k: _cp(returncode, out="-\rInstall aborted\r", err="details"),
            search_dirs=[],
            allow_winget=True,
        )
    assert exc_info.value.returncode == returncode
    assert exc_info.value.cancelled is expected_cancelled
    assert exc_info.value.output_tail == "Install aborted | details"


def test_format_exit_code():
    assert deps._format_exit_code(1) == "1"
    assert deps._format_exit_code(3221225786) == "3221225786 (0xC000013A)"
    assert deps._format_exit_code(-1073741510) == "-1073741510 (0xC000013A)"
