import subprocess

import pytest

from pdf2musescore.exporters.musescore import ExportError, MuseScoreExporter


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "s.musicxml"
    p.write_text("<x/>")
    return p


def test_export_ok(src, tmp_path):
    dst = tmp_path / "o" / "s.mscz"

    def run(cmd, **k):
        assert cmd[1] == "-o"
        dst.write_text("z")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")
    assert MuseScoreExporter("M.exe", runner=run).export(src, dst) == dst


def test_missing_source(tmp_path):
    with pytest.raises(ExportError, match="not found"):
        MuseScoreExporter("M.exe").export(tmp_path / "no.xml", tmp_path / "o.mscz")


def test_failure_code(src, tmp_path):
    run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, None, None)
    with pytest.raises(ExportError, match="code 1"):
        MuseScoreExporter("M.exe", runner=run, musescore_log_dir=tmp_path).export(src, tmp_path / "o.mscz")


def test_failure_extracts_musescore_log_error(src, tmp_path):
    log_dir = tmp_path / "ms_logs"
    log_dir.mkdir()
    stale = log_dir / "MuseScore_260101_000000.log"
    stale.write_text("2026-01-01 | ERROR | main | err: stale log\n", encoding="utf-8")
    import os
    os.utime(stale, (1000.0, 1000.0))

    def run_with_log(cmd, **k):
        fresh = log_dir / "MuseScore_261125_222251.log"
        fresh.write_text(
            "2026-11-25 | ERROR | ConverterController::convertFile | failed load notation, "
            "err: [2009] <b>Incomplete measure</b>: measure 46, staff 18.\n"
            "2026-11-25 | ERROR | ConsoleApp | failed convert, error: [1320]\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 1320, "out line", "err line")

    exp = MuseScoreExporter("M.exe", runner=run_with_log, musescore_log_dir=log_dir)
    with pytest.raises(ExportError, match=r"code 1320.*\[2009\] Incomplete measure: measure 46, staff 18"):
        exp.export(src, tmp_path / "o.mscz")


@pytest.mark.parametrize("exc", [subprocess.TimeoutExpired("m", 1), OSError("x")])
def test_run_errors(src, tmp_path, exc):
    def boom(*a, **k):
        raise exc
    with pytest.raises(ExportError):
        MuseScoreExporter("M.exe", runner=boom).export(src, tmp_path / "o.mscz")


def test_benign_plugins_json_startup_error_ignored(src, tmp_path):
    from pdf2musescore.exporters.musescore import _read_recent_musescore_error

    log_dir = tmp_path / "ms_logs"
    log_dir.mkdir()

    def run_with_benign_log(cmd, **k):
        fresh = log_dir / "MuseScore_261201_120000.log"
        fresh.write_text(
            "2026-12-01 | ERROR | ExtensionsLoader::loadExtensions | "
            "failed read config data, err: [406] C:/Users/example/plugins.json\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 1, "", "")

    exp = MuseScoreExporter("M.exe", runner=run_with_benign_log, musescore_log_dir=log_dir)
    with pytest.raises(ExportError) as exc_info:
        exp.export(src, tmp_path / "o.mscz")
    assert "plugins.json" not in str(exc_info.value)
    assert exc_info.value.musescore_detail == ""
    assert _read_recent_musescore_error(0.0, log_dir=log_dir) is None


def test_real_notation_error_extracted_alongside_benign_plugins_json(src, tmp_path):
    from pdf2musescore.exporters.musescore import _read_recent_musescore_error

    log_dir = tmp_path / "ms_logs"
    log_dir.mkdir()

    def run_with_mixed_log(cmd, **k):
        fresh = log_dir / "MuseScore_261201_120001.log"
        fresh.write_text(
            "2026-12-01 | ERROR | ExtensionsLoader::loadExtensions | "
            "failed read config data, err: [406] plugins.json\n"
            "2026-12-01 | ERROR | ConverterController::convertFile | "
            "failed load notation, err: [2009] Incomplete measure\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 2009, "", "")

    exp = MuseScoreExporter("M.exe", runner=run_with_mixed_log, musescore_log_dir=log_dir)
    with pytest.raises(ExportError) as exc_info:
        exp.export(src, tmp_path / "o.mscz")
    assert "failed load notation" in exc_info.value.musescore_detail
    assert "[2009]" in exc_info.value.musescore_detail
    assert "plugins.json" not in exc_info.value.musescore_detail
    assert "failed load notation" in (_read_recent_musescore_error(0.0, log_dir=log_dir) or "")


def test_export_passes_creationflags_on_windows_and_omits_elsewhere(src, tmp_path, monkeypatch):
    from pdf2musescore.exporters import musescore as ms_mod

    recorded: list[dict] = []
    dst = tmp_path / "o.mscz"

    def run(cmd, **kwargs):
        recorded.append(kwargs)
        dst.write_text("z")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ms_mod.sys, "platform", "win32")
    monkeypatch.setattr(ms_mod.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    MuseScoreExporter("M.exe", runner=run).export(src, dst)
    assert recorded[-1]["creationflags"] == subprocess.CREATE_NO_WINDOW

    monkeypatch.setattr(ms_mod.sys, "platform", "linux")
    MuseScoreExporter("M.exe", runner=run).export(src, dst)
    assert "creationflags" not in recorded[-1]


@pytest.mark.parametrize(
    "log_lines,expected_detail",
    [
        (
            [
                "2026-12-01 | INFO  | main | starting MuseScore",
                "2026-12-01 | ERROR | generic | generic failure",
                "2026-12-01 | ERROR | ConsoleApp | err: some problem",
                "2026-12-01 | ERROR | ConsoleApp | failed convert, code 1",
                "2026-12-01 | ERROR | notationreader | malformed beam element",
                "2026-12-01 | ERROR | generic | trailing generic error",
            ],
            "malformed beam element",
        ),
        (
            [
                "2026-12-01 | ERROR | importmxml | invalid measure duration",
                "2026-12-01 | ERROR | ConsoleApp | failed convert, code 2",
            ],
            "invalid measure duration",
        ),
        (
            [
                "2026-12-01 | ERROR | other | err: generic err",
                "2026-12-01 | ERROR | ConsoleApp | failed convert, error 3",
                "2026-12-01 | ERROR | other | plain trailing error",
            ],
            "failed convert, error 3",
        ),
        (
            [
                "2026-12-01 | ERROR | other | plain error",
                "2026-12-01 | ERROR | other | err: specific error code",
            ],
            "err: specific error code",
        ),
        (
            [
                "2026-12-01 | ERROR | other | fallback generic error",
            ],
            "fallback generic error",
        ),
    ],
)
def test_log_error_rank_precedence(tmp_path, log_lines, expected_detail):
    from pdf2musescore.exporters.musescore import _read_recent_musescore_error

    log_dir = tmp_path / "ms_logs"
    log_dir.mkdir()
    (log_dir / "MuseScore_261201_120002.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    assert _read_recent_musescore_error(0.0, log_dir=log_dir) == expected_detail
