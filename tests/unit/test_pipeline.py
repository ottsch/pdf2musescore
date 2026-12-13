from pathlib import Path

import pytest

from pdf2musescore.config import AppConfig
from pdf2musescore.deps import InstallError, ToolNotFoundError
from pdf2musescore.engines.base import OmrEngine, OmrError
from pdf2musescore.engines.homr_engine import CancelledError
from pdf2musescore.exporters.musescore import ExportError
from pdf2musescore.pipeline import ConversionError, Pipeline

from .test_musicxml import score, write_mxl


class FakeEngine(OmrEngine):
    def __init__(self, n=2, exc=None, cb=None, pages_spec=None):
        self.n, self.exc, self.cb, self.pages_spec = n, exc, cb, pages_spec

    def recognize(self, pdf, out_dir):
        if self.exc:
            raise self.exc
        out_dir.mkdir(parents=True, exist_ok=True)
        if self.cb:
            self.cb(1, max(self.n, 1))
        return [write_mxl(score(2), out_dir / f"x.mvt{i}.mxl") for i in range(1, self.n + 1)]


class FakeExporter:
    def __init__(self, exe, exc=None):
        self.exc = exc

    def export(self, src, dst):
        if self.exc:
            raise self.exc
        Path(dst).write_text("mscz")
        return dst


@pytest.fixture
def pdf(tmp_path):
    p = tmp_path / "song.pdf"
    p.write_bytes(b"%PDF")
    return p


def make(tmp_path, level="INFO", engine=None, exporter=FakeExporter, ensure=None, steps=None, is_cancelled=lambda: False):
    seen = []
    p = Pipeline(
        AppConfig(work_dir=tmp_path / "work", log_level=level),
        progress=lambda pct, m: (steps if steps is not None else []).append(pct),
        is_cancelled=is_cancelled,
        ensure=ensure or (lambda spec, cfg, confirm: seen.append(spec.name) or Path(spec.name + ".exe")),
        engine_factory=lambda dpi, cb, pages_spec=None, is_cancelled=None: (
            engine if engine is not None else FakeEngine(cb=cb, pages_spec=pages_spec)
        ),
        exporter_factory=exporter,
    )
    return p, seen


def test_convert_mscz(tmp_path, pdf, caplog):
    steps: list[int] = []
    messages: list[str] = []
    p, seen = make(tmp_path, steps=steps)
    p.progress = lambda pct, m: (steps.append(pct), messages.append(m))
    with caplog.at_level("INFO", logger="pdf2musescore.pipeline"):
        out = p.convert(pdf, tmp_path / "out.mscz", pages_spec="2-3")
    assert out.read_text() == "mscz"
    assert seen == ["MuseScore"]
    assert 100 in steps
    assert not any((tmp_path / "work").iterdir())
    assert "sha256=" in caplog.text
    assert all("first run" not in m.lower() for m in messages)


def test_convert_cancelled(tmp_path, pdf):
    p, _ = make(tmp_path, is_cancelled=lambda: True)
    with pytest.raises(CancelledError):
        p.convert(pdf, tmp_path / "out.mscz")


def test_convert_musicxml_skips_musescore(tmp_path, pdf):
    import xml.etree.ElementTree as ET
    p, seen = make(tmp_path)
    out = p.convert(pdf, tmp_path / "Custom Output Title.musicxml")
    assert seen == [] and out.is_file()
    assert ET.parse(out).findtext("work/work-title") == "Custom Output Title"


def test_convert_unicode_paths(tmp_path):
    heb_dir = tmp_path / "תווים" / "בדיקה"
    heb_dir.mkdir(parents=True)
    pdf = heb_dir / "באך סוויטה 2.pdf"
    pdf.write_bytes(b"%PDF")
    seen_inputs = []

    class InspectEngine(FakeEngine):
        def recognize(self, p, out_dir):
            seen_inputs.append((str(p), str(out_dir)))
            return super().recognize(p, out_dir)

    p, _ = make(tmp_path, engine=InspectEngine())
    out = p.convert(pdf, heb_dir / "תוצאה.mscz")
    assert out.is_file()
    assert seen_inputs[0][0].isascii() and seen_inputs[0][1].isascii()


def test_debug_keeps_work_dir(tmp_path, pdf):
    p, _ = make(tmp_path, level="DEBUG")
    p.convert(pdf, tmp_path / "out.mscz")
    assert any((tmp_path / "work").iterdir())


def test_bad_suffix_and_missing_pdf(tmp_path, pdf):
    p, _ = make(tmp_path)
    with pytest.raises(ConversionError, match="Unsupported"):
        p.convert(pdf, tmp_path / "out.pdf")
    with pytest.raises(ConversionError, match="could not be found"):
        p.convert(tmp_path / "nope.pdf", tmp_path / "o.mscz")


def _raiser(exc):
    def f(*a, **k):
        raise exc
    return f


def test_map_conversion_error_user_error_classification():
    from pdf2musescore.deps import InstallError, ToolNotFoundError
    from pdf2musescore.engines.base import OmrError
    from pdf2musescore.exporters.musescore import ExportError
    from pdf2musescore.model_store import ModelDownloadError
    from pdf2musescore.musicxml import MergeError
    from pdf2musescore.options import OptionsError
    from pdf2musescore.pipeline import _map_conversion_error

    user_cases = [
        OptionsError("bad option"),
        ToolNotFoundError("musescore"),
        OmrError("Page 5 is out of range"),
        OmrError("No pages matched range"),
        OmrError("No staffs found on page"),
        OmrError("No staves found"),
        OmrError("No music staves found"),
        OmrError("no noteheads or clefs found"),
        OmrError("Engine produced no MusicXML"),
    ]
    for exc in user_cases:
        err = _map_conversion_error(exc, f"{type(exc).__name__}: {exc}", "stage", source_path=Path("a.pdf"))
        assert err.is_user_error is True, f"Expected is_user_error=True for {exc!r}"

    non_user_cases = [
        InstallError("net"),
        ModelDownloadError("net"),
        OmrError("unexpected internal OMR failure"),
        MergeError("merge"),
        ExportError("ms"),
        RuntimeError("boom"),
    ]
    for exc in non_user_cases:
        err = _map_conversion_error(exc, f"{type(exc).__name__}: {exc}", "stage", source_path=Path("a.pdf"))
        assert err.is_user_error is False, f"Expected is_user_error=False for {exc!r}"


@pytest.mark.parametrize(
    "source_path,expected_noun",
    [
        (Path("score.pdf"), "PDF"),
        (Path("photo.jpg"), "image"),
        (Path("scan.png"), "image"),
        (Path("other.xyz"), "file"),
        (None, "file"),
    ],
)
def test_omr_error_messages_file_type_aware(source_path, expected_noun):
    from pdf2musescore.engines.base import OmrError
    from pdf2musescore.pipeline import _map_conversion_error

    no_music = _map_conversion_error(
        OmrError("No staffs found"),
        "OmrError: No staffs found",
        "Reading music",
        source_path=source_path,
    )
    assert no_music.is_user_error is True
    assert f"No sheet music was found in this {expected_noun}." in no_music.user_message
    assert "Faded Scan / Phone Photo" in no_music.user_message

    generic = _map_conversion_error(
        OmrError("unreadable"),
        "OmrError: unreadable",
        "Reading music",
        source_path=source_path,
    )
    assert generic.is_user_error is False
    assert f"The music could not be read from this {expected_noun}." in generic.user_message


def test_pipeline_convert_and_batch_user_errors_for_images(tmp_path):
    from pdf2musescore.engines.base import OmrError

    img = tmp_path / "photo.jpg"
    img.write_bytes(b"fake-jpg")
    out = tmp_path / "out.musicxml"

    pipe, _ = make(tmp_path, engine=FakeEngine(exc=OmrError("No staffs found")))
    with pytest.raises(ConversionError) as exc_info:
        pipe.convert(img, out)
    assert exc_info.value.is_user_error is True
    assert "No sheet music was found in this image." in exc_info.value.user_message

    missing = tmp_path / "missing.pdf"
    with pytest.raises(ConversionError) as missing_info:
        pipe.convert(missing, out)
    assert missing_info.value.is_user_error is True

    png = tmp_path / "doc.png"
    png.write_bytes(b"fake-png")
    batch_pipe, _ = make(tmp_path, engine=FakeEngine(exc=OmrError("No music staves found")))
    res = batch_pipe.convert_batch([png], output_dir=tmp_path / "sep", output_format=".musicxml")
    assert len(res.failed) == 1
    assert res.failed[0].error is not None
    assert res.failed[0].error.is_user_error is True
    assert "No sheet music was found in this image." in res.failed[0].error.user_message

    chained_pipe, _ = make(tmp_path, engine=FakeEngine(exc=OmrError("produced no MusicXML")))
    with pytest.raises(ConversionError) as chained_info:
        chained_pipe.convert_batch([img], combine_into_one=True, combined_output=tmp_path / "combined.musicxml")
    assert chained_info.value.is_user_error is True
    assert "No sheet music was found in this image." in chained_info.value.user_message


@pytest.mark.parametrize("kwargs,match,detail_type", [
    (dict(ensure=_raiser(ToolNotFoundError("x"))), "not installed", "ToolNotFoundError"),
    (dict(ensure=_raiser(InstallError("x"))), "Installing", "InstallError"),
    (dict(engine=FakeEngine(exc=OmrError("x"))), "could not be read", "OmrError"),
    (dict(engine=FakeEngine(exc=OmrError("Page 5 is out of range"))), "out of range", "OmrError"),
    (dict(engine=FakeEngine(n=0)), "combined", "MergeError"),
    (dict(exporter=lambda exe: FakeExporter(exe, ExportError("x"))), "MuseScore could not", "ExportError"),
    (dict(engine=FakeEngine(exc=RuntimeError("unexpected boom"))), "Something unexpected", "RuntimeError"),
])
def test_errors_mapped(tmp_path, pdf, kwargs, match, detail_type, caplog):
    p, _ = make(tmp_path, **kwargs)
    with caplog.at_level("ERROR", logger="pdf2musescore.pipeline"):
        with pytest.raises(ConversionError, match=match) as ei:
            p.convert(pdf, tmp_path / "o.mscz")
    assert ei.value.user_message
    assert detail_type in ei.value.detail
    assert ei.value.stage
    assert "Traceback" in caplog.text
    # Failed conversion preserves its work folder for diagnosis
    assert any(d.name.startswith("job-") for d in (tmp_path / "work").iterdir())
    if detail_type == "ExportError":
        assert ei.value.staged_musicxml is not None
        assert ei.value.staged_musicxml.name == "score.musicxml"
        assert ei.value.staged_musicxml.is_file()
    else:
        assert ei.value.staged_musicxml is None


def test_pipeline_export_error_exposes_musescore_detail_and_staged_xml(tmp_path, pdf):
    class _DetailedFailExporter:
        def __init__(self, _exe):
            pass

        def export(self, _src, _dst):
            raise ExportError(
                "MuseScore export failed (code 1320): failed load notation, err: [2009] Incomplete measure",
                musescore_detail="failed load notation, err: [2009] Incomplete measure",
            )

    p, _ = make(tmp_path, exporter=_DetailedFailExporter)
    with pytest.raises(ConversionError) as ei:
        p.convert(pdf, tmp_path / "out.mscz")
    assert ei.value.musescore_error == "failed load notation, err: [2009] Incomplete measure"
    assert ei.value.staged_musicxml is not None and ei.value.staged_musicxml.is_file()
    assert "<score-partwise" in ei.value.staged_musicxml.read_text(encoding="utf-8")


def test_prune_old_jobs_keeps_newest_three(tmp_path, pdf):
    import os
    from pdf2musescore.pipeline import _prune_old_jobs

    work_root = tmp_path / "work"
    work_root.mkdir()
    dirs = []
    for i in range(5):
        d = work_root / f"job-2026010{i}-000000-1"
        d.mkdir()
        (d / "page_001.png").write_bytes(b"png")
        os.utime(d, (1000 + i * 100, 1000 + i * 100))
        dirs.append(d)

    removed = _prune_old_jobs(work_root, keep=3)
    assert len(removed) == 2
    remaining = sorted(p.name for p in work_root.iterdir())
    assert remaining == [d.name for d in dirs[-3:]]

    # Successful conversion also runs prune and cleans up its own temp work dir
    (work_root / "job-20260109-000000-1").mkdir()
    os.utime(work_root / "job-20260109-000000-1", (2000, 2000))
    p, _ = make(tmp_path)
    p.convert(pdf, tmp_path / "ok.mscz")
    assert len(list(work_root.iterdir())) == 3


def test_pipeline_ensures_missing_models_and_maps_download_error(tmp_path, pdf):
    from pdf2musescore.model_store import ModelDownloadError, ModelStatus

    messages: list[str] = []

    class _DownloadingManager:
        def __init__(self, fail=False):
            self.fail = fail
            self.ensure_calls = 0

        def status(self):
            return ModelStatus(ready=False, missing=("homr",), homr_dir=tmp_path, ocr_dir=tmp_path)

        @staticmethod
        def is_downloading():
            return True

        def ensure(self, progress=None, is_cancelled=lambda: False):
            self.ensure_calls += 1
            if progress:
                progress(90_000_000, 180_000_000)
            if self.fail:
                raise ModelDownloadError("timeout")
            return ModelStatus(ready=True, missing=(), homr_dir=tmp_path, ocr_dir=tmp_path)

    mgr_ok = _DownloadingManager(fail=False)
    p = Pipeline(
        AppConfig(work_dir=tmp_path / "work"),
        progress=lambda pct, msg: messages.append(msg),
        ensure=lambda spec, cfg, confirm: Path("ms.exe"),
        engine_factory=lambda dpi, cb, pages_spec=None, is_cancelled=None: FakeEngine(cb=cb),
        exporter_factory=FakeExporter,
        model_manager=mgr_ok,
    )
    out = p.convert(pdf, tmp_path / "out.mscz")
    assert out.is_file()
    assert mgr_ok.ensure_calls == 1
    assert any("Waiting for AI model download" in m for m in messages)
    assert any("Downloading AI models (one time): 90 of ~180 MB" in m for m in messages)

    mgr_fail = _DownloadingManager(fail=True)
    p_fail = Pipeline(
        AppConfig(work_dir=tmp_path / "work"),
        ensure=lambda spec, cfg, confirm: Path("ms.exe"),
        engine_factory=lambda dpi, cb, pages_spec=None, is_cancelled=None: FakeEngine(cb=cb),
        exporter_factory=FakeExporter,
        model_manager=mgr_fail,
    )
    with pytest.raises(ConversionError, match="internet connection") as ei:
        p_fail.convert(pdf, tmp_path / "fail.mscz")
    assert "ModelDownloadError: timeout" in ei.value.detail


def test_pipeline_logs_low_memory_warning(monkeypatch, tmp_path, pdf, caplog):
    import pdf2musescore.diagnostics as diag

    gib = 1024**3
    monkeypatch.setattr(diag, "get_memory_status", lambda: (4 * gib, int(1.2 * gib), 70))
    p, _ = make(tmp_path)
    with caplog.at_level("WARNING", logger="pdf2musescore.pipeline"):
        p.convert(pdf, tmp_path / "lowram.mscz")
    assert "Low available memory: 1.2 GB" in caplog.text
    assert "200" in caplog.text


def test_default_engine_branch_and_options_error(tmp_path, pdf, monkeypatch):
    from pdf2musescore.options import ConversionOptions, OptionsError
    import pdf2musescore.pipeline as pl_mod

    p = Pipeline(
        AppConfig(work_dir=tmp_path / "work"),
        ensure=lambda spec, cfg, confirm: Path("ms.exe"),
        exporter_factory=FakeExporter,
    )
    monkeypatch.setattr(
        pl_mod,
        "_default_engine_factory",
        lambda dpi, cb, pages_spec=None, is_cancelled=None, options=None: FakeEngine(cb=cb, pages_spec=pages_spec),
    )
    p.engine_factory = pl_mod._default_engine_factory
    opts = ConversionOptions(render_dpi=350, preprocess_mode="faded", transpose_semitones=2)
    out = p.convert(pdf, tmp_path / "out.mscz", options=opts)
    assert out.is_file()

    # OptionsError raised inside convert is mapped to ConversionError
    p_err, _ = make(tmp_path, engine=FakeEngine(exc=OptionsError("bad option value")))
    with pytest.raises(ConversionError, match="bad option value"):
        p_err.convert(pdf, tmp_path / "o.mscz")


def test_default_factories():
    from pdf2musescore.options import ConversionOptions
    p = Pipeline(AppConfig())
    eng = p.engine_factory(
        300, None, "1-2", lambda: False,
        ConversionOptions(render_dpi=400, preprocess_mode="faded", deskew=True, segnet_step_size=240, min_notehead_size=3),
    )
    assert eng.dpi == 400 and eng.pages_spec == "1-2" and eng.preprocess_mode == "faded" and eng.deskew is True
    assert eng.full_score is False
    eng_fs = p.engine_factory(
        500, None, "4-6", lambda: False,
        ConversionOptions(render_dpi=500, full_score=True, full_score_target_width=4000),
    )
    assert eng_fs.full_score is True and eng_fs.full_score_target_width == 4000
    assert p.confirm("x") is False
    p.progress(1, "x")


def test_pipeline_full_score_routes_to_fullscore_merge(tmp_path, pdf, monkeypatch):
    import xml.etree.ElementTree as ET
    import pdf2musescore.pipeline as pl_mod
    from pdf2musescore.fullscore.align import PageSidecar, write_page_sidecar
    from pdf2musescore.fullscore.instruments import InstrumentLabel
    from pdf2musescore.options import ConversionOptions

    class _FullScoreFakeEngine(OmrEngine):
        def __init__(self, staff_cb=None):
            self.staff_cb = staff_cb

        def recognize(self, _pdf, out_dir):
            out_dir.mkdir(parents=True, exist_ok=True)
            if self.staff_cb:
                self.staff_cb(1, 1, 1, 2)
            xml_path = out_dir / "page_004.musicxml"
            root = score(2, parts=2)
            for p in root.findall("part"):
                a = p.find("./measure/attributes")
                t = ET.SubElement(a, "time")
                ET.SubElement(t, "beats").text = "4"
                ET.SubElement(t, "beat-type").text = "4"
            ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)
            write_page_sidecar(
                PageSidecar(
                    4, 2, [100.0, 200.0], [0.0, 1.0],
                    [InstrumentLabel("Flute", "Fl."), InstrumentLabel("Percussion 1", "Perc. 1")],
                ),
                xml_path,
            )
            return [xml_path]

    messages: list[str] = []
    monkeypatch.setattr(
        pl_mod,
        "_default_engine_factory",
        lambda dpi, cb, pages_spec=None, is_cancelled=None, options=None, staff_cb=None: _FullScoreFakeEngine(staff_cb),
    )
    p = Pipeline(
        AppConfig(work_dir=tmp_path / "work"),
        progress=lambda _pct, msg: messages.append(msg),
        ensure=lambda spec, cfg, confirm: Path("ms.exe"),
        engine_factory=pl_mod._default_engine_factory,
        exporter_factory=FakeExporter,
    )
    out = p.convert(
        pdf,
        tmp_path / "Symphony.musicxml",
        options=ConversionOptions(render_dpi=500, full_score=True),
    )
    assert out.is_file()
    root = ET.parse(out).getroot()
    assert root.findtext("./part-list/score-part[@id='P1']/part-name") == "Flute"
    assert root.findtext("./part-list/score-part[@id='P2']/midi-instrument/midi-channel") == "10"
    assert any("staff 1/2" in m for m in messages)
    assert any("full-score page(s)" in m for m in messages)


def test_batch_discovery_and_collision_helpers(tmp_path):
    from pdf2musescore.pipeline import discover_supported_files, natural_sort_key, resolve_unique_output_path

    assert discover_supported_files(tmp_path / "missing") == ([], 0)

    folder = tmp_path / "parts"
    folder.mkdir()
    (folder / "sub").mkdir()
    for name in ("part10.pdf", "part2.png", "part1.JPG", "notes.txt", "readme.docx"):
        (folder / name).write_bytes(b"data")

    found, skipped = discover_supported_files(folder)
    assert [p.name for p in found] == ["part1.JPG", "part2.png", "part10.pdf"]
    assert skipped == 2
    assert natural_sort_key(Path("Part2.pdf")) < natural_sort_key(Path("part10.pdf"))

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "Flute.mscz").write_text("existing")
    reserved: set[str] = set()
    p1 = resolve_unique_output_path(out_dir, "Flute", "mscz", reserved=reserved)
    p2 = resolve_unique_output_path(out_dir, "Flute", ".mscz", reserved=reserved)
    p3 = resolve_unique_output_path(out_dir, "   ", ".musicxml", reserved=reserved)
    assert p1.name == "Flute (2).mscz"
    assert p2.name == "Flute (3).mscz"
    assert p3.name == "score.musicxml"


def test_convert_batch_separate_success_collision_and_single_preflight(tmp_path):
    import xml.etree.ElementTree as ET
    from pdf2musescore.options import ConversionOptions

    src_a = tmp_path / "dir_a" / "Flute.pdf"
    src_b = tmp_path / "dir_b" / "Flute.pdf"
    src_c = tmp_path / "dir_b" / "Trumpet.png"
    for p, content in ((src_a, b"%PDF"), (src_b, b"%PDF"), (src_c, b"PNG")):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)

    out_dir = tmp_path / "out"
    events: list[tuple[int, str, str, str | None]] = []
    messages: list[str] = []
    p, seen = make(tmp_path)
    p.progress = lambda _pct, msg: messages.append(msg)

    res = p.convert_batch(
        [src_a, src_b, src_c],
        output_dir=out_dir,
        output_format=".mscz",
        options=ConversionOptions(transpose_semitones=2),
        item_callback=lambda idx, src, status, out_p, _err: events.append(
            (idx, src.name, status, out_p.name if out_p else None)
        ),
    )

    assert seen == ["MuseScore"]  # preflight checked once
    assert res.total == 3 and len(res.succeeded) == 3 and not res.failed and not res.cancelled
    assert [it.output.name for it in res.succeeded] == ["Flute.mscz", "Flute (2).mscz", "Trumpet.mscz"]
    assert all(it.output.is_file() for it in res.succeeded)
    assert any("File 1 of 3 (Flute.pdf)" in m for m in messages)
    assert events[0] == (0, "Flute.pdf", "converting", None)
    assert events[1] == (0, "Flute.pdf", "done", "Flute.mscz")

    # MusicXML output format skips MuseScore entirely and applies per-file title
    xml_out = tmp_path / "out_xml"
    res_xml = p.convert_batch([src_a, src_c], output_dir=xml_out, output_format="musicxml")
    assert len(res_xml.succeeded) == 2
    assert ET.parse(xml_out / "Trumpet.musicxml").findtext("work/work-title") == "Trumpet"


def test_convert_batch_separate_failure_isolation_and_no_self_pruning(tmp_path):
    p_ok1 = tmp_path / "a.pdf"
    p_bad = tmp_path / "b.pdf"
    p_missing = tmp_path / "missing.pdf"
    p_unsupported = tmp_path / "notes.txt"
    p_ok2 = tmp_path / "c.pdf"
    for p in (p_ok1, p_bad, p_ok2):
        p.write_bytes(b"%PDF")
    p_unsupported.write_text("hi")

    class _SelectiveEngine(OmrEngine):
        def recognize(self, pdf, out_dir):
            if pdf.read_bytes() == b"%BAD":
                raise OmrError("unreadable scan")
            out_dir.mkdir(parents=True, exist_ok=True)
            return [write_mxl(score(1), out_dir / "p1.mxl")]

    p_bad.write_bytes(b"%BAD")
    p, _ = make(tmp_path, engine=_SelectiveEngine())
    out_dir = tmp_path / "out"
    res = p.convert_batch([p_ok1, p_bad, p_missing, p_unsupported, p_ok2], output_dir=out_dir)

    assert [it.status for it in res.items] == ["done", "failed", "failed", "failed", "done"]
    assert len(res.succeeded) == 2 and len(res.failed) == 3
    assert (out_dir / "a.mscz").is_file() and (out_dir / "c.mscz").is_file()
    assert "could not be read" in res.items[1].error.user_message
    assert "Could not find file" in res.items[2].error.user_message
    assert "Unsupported input file" in res.items[3].error.user_message
    # Failed item work directory preserved for diagnosis
    assert any("item002" in d.name for d in (tmp_path / "work").iterdir())


def test_convert_batch_separate_abort_mid_run(tmp_path):
    files = []
    for name in ("p1.pdf", "p2.pdf", "p3.pdf"):
        fp = tmp_path / name
        fp.write_bytes(b"%PDF")
        files.append(fp)

    cancelled_flag = [False]

    class _AbortOnSecondEngine(OmrEngine):
        def __init__(self):
            self.calls = 0

        def recognize(self, pdf, out_dir):
            self.calls += 1
            if self.calls == 2:
                cancelled_flag[0] = True
                raise CancelledError("aborted")
            out_dir.mkdir(parents=True, exist_ok=True)
            return [write_mxl(score(1), out_dir / "p1.mxl")]

    p, _ = make(tmp_path, engine=_AbortOnSecondEngine(), is_cancelled=lambda: cancelled_flag[0])
    out_dir = tmp_path / "out"
    res = p.convert_batch(files, output_dir=out_dir)
    assert res.cancelled is True
    assert [it.status for it in res.items] == ["done", "cancelled", "cancelled"]
    assert (out_dir / "p1.mscz").is_file()
    assert not (out_dir / "p2.mscz").exists()

    # Immediate cancel during preflight raises CancelledError; cancel after preflight marks items cancelled
    p_imm, _ = make(tmp_path, is_cancelled=lambda: True)
    with pytest.raises(CancelledError):
        p_imm.convert_batch(files[:2], output_dir=out_dir, output_format=".musicxml")
    calls = [0]

    def _cancel_after_preflight():
        calls[0] += 1
        return calls[0] >= 2

    p_loop, _ = make(tmp_path, is_cancelled=_cancel_after_preflight)
    res_loop = p_loop.convert_batch(files[:2], output_dir=tmp_path / "out2", output_format=".musicxml")
    assert res_loop.cancelled is True
    assert [it.status for it in res_loop.items] == ["cancelled", "cancelled"]


def test_convert_batch_chained_preserves_order_and_applies_options(tmp_path):
    import xml.etree.ElementTree as ET
    from pdf2musescore.options import ConversionOptions

    z_file = tmp_path / "z_first.png"
    a_file = tmp_path / "a_second.pdf"
    z_file.write_bytes(b"PNG")
    a_file.write_bytes(b"%PDF")

    class _PerFilePitchEngine(OmrEngine):
        def __init__(self):
            self.idx = 0

        def recognize(self, _src, out_dir):
            self.idx += 1
            out_dir.mkdir(parents=True, exist_ok=True)
            step = "C" if self.idx == 1 else "G"
            s = score(2)
            for n in s.findall(".//note"):
                pitch = ET.SubElement(n, "pitch")
                ET.SubElement(pitch, "step").text = step
                ET.SubElement(pitch, "octave").text = "4"
            return [write_mxl(s, out_dir / "page_001.mxl")]

    p, seen = make(tmp_path, engine=_PerFilePitchEngine())
    out_xml = tmp_path / "Combined Solo.musicxml"
    res = p.convert_batch(
        [z_file, a_file],
        combine_into_one=True,
        combined_output=out_xml,
        options=ConversionOptions(instrument_name="Clarinet", transpose_semitones=2),
    )
    assert seen == []
    assert res.combine_into_one is True and res.combined_output == out_xml
    assert len(res.succeeded) == 2 and out_xml.is_file()

    parsed = ET.parse(out_xml).getroot()
    assert parsed.findtext("work/work-title") == "Combined Solo"
    # C (+2 -> D) appears before G (+2 -> A) -> z_first stayed before a_second
    assert [el.text for el in parsed.findall(".//note/pitch/step")] == ["D", "D", "A", "A"]
    assert [m.get("number") for m in parsed.findall(".//measure")] == ["1", "2", "3", "4"]
    assert parsed.findtext("./part-list/score-part/part-name") == "Clarinet"

    # Also test .mscz export in chained mode + error keeping work dir & staged_musicxml
    res_mscz = p.convert_batch([z_file, a_file], combine_into_one=True, combined_output=tmp_path / "Combined.mscz")
    assert res_mscz.combined_output.read_text() == "mscz"

    p_exp_err, _ = make(tmp_path, engine=_PerFilePitchEngine(), exporter=lambda exe: FakeExporter(exe, ExportError("boom")))
    with pytest.raises(ConversionError) as ei:
        p_exp_err.convert_batch([z_file, a_file], combine_into_one=True, combined_output=tmp_path / "Fail.mscz")
    assert ei.value.staged_musicxml is not None and ei.value.staged_musicxml.is_file()


def test_convert_batch_validation_and_chained_cancel(tmp_path, pdf):
    from pdf2musescore.options import ConversionOptions

    p, _ = make(tmp_path)
    with pytest.raises(ConversionError, match="No files selected"):
        p.convert_batch([], output_dir=tmp_path / "o")
    with pytest.raises(ConversionError, match="Single Part mode"):
        p.convert_batch([pdf], output_dir=tmp_path / "o", options=ConversionOptions(full_score=True))
    with pytest.raises(ConversionError, match="No output folder"):
        p.convert_batch([pdf], output_dir=None)
    with pytest.raises(ConversionError, match="Unsupported output type"):
        p.convert_batch([pdf], output_dir=tmp_path / "o", output_format=".pdf")
    with pytest.raises(ConversionError, match="No output file"):
        p.convert_batch([pdf], combine_into_one=True, combined_output=None)
    with pytest.raises(ConversionError, match="Unsupported output type"):
        p.convert_batch([pdf], combine_into_one=True, combined_output=tmp_path / "o.pdf")
    with pytest.raises(ConversionError, match="Could not find queued file"):
        p.convert_batch([tmp_path / "missing.pdf"], combine_into_one=True, combined_output=tmp_path / "o.mscz")
    bad = tmp_path / "bad.txt"
    bad.write_text("x")
    with pytest.raises(ConversionError, match="Unsupported input file"):
        p.convert_batch([bad], combine_into_one=True, combined_output=tmp_path / "o.mscz")

    p_cancel, _ = make(tmp_path, is_cancelled=lambda: True)
    with pytest.raises(CancelledError):
        p_cancel.convert_batch([pdf], combine_into_one=True, combined_output=tmp_path / "o.mscz")


def test_map_model_download_error_enospc_permission_and_network() -> None:
    import errno
    from pdf2musescore.model_store import ModelDownloadError
    from pdf2musescore.pipeline import _map_conversion_error

    # Disk full via explicit errno_code=ENOSPC -> is_user_error=True
    err_enospc = _map_conversion_error(
        ModelDownloadError("no space left", errno_code=errno.ENOSPC),
        "ModelDownloadError: no space left",
        "Downloading AI models",
    )
    assert err_enospc.is_user_error is True
    assert "free disk space" in err_enospc.user_message.lower()

    # Disk full via Windows ERROR_DISK_FULL (winerror=112) on __cause__ -> is_user_error=True
    win_disk_full = OSError("disk full")
    win_disk_full.winerror = 112
    exc_win = ModelDownloadError("write failed")
    exc_win.__cause__ = win_disk_full
    err_win = _map_conversion_error(exc_win, "ModelDownloadError: write failed", "Downloading AI models")
    assert err_win.is_user_error is True
    assert "free disk space" in err_win.user_message.lower()

    # PermissionError via errno_code=EACCES and via __cause__ -> permission message
    err_perm_code = _map_conversion_error(
        ModelDownloadError("access denied", errno_code=errno.EACCES),
        "ModelDownloadError: access denied",
        "Downloading AI models",
    )
    assert err_perm_code.is_user_error is False
    assert "folder permissions" in err_perm_code.user_message.lower()

    exc_perm_cause = ModelDownloadError("cannot write")
    exc_perm_cause.__cause__ = PermissionError(errno.EACCES, "Permission denied")
    err_perm_cause = _map_conversion_error(exc_perm_cause, "ModelDownloadError: cannot write", "Downloading AI models")
    assert err_perm_cause.is_user_error is False
    assert "folder permissions" in err_perm_cause.user_message.lower()

    # Network / DNS failure -> internet/firewall/DNS message
    err_net = _map_conversion_error(
        ModelDownloadError("URLError: [Errno 11004] getaddrinfo failed"),
        "ModelDownloadError: URLError: [Errno 11004] getaddrinfo failed",
        "Downloading AI models",
    )
    assert err_net.is_user_error is False
    assert "internet connection" in err_net.user_message.lower()
    assert "dns" in err_net.user_message.lower()

    err_ssl = _map_conversion_error(
        ModelDownloadError("SSL certificate verification failed", is_ssl_error=True),
        "ModelDownloadError: SSL",
        "Downloading AI models...",
    )
    assert err_ssl.is_user_error is False
    assert "ssl certificate" in err_ssl.user_message.lower()
    assert "system clock" in err_ssl.user_message.lower()


def test_map_install_error_cancelled_and_failed() -> None:
    from pdf2musescore.deps import InstallError
    from pdf2musescore.pipeline import ConversionError, _map_conversion_error

    cancelled_err = _map_conversion_error(
        InstallError("Could not install MuseScore", returncode=3221225786, cancelled=True),
        "InstallError: Could not install MuseScore",
        "Installing MuseScore",
    )
    assert isinstance(cancelled_err, ConversionError)
    assert cancelled_err.is_user_error is True
    assert "cancelled" in cancelled_err.user_message.lower()
    assert "musescore.org" in cancelled_err.user_message
    assert ".musicxml" in cancelled_err.user_message

    failed_err = _map_conversion_error(
        InstallError("Could not install MuseScore", returncode=1, cancelled=False),
        "InstallError: Could not install MuseScore",
        "Installing MuseScore",
    )
    assert isinstance(failed_err, ConversionError)
    assert failed_err.is_user_error is False
    assert "Installing" in failed_err.user_message
    assert "musescore.org" in failed_err.user_message
    assert ".musicxml" in failed_err.user_message

