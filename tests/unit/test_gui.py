import gc
import logging
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import pytest
from PIL import Image

from pdf2musescore.config import AppConfig
from pdf2musescore.engines.homr_engine import CancelledError
from pdf2musescore.gui import BATCH_TOOLTIPS, PRESET_TOOLTIPS, App, get_preset_tooltip
from pdf2musescore.options import ConversionOptions
from pdf2musescore.pipeline import BatchItemResult, BatchResult, ConversionError
from pdf2musescore.preferences import UserPreferences, save_preferences
from pdf2musescore.updater import UpdateError, UpdateInfo


class FakePipeline:
    behaviour = "ok"
    last_pages_spec = None
    last_options = None
    last_batch_call = None
    staged_xml_path = None

    def __init__(self, config, confirm, progress, is_cancelled=lambda: False, model_manager=None):
        self.confirm, self.progress, self.is_cancelled = confirm, progress, is_cancelled
        self.model_manager = model_manager

    def convert_batch(
        self,
        sources,
        *,
        output_dir=None,
        output_format=".mscz",
        combine_into_one=False,
        combined_output=None,
        options=None,
        item_callback=None,
    ):
        FakePipeline.last_batch_call = {
            "sources": list(sources),
            "output_dir": output_dir,
            "output_format": output_format,
            "combine_into_one": combine_into_one,
            "combined_output": combined_output,
            "options": options,
        }
        self.progress(50, "batch working")
        if self.behaviour == "abort" or self.is_cancelled():
            if not combine_into_one and sources:
                items = [BatchItemResult(source=sources[0], output=Path(output_dir or ".") / f"{sources[0].stem}{output_format}", status="done")]
                items.extend(BatchItemResult(source=s, status="cancelled") for s in sources[1:])
                return BatchResult(items=tuple(items), combine_into_one=False, output_dir=output_dir, cancelled=True)
            raise CancelledError("aborted")
        if self.behaviour == "error":
            raise ConversionError("friendly batch error", detail="OmrError: bad batch", stage="Batch")
        if self.behaviour == "user_error":
            raise ConversionError(
                "No sheet music was found in this image.",
                detail="OmrError: No staffs found",
                stage="Reading music",
                is_user_error=True,
            )
        if self.behaviour == "crash":
            raise RuntimeError("batch boom")
        if combine_into_one:
            for idx, src in enumerate(sources):
                if item_callback:
                    item_callback(idx, src, "converting", None, None)
                    item_callback(idx, src, "done", combined_output, None)
            items = tuple(BatchItemResult(source=s, output=combined_output, status="done") for s in sources)
            return BatchResult(
                items=items,
                combine_into_one=True,
                output_dir=Path(combined_output).parent,
                combined_output=Path(combined_output),
            )
        items = []
        for idx, src in enumerate(sources):
            if item_callback:
                item_callback(idx, src, "converting", None, None)
            if self.behaviour == "partial_fail" and idx == 1:
                err = ConversionError("Could not read page", detail="OmrError: blur", stage="Reading")
                items.append(BatchItemResult(source=src, status="failed", error=err))
                if item_callback:
                    item_callback(idx, src, "failed", None, err.user_message)
            else:
                out_p = Path(output_dir) / f"{src.stem}{output_format}"
                items.append(BatchItemResult(source=src, output=out_p, status="done"))
                if item_callback:
                    item_callback(idx, src, "done", out_p, None)
        return BatchResult(items=tuple(items), combine_into_one=False, output_dir=output_dir)

    def convert(self, pdf, out, pages_spec=None, options=None):
        FakePipeline.last_pages_spec = pages_spec
        FakePipeline.last_options = options
        self.progress(50, "half")
        logging.getLogger("pdf2musescore.test").info("working")
        logging.getLogger("pdf2musescore.test").debug("trace detail")
        if self.behaviour == "abort" or self.is_cancelled():
            raise CancelledError("aborted")
        if self.behaviour == "confirm":
            if not self.confirm("Install?"):
                raise ConversionError("declined")
        elif self.behaviour == "error":
            raise ConversionError("friendly message", detail="OmrError: bad scan", stage="Reading music")
        elif self.behaviour == "user_error":
            raise ConversionError(
                "No sheet music was found in this image.",
                detail="OmrError: No staffs found",
                stage="Reading music",
                is_user_error=True,
            )
        elif self.behaviour == "export_error":
            raise ConversionError(
                "MuseScore could not save the file.",
                detail="ExportError: MuseScore export failed (code 1320): err: [2009] Incomplete measure",
                stage="Saving MuseScore file...",
                staged_musicxml=FakePipeline.staged_xml_path,
                musescore_error="err: [2009] Incomplete measure",
            )
        elif self.behaviour == "crash":
            raise RuntimeError("boom")
        return out


def close_app(app):
    if app.worker is not None and app.worker.is_alive():
        app.worker.join(timeout=2)
    if getattr(app, "_report_thread", None) is not None and app._report_thread.is_alive():
        app._report_thread.join(timeout=2)
    if getattr(app, "update_thread", None) is not None and app.update_thread.is_alive():
        app.update_thread.join(timeout=2)
    if getattr(app, "model_thread", None) is not None and app.model_thread.is_alive():
        app.model_thread.join(timeout=2)
    app.destroy()
    for name in list(app.__dict__):
        if name.endswith("_var"):
            delattr(app, name)
    gc.collect()


@pytest.fixture
def calls():
    return {
        "error": [],
        "info": [],
        "yesno": [],
        "open": [],
        "open_file": [],
        "reveal": [],
        "launch": [],
        "url": [],
        "exit": [],
        "flash": [],
    }


def make_app(
    root,
    calls,
    tmp_path,
    open_path="C:/x/song.pdf",
    open_many_paths=None,
    save_path="C:/x/song.mscz",
    dir_path=None,
    yes=True,
    musescore=True,
    page_counter=lambda p: 4,
    check_updates=False,
    engine_version="0.7.1",
    update_checker=None,
    installer_downloader=None,
    theme=None,
    prefs_path=None,
    bug_report_url="",
    report_submitter=None,
):
    logging.getLogger("pdf2musescore").setLevel("DEBUG")
    kwargs = {}
    if installer_downloader is not None:
        kwargs["installer_downloader"] = installer_downloader
    if report_submitter is not None:
        kwargs["report_submitter"] = report_submitter
    if open_many_paths is not None:
        kwargs["ask_open_many"] = lambda **k: (calls.__setitem__("open_many_kwargs", k) or open_many_paths)
    if dir_path is not None:
        kwargs["ask_dir"] = lambda **k: (calls.__setitem__("dir_kwargs", k) or dir_path)
    return App(
        root,
        AppConfig(
            log_dir=tmp_path / "logs",
            work_dir=tmp_path / "work",
            check_updates=check_updates,
            bug_report_url=bug_report_url,
        ),
        pipeline_factory=FakePipeline,
        musescore_available=lambda: musescore,
        page_counter=page_counter,
        page_renderer=lambda p, pg, sz: Image.new("RGB", (100, 140), (255, 255, 255)),
        ask_open=lambda **k: (calls.__setitem__("open_kwargs", k) or open_path),
        ask_save=lambda **k: (calls.__setitem__("save_kwargs", k) or save_path),
        ask_yes_no=lambda t, m: (calls["yesno"].append((t, m)) or (yes.pop(0) if isinstance(yes, list) else yes)),
        show_error=lambda t, m: calls["error"].append(m),
        show_info=lambda t, m: calls["info"].append(m),
        open_folder=lambda p: calls["open"].append(p),
        open_file=lambda p: calls["open_file"].append(p),
        reveal_file=lambda p: calls["reveal"].append(p),
        engine_version=engine_version,
        update_checker=update_checker,
        launch_installer=lambda p: calls["launch"].append(p),
        open_url=lambda u: calls["url"].append(u) or True,
        on_exit=lambda: calls["exit"].append(True),
        theme=theme,
        prefs_path=prefs_path or (tmp_path / "preferences.json"),
        flash_taskbar=lambda w: calls["flash"].append(w),
        **kwargs,
    )


def pump(app, root, until, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        app.process_queue()
        root.update()
        if until():
            return
        time.sleep(0.02)
    raise AssertionError("timeout")


def test_initial_state(root, calls, tmp_path):
    probe_calls = []
    app = App(
        root,
        AppConfig(log_dir=tmp_path / "logs", work_dir=tmp_path / "work", check_updates=False),
        musescore_available=lambda: probe_calls.append(1) or True,
        engine_version="0.7.1",
        prefs_path=tmp_path / "preferences.json",
    )
    assert app.theme_name == "dark"
    assert len(probe_calls) == 1
    assert str(app.convert_btn["state"]) == "disabled"
    assert str(app.abort_btn["state"]) == "disabled"
    assert app.credit_label.cget("text") == "By Tomer Mayost"
    assert "MuseScore detected" in app.ms_badge_lbl.cget("text")
    assert "(homr 0.7.1)" in root.title()
    assert "By Tomer Mayost" not in root.title()
    assert not hasattr(app, "title_var")
    assert app.advanced_section.is_expanded is False
    assert app.log_section.is_expanded is False
    assert app.part_options_section.is_expanded is False
    assert not app._pages_row.winfo_manager()
    assert not app.abort_btn.winfo_manager()
    assert not app.progress.winfo_manager()
    assert str(app.load_btn.cget("style")) == "CompactPrimary.TButton"
    assert app.load_btn.cget("text") == "Load File..."
    assert not app.result_banner.winfo_manager()
    app.on_convert()  # no pdf -> no-op
    app.on_open_result()  # no output yet -> no-op
    app.on_reveal_result()  # no output yet -> no-op
    close_app(app)


def test_options_presets_stepper_theme_and_validation(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path)
    app.on_load()

    # Hover tooltips exist and show/hide cleanly
    assert "render_dpi" in app.tooltips and "pages" in app.tooltips and "keep_line_breaks" in app.tooltips
    assert "title_override" not in app.tooltips
    dpi_tip = app.tooltips["render_dpi"]
    dpi_tip.show()
    dpi_tip.show()
    assert dpi_tip.tip_window is not None
    dpi_tip.hide()
    assert dpi_tip.tip_window is None

    # One-click scan presets update engine vars cleanly without duplicating preset name in badge
    app.apply_preset("faded")
    assert app.preset_badge_var.get() == ""
    assert str(app.preset_buttons["faded"].cget("style")) == "PresetActive.TButton"
    assert app.dpi_var.get() == "400"
    assert app.preprocess_var.get() == "faded"
    assert app.deskew_var.get() is True
    assert app.advanced_section.badge_lbl.cget("text") == "Customized"

    app.apply_preset("photo")
    assert app.preset_badge_var.get() == ""
    assert str(app.preset_buttons["photo"].cget("style")) == "PresetActive.TButton"
    assert app.preprocess_var.get() == "binarize"

    # Manual tweak switches preset badge to Custom
    app.dpi_var.set("420")
    assert app.preset_badge_var.get() == "Custom"

    # Transpose stepper + live label
    app.step_transpose(1)
    assert app.transpose_var.get() == "+1"
    assert "+1" in app.transpose_hint_var.get()
    app.transpose_var.set("bad")
    assert "Enter integer" in app.transpose_hint_var.get()
    app.step_transpose(-2)
    assert app.transpose_var.get() == "-2"

    # Reset restores Clean PDF preset & removes Customized badge
    app.on_reset_options()
    assert app.keep_breaks_var.get() is False
    assert app.preset_badge_var.get() == ""
    assert str(app.preset_buttons["clean"].cget("style")) == "PresetActive.TButton"
    assert not app.advanced_section.badge_lbl.winfo_manager()
    assert app.collect_options() == ConversionOptions()

    # Custom full options collection
    app.dpi_var.set("400")
    app.preprocess_var.set("faded")
    app.deskew_var.set(True)
    app.step_size_var.set("240")
    app.min_notehead_var.set("3")
    app.keep_breaks_var.set(True)
    app.transpose_var.set("+2")
    app.clef_var.set("bass")
    app.instrument_var.set("Trombone")
    assert app.collect_options() == ConversionOptions(
        render_dpi=400,
        preprocess_mode="faded",
        deskew=True,
        segnet_step_size=240,
        min_notehead_size=3,
        transpose_semitones=2,
        clef_override="bass",
        instrument_name="Trombone",
        keep_line_breaks=True,
    )

    # Dark (default) <-> Light theme switch
    assert app.theme_name == "dark"
    assert "Light" in app.theme_btn.cget("text")
    app.toggle_theme()
    assert app.theme_name == "light"
    assert "Dark" in app.theme_btn.cget("text")
    app.toggle_theme()
    assert app.theme_name == "dark"

    # Invalid integer fields trigger friendly error popup on_convert
    for var, bad in (
        (app.dpi_var, "abc"),
        (app.step_size_var, "xyz"),
        (app.min_notehead_var, "bad"),
        (app.transpose_var, "notint"),
        (app.dpi_var, "999"),
    ):
        app.on_reset_options()
        var.set(bad)
        app.on_convert()
        assert calls["error"]
        calls["error"].clear()
    close_app(app)


def test_load_preview_pages_and_convert_with_inline_banner(root, calls, tmp_path):
    FakePipeline.behaviour = "ok"
    app = make_app(root, calls, tmp_path)
    app.on_load()
    assert app.file_var.get() == "song.pdf (4 pages)"
    assert str(app.convert_btn["state"]) == "normal"
    assert "Converting all 4 pages" in app.pages_feedback_var.get()

    # Clicking page picker adds page 1, navigating & picking page 2 builds range "1-2"
    app._on_toggle_preview_page(1)
    assert app.pages_var.get() == "1"
    assert "Converting 1 of 4" in app.pages_feedback_var.get()
    app.preview_pane.go_next()
    assert app.preview_pane.current_page == 2
    app._on_toggle_preview_page(2)
    assert app.pages_var.get() == "1-2"

    # Typing an invalid page range shows inline validation error cleanly
    app.pages_var.set("99")
    assert "out of range" in app.pages_feedback_var.get()

    app.pages_var.set("2-3")
    app.transpose_var.set("2")
    app.on_convert()
    assert calls["save_kwargs"]["defaultextension"] == ".mscz"

    # Conversion completes with inline success banner (no modal show_info popup)
    pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
    assert calls["info"] == []
    assert app._last_output == Path("C:/x/song.mscz")
    assert "song.mscz" in app.result_msg_var.get()
    assert app.progress["value"] == 100
    assert app.pct_var.get() == "100%"
    assert FakePipeline.last_pages_spec == "2-3"
    assert FakePipeline.last_options.transpose_semitones == 2
    assert "working" in app.log_text.get("1.0", "end")

    # Quick action buttons trigger open_file / reveal_file
    app.on_open_result()
    app.on_reveal_result()
    assert calls["open_file"] == [str(Path("C:/x/song.mscz"))]
    assert calls["reveal"] == [Path("C:/x/song.mscz")]
    close_app(app)


def test_shortcuts_and_log_badges(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path, open_path="", save_path="")
    fake_evt = type("E", (), {"widget": app})()
    app._on_shortcut_load(fake_evt)  # open_path="" cancels load cleanly

    # Simulate loaded PDF -> Right/Left arrow shortcuts flip preview pages when focus is not an Entry
    app.pdf = tmp_path / "score.pdf"
    app.total_pages = 3
    app.preview_pane.set_pdf(app.pdf, 3)
    assert app._on_shortcut_page(fake_evt, +1) == "break"
    assert app.preview_pane.current_page == 2
    assert app._on_shortcut_page(fake_evt, -1) == "break"
    assert app.preview_pane.current_page == 1

    # Arrow keys are ignored when inside an Entry/Combobox so text cursor movement works
    entry_evt = type("E", (), {"widget": app.pages_entry})()
    assert app._on_shortcut_page(entry_evt, +1) is None

    # Warning/error logs display independent filter pills and color tags
    app.q.put(("log", (logging.WARNING, "12:00:00 WARNING: mild issue")))
    app.process_queue()
    assert app.log_warn_pill.winfo_manager()
    assert "1 warning" in app.log_warn_pill.cget("text")
    assert not app.log_err_pill.winfo_manager()
    app.q.put(("log", (logging.ERROR, "12:00:01 ERROR: serious issue")))
    app.process_queue()
    assert app.log_warn_pill.winfo_manager()
    assert app.log_err_pill.winfo_manager()
    assert "1 error" in app.log_err_pill.cget("text")
    app.q.put(("log", "plain string message"))
    app.process_queue()
    assert "plain string message" in app.log_text.get("1.0", "end")

    # Busy guard prevents shortcuts/actions from re-entering
    app._busy = True
    assert app._on_shortcut_load(fake_evt) is None
    assert app._on_shortcut_convert(fake_evt) is None
    assert app._on_shortcut_abort(fake_evt) == "break"
    app._busy = False
    assert app._on_shortcut_abort(fake_evt) is None
    assert app._on_shortcut_convert(fake_evt) == "break"
    close_app(app)


def test_load_page_counter_error_fallback(root, calls, tmp_path, caplog):
    def bad_counter(p):
        raise ValueError("bad pdf")

    app = make_app(root, calls, tmp_path, page_counter=bad_counter)
    with caplog.at_level("WARNING", logger="pdf2musescore.gui"):
        app.on_load()
    assert app.file_var.get() == "song.pdf"
    assert app.preview_pane.total_pages == 1
    assert "Could not count pages" in caplog.text
    assert "ValueError: bad pdf" in caplog.text
    close_app(app)


def test_abort_conversion(root, calls, tmp_path):
    FakePipeline.behaviour = "abort"
    app = make_app(root, calls, tmp_path)
    app.on_load()
    app.on_abort()
    assert app._cancel_event.is_set()
    app.on_convert()
    pump(app, root, lambda: "aborted by user" in app.status_var.get())
    assert calls["error"] == []
    assert app.progress["value"] == 0
    close_app(app)


def test_xml_default_when_no_musescore(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path, save_path="", musescore=False)
    assert "MusicXML" in app.convert_btn.cget("text")
    assert "MusicXML export mode" in app.ms_badge_lbl.cget("text")
    app.on_load()
    app.on_convert()  # cancelled save
    assert calls["save_kwargs"]["defaultextension"] == ".musicxml"
    assert app.worker is None
    close_app(app)


def test_load_cancelled(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path, open_path="")
    app.on_load()
    assert app.pdf is None
    close_app(app)


@pytest.mark.parametrize(
    "behaviour,yes,expected_parts",
    [
        ("error", True, ["friendly message", "OmrError: bad scan", "Fingerprint:"]),
        ("crash", True, ["Unexpected error.", "RuntimeError: boom", "Fingerprint:"]),
        ("confirm", False, ["declined", "Fingerprint:"]),
    ],
)
def test_errors_auto_expand_log(root, calls, tmp_path, behaviour, yes, expected_parts):
    FakePipeline.behaviour = behaviour
    app = make_app(root, calls, tmp_path, yes=yes)
    app.on_load()
    app.log_section.set_expanded(False)
    app.on_convert()
    pump(app, root, lambda: app._error_popup is not None)
    popup = app._error_popup
    assert popup is not None and popup.winfo_exists()
    preview = popup.preview_text.get("1.0", "end")
    for part in expected_parts:
        assert part in preview
    assert popup.save_xml_btn is None
    assert "failed" in app.status_var.get()
    assert app.log_section.is_expanded is True
    close_app(app)


def test_gui_tk_exception_hook_and_drop_error_dialog(root, calls, tmp_path, caplog):
    orig_hook = root.report_callback_exception
    app = make_app(root, calls, tmp_path)
    try:
        # Unhandled UI callback exceptions are routed to logger, expand log drawer, and open dialog
        app.log_section.set_expanded(False)
        with caplog.at_level("ERROR", logger="pdf2musescore.gui"):
            try:
                raise RuntimeError("tk callback boom")
            except RuntimeError:
                import sys

                root.report_callback_exception(*sys.exc_info())
        assert "Unhandled error in UI callback" in caplog.text
        assert "tk callback boom" in caplog.text
        assert app.log_section.is_expanded is True
        pump(app, root, lambda: app._error_popup is not None)
        assert "tk callback boom" in app._error_popup.preview_text.get("1.0", "end")
        app._error_popup.close_btn.invoke()

        # Unexpected exception inside on_drop_files is caught, logged, and opens sanitized diagnostic dialog
        app.load_source = lambda _p: (_ for _ in ()).throw(OSError("unreadable file"))
        bad_pdf = tmp_path / "broken.pdf"
        bad_pdf.write_bytes(b"%PDF")
        with caplog.at_level("ERROR", logger="pdf2musescore.gui"):
            app.on_drop_files([bad_pdf])
        assert "Failed to open dropped file(s)" in caplog.text
        assert app._error_popup is not None
        preview = app._error_popup.preview_text.get("1.0", "end")
        assert "OSError: unreadable file" in preview
        assert "broken.pdf" not in preview
    finally:
        close_app(app)
    assert root.report_callback_exception == orig_hook


def test_gui_model_prefetch_progress_ready_and_error(root, calls, tmp_path):
    from pdf2musescore.model_store import ModelDownloadError, ModelStatus

    class _FakePrefetchManager:
        def __init__(self, should_fail=False):
            self.should_fail = should_fail
            self.calls = 0

        def status(self):
            return ModelStatus(ready=False, missing=("homr",), homr_dir=tmp_path, ocr_dir=tmp_path)

        def ensure(self, progress=None, is_cancelled=lambda: False):
            self.calls += 1
            if progress:
                progress(90_000_000, 180_000_000)
            if self.should_fail:
                raise ModelDownloadError("offline")
            return ModelStatus(ready=True, missing=(), homr_dir=tmp_path, ocr_dir=tmp_path)

    # Ready flow
    mgr_ok = _FakePrefetchManager(should_fail=False)
    app = App(
        root,
        AppConfig(log_dir=tmp_path / "logs", work_dir=tmp_path / "work", check_updates=False),
        musescore_available=lambda: True,
        prefs_path=tmp_path / "prefs_ok.json",
        model_manager=mgr_ok,
        prefetch_models=True,
    )
    try:
        pump(app, root, lambda: mgr_ok.calls == 1 and not app.model_thread.is_alive())
        app.process_queue()
        assert "AI models ready" in app.status_var.get()

        # When PDF is loaded, models_ready restores normal Ready text; when busy, updates are ignored
        app.pdf = tmp_path / "x.pdf"
        app.q.put(("models_progress", (50_000_000, 180_000_000)))
        app.process_queue()
        assert "Downloading AI models" in app.status_var.get()
        app.q.put(("models_ready", None))
        app.process_queue()
        assert "Pick a preset" in app.status_var.get()

        app._busy = True
        app.status_var.set("Converting...")
        app.q.put(("models_progress", (10_000_000, 180_000_000)))
        app.q.put(("models_ready", None))
        app.q.put(("models_error", "ignored"))
        app.process_queue()
        assert app.status_var.get() == "Converting..."
        app._busy = False
    finally:
        close_app(app)

    # Error flow shows non-blocking hint in status bar without error modal
    mgr_err = _FakePrefetchManager(should_fail=True)
    app2 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs", work_dir=tmp_path / "work", check_updates=False),
        musescore_available=lambda: True,
        prefs_path=tmp_path / "prefs_err.json",
        model_manager=mgr_err,
        prefetch_models=True,
        show_error=lambda t, m: calls["error"].append(m),
    )
    try:
        pump(app2, root, lambda: mgr_err.calls == 1 and not app2.model_thread.is_alive())
        app2.process_queue()
        assert "could not be downloaded" in app2.status_var.get()
        assert calls["error"] == []
    finally:
        close_app(app2)


def test_confirm_yes(root, calls, tmp_path):
    FakePipeline.behaviour = "confirm"
    app = make_app(root, calls, tmp_path, yes=True)
    app.on_load()
    app.on_convert()
    pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
    assert "permission" in calls["yesno"][0][1]
    close_app(app)


def test_update_check_offline_quiet(root, calls, tmp_path, caplog):
    def failing_checker(_ver):
        raise OSError("offline")

    with caplog.at_level("WARNING"):
        app = make_app(root, calls, tmp_path, check_updates=True, update_checker=failing_checker)
        pump(app, root, lambda: not app.update_thread.is_alive())
        app.process_queue()
    assert "continuing offline" in caplog.text
    assert calls["error"] == []
    assert calls["yesno"] == []
    assert not app.update_btn.winfo_manager()
    app.on_load()
    assert app.pdf is not None
    close_app(app)


def test_update_available_no_then_yes_downloads_and_launches(root, calls, tmp_path):
    info = UpdateInfo("9.9.9", "https://example.com/pdf2musescore-setup.exe", "https://example.com/rel")
    fake_installer = tmp_path / "pdf2musescore-setup-9.9.9.exe"

    def fake_download(upd, dest_dir, progress=None):
        if progress:
            progress(50, "Downloading...")
        fake_installer.write_bytes(b"MZ")
        return fake_installer

    app = make_app(
        root,
        calls,
        tmp_path,
        check_updates=True,
        yes=[False, True],
        update_checker=lambda _v: info,
        installer_downloader=fake_download,
    )
    pump(app, root, lambda: len(calls["yesno"]) == 1)
    assert app.update_btn.winfo_manager()
    assert "v9.9.9" in app.update_btn.cget("text")
    assert calls["launch"] == []

    app.on_update_clicked()
    pump(app, root, lambda: bool(calls["exit"]))
    assert calls["launch"] == [str(fake_installer)]
    close_app(app)


def test_update_download_error_and_non_exe_url(root, calls, tmp_path):
    info_err = UpdateInfo("9.9.9", "https://example.com/setup.exe", "https://example.com/rel")

    def bad_download(_upd, _dest, progress=None):
        raise UpdateError("connection reset")

    app = make_app(
        root,
        calls,
        tmp_path,
        check_updates=True,
        yes=True,
        update_checker=lambda _v: info_err,
        installer_downloader=bad_download,
    )
    pump(app, root, lambda: app._error_popup is not None)
    assert "connection reset" in app._error_popup.preview_text.get("1.0", "end")
    assert "Update failed" in app.status_var.get()
    assert app.log_section.is_expanded is True
    close_app(app)

    calls["error"].clear()
    calls["yesno"].clear()
    info_web = UpdateInfo("9.9.9", "https://example.com/rel", "https://example.com/rel")
    app2 = make_app(root, calls, tmp_path, check_updates=True, yes=True, update_checker=lambda _v: info_web)
    pump(app2, root, lambda: calls["url"])
    assert calls["url"] == ["https://example.com/rel"]
    close_app(app2)


def test_open_logs(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path)
    app.on_open_logs()
    assert Path(calls["open"][0]).is_dir()
    app._poll()
    close_app(app)


def test_default_musescore_check(root, tmp_path):
    app = App(
        root,
        AppConfig(musescore_path=tmp_path / "none.exe", check_updates=False),
        prefs_path=tmp_path / "preferences.json",
    )
    assert isinstance(app.musescore_available(), bool)
    close_app(app)


def test_preferences_persist_across_restarts(root, calls, tmp_path):
    prefs_file = tmp_path / "prefs" / "preferences.json"
    pdf_dir = tmp_path / "scores"
    pdf_dir.mkdir()
    sample_pdf = pdf_dir / "sonata.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4")

    # Session 1: starts in dark mode, log closed, advanced closed -> change everything & close
    app1 = make_app(root, calls, tmp_path, open_path=str(sample_pdf), prefs_path=prefs_file)
    assert app1.theme_name == "dark"
    assert app1.advanced_section.is_expanded is False
    assert app1.log_section.is_expanded is False

    app1.toggle_theme()
    assert app1.theme_name == "light"
    app1.advanced_section.toggle()
    app1.log_section.toggle()
    app1.apply_preset("faded")
    app1.step_transpose(2)
    app1.clef_var.set("bass")
    app1.instrument_var.set("Cello")
    app1.keep_breaks_var.set(True)
    app1.on_load()

    # Mid-edit invalid values do not crash save_preferences and keep prior valid DPI (350)
    app1.dpi_var.set("abc")
    app1.preprocess_var.set("bogus")
    app1.clef_var.set("bogus")
    app1.save_preferences()
    # Restore valid strings and test close save path
    app1.dpi_var.set("350")
    app1.preprocess_var.set("faded")
    app1.clef_var.set("bass")
    close_app(app1)

    # Session 2: reopen pointing at same prefs file -> light mode, drawers, options & last_dir restored
    app2 = make_app(root, calls, tmp_path, open_path="", prefs_path=prefs_file)
    assert app2.theme_name == "light"
    assert "Dark" in app2.theme_btn.cget("text")
    assert app2.advanced_section.is_expanded is True
    assert app2.log_section.is_expanded is True
    assert app2._last_dir == str(pdf_dir)
    assert app2.collect_options() == ConversionOptions(
        render_dpi=350,
        preprocess_mode="faded",
        deskew=True,
        segnet_step_size=240,
        min_notehead_size=4,
        transpose_semitones=2,
        clef_override="bass",
        instrument_name="Cello",
        keep_line_breaks=True,
    )
    app2.on_load()
    assert calls["open_kwargs"]["initialdir"] == str(pdf_dir)

    # Reset options reverts conversion params while preserving chosen theme ("light")
    app2.on_reset_options()
    close_app(app2)

    app3 = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    assert app3.theme_name == "light"
    assert app3.collect_options() == ConversionOptions()
    close_app(app3)


def test_dual_install_banner_actions_and_dismiss_persistence(root, calls, tmp_path):
    from pdf2musescore.install_detect import (
        MSIX_STORE_URI,
        WINDOWS_INSTALLED_APPS_URI,
        DualInstallNotice,
        InstalledEdition,
    )

    prefs_file = tmp_path / "dual_prefs.json"
    notice_with_store = DualInstallNotice(
        current_kind="standalone",
        current_version="0.4.6",
        other=InstalledEdition(kind="store", version="0.4.3"),
        comparison="current_newer",
        message="Running Standalone .exe v0.4.6, while older Microsoft Store v0.4.3 is also installed.",
        show_store_update=True,
        dismiss_key="standalone:0.4.6|store:0.4.3",
    )

    app1 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs1", work_dir=tmp_path / "work1", check_updates=False),
        musescore_available=lambda: True,
        open_url=lambda u: calls["url"].append(u) or True,
        prefs_path=prefs_file,
        store_mode=False,
        prefetch_models=False,
        dual_install_checker=lambda: notice_with_store,
    )
    try:
        assert app1.edition_badge_lbl is None
        assert app1.dual_install_banner.winfo_manager()
        assert app1.dual_install_store_btn.winfo_manager()
        assert "0.4.3" in app1.dual_install_lbl.cget("text")

        app1.on_open_store_page()
        app1.on_open_installed_apps()
        assert calls["url"] == [MSIX_STORE_URI, WINDOWS_INSTALLED_APPS_URI]

        app1.toggle_theme()
        assert app1.theme_name == "light"

        app1.on_dismiss_dual_install()
        assert not app1.dual_install_banner.winfo_manager()
        assert app1._dismissed_dual_install == "standalone:0.4.6|store:0.4.3"
    finally:
        close_app(app1)

    # Same dismiss_key stays suppressed across restarts
    app2 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs2", work_dir=tmp_path / "work2", check_updates=False),
        musescore_available=lambda: True,
        prefs_path=prefs_file,
        store_mode=False,
        prefetch_models=False,
        dual_install_checker=lambda: notice_with_store,
    )
    try:
        assert not app2.dual_install_banner.winfo_manager()
    finally:
        close_app(app2)

    # Changed versions or show_store_update=False shows banner again without Store button
    notice_same = DualInstallNotice(
        current_kind="standalone",
        current_version="0.4.6",
        other=InstalledEdition(kind="store", version="0.4.6"),
        comparison="same",
        message="Both Standalone .exe (v0.4.6) and Microsoft Store (v0.4.6) are installed.",
        show_store_update=False,
        dismiss_key="standalone:0.4.6|store:0.4.6",
    )
    app3 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs3", work_dir=tmp_path / "work3", check_updates=False),
        musescore_available=lambda: True,
        prefs_path=prefs_file,
        store_mode=False,
        prefetch_models=False,
        dual_install_checker=lambda: notice_same,
    )
    try:
        assert app3.dual_install_banner.winfo_manager()
        assert not app3.dual_install_store_btn.winfo_manager()
    finally:
        close_app(app3)

    # Failing dual_install_checker never crashes startup
    app4 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs4", work_dir=tmp_path / "work4", check_updates=False),
        musescore_available=lambda: True,
        prefs_path=tmp_path / "p4.json",
        prefetch_models=False,
        dual_install_checker=lambda: (_ for _ in ()).throw(RuntimeError("reg fail")),
    )
    try:
        assert not app4.dual_install_banner.winfo_manager()
    finally:
        close_app(app4)


def test_gui_full_score_mode_toggle_presets_busy_validation_and_persistence(root, calls, tmp_path):
    FakePipeline.behaviour = "ok"
    prefs_file = tmp_path / "fs_prefs.json"
    app = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        # Default: Single Part mode
        assert app.full_score_var.get() is False
        assert app.dpi_var.get() == "400"
        assert str(app.instrument_combo["state"]) == "normal"
        assert str(app.full_score_width_entry["state"]) == "disabled"
        assert app.part_options_section.winfo_manager()
        assert not app._full_score_width_frame.winfo_manager()
        assert not app.score_mode_hint_lbl.winfo_manager()

        # Switch to Full Score Mode -> bumps DPI to 500, hides single-part section, shows width
        app.set_score_mode(True)
        assert app.full_score_var.get() is True
        assert app.dpi_var.get() == "500"
        assert str(app.instrument_combo["state"]) == "disabled"
        assert str(app.clef_combo["state"]) == "disabled"
        assert str(app.transpose_entry["state"]) == "disabled"
        assert str(app.full_score_width_entry["state"]) == "normal"
        assert not app.part_options_section.winfo_manager()
        assert app._full_score_width_frame.winfo_manager()
        assert app.score_mode_hint_lbl.winfo_manager()
        assert app.single_part_btn.cget("style") == "Preset.TButton"
        assert app.full_score_btn.cget("style") == "PresetActive.TButton"

        # Step transpose is ignored in Full Score Mode
        app.step_transpose(2)
        assert app.transpose_var.get() == "0"

        # Applying Faded Scan preset preserves 500 DPI in Full Score Mode
        app.apply_preset("faded")
        assert app.dpi_var.get() == "500"
        assert app.preprocess_var.get() == "faded"
        assert app.deskew_var.get() is True
        assert app.preset_badge_var.get() == ""

        # Busy -> idle preserves Full Score disabled state on single-part widgets
        app._set_busy(True)
        assert str(app.full_score_btn["state"]) == "disabled"
        app._set_busy(False)
        assert str(app.full_score_btn["state"]) == "normal"
        assert str(app.instrument_combo["state"]) == "disabled"
        assert str(app.full_score_width_entry["state"]) == "normal"

        # Customize width and verify collect_options + convert
        app.full_score_width_var.set("bad")
        app.on_load()
        app.on_convert()
        assert calls["error"] and "Full Score Width" in calls["error"][-1]
        calls["error"].clear()

        app.full_score_width_var.set("4096")
        opts = app.collect_options()
        assert opts.full_score is True and opts.full_score_target_width == 4096 and opts.render_dpi == 500
        app.on_convert()
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
        assert FakePipeline.last_options.full_score is True
        assert FakePipeline.last_options.full_score_target_width == 4096

        # Switch back to Single Part restores 400 DPI and re-enables single-part widgets
        app.set_score_mode(False)
        assert app.dpi_var.get() == "400"
        assert str(app.instrument_combo["state"]) == "normal"
        assert str(app.clef_combo["state"]) == "readonly"
        assert str(app.full_score_width_entry["state"]) == "disabled"

        # Switch back ON and verify Reset restores everything to Single Part defaults
        app.set_score_mode(True)
        app.on_reset_options()
        assert app.full_score_var.get() is False
        assert app.dpi_var.get() == "400"
        assert app.full_score_width_var.get() == "3840"

        # Set Full Score again so persistence check sees it on next App startup
        app.set_score_mode(True)
        app.full_score_width_var.set("4096")
        app.save_preferences()
    finally:
        close_app(app)

    app2 = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert app2.full_score_var.get() is True
        assert app2.full_score_width_var.get() == "4096"
        assert str(app2.instrument_combo["state"]) == "disabled"
        assert str(app2.full_score_width_entry["state"]) == "normal"
    finally:
        close_app(app2)


def test_gui_activity_log_sticky_bottom_autoscroll(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path)
    try:
        app.log_section.set_expanded(True)
        root.update_idletasks()
        root.update()

        # Populate enough lines to exceed the 4-line text widget viewport -> stays at bottom
        for i in range(30):
            app._append_log((logging.INFO, f"line {i}"))
        root.update_idletasks()
        assert app._is_log_at_bottom() is True
        assert app.log_text.yview()[1] >= 0.999

        # User scrolls up to top -> new log lines must NOT jump back to bottom
        app.log_text.yview_moveto(0.0)
        root.update_idletasks()
        assert app._is_log_at_bottom() is False
        app._append_log((logging.INFO, "new line while reading history"))
        root.update_idletasks()
        assert app.log_text.yview()[0] == 0.0
        assert app._is_log_at_bottom() is False

        # User scrolls back to bottom -> auto-scroll resumes for subsequent lines
        app.log_text.yview_moveto(1.0)
        root.update_idletasks()
        assert app._is_log_at_bottom() is True
        app._append_log((logging.INFO, "tail resumed"))
        root.update_idletasks()
        assert app.log_text.yview()[1] >= 0.999

        # Prior warnings/errors filter pills are cleared when starting a new conversion
        app._append_log((logging.WARNING, "old warning"))
        assert app.log_warn_pill.winfo_manager()
        assert "1 warning" in app.log_warn_pill.cget("text")
        FakePipeline.behaviour = "ok"
        app.start_conversion(tmp_path / "in.pdf", tmp_path / "out.mscz")
        assert app._log_warning_count == 0 and app._log_error_count == 0
        assert not app.log_warn_pill.winfo_manager()
        assert not app.log_err_pill.winfo_manager()
        assert not app.log_all_pill.winfo_manager()
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
    finally:
        close_app(app)


def test_gui_completion_popup_and_taskbar_flash(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path)
    try:
        FakePipeline.behaviour = "ok"
        app.on_load()
        app.on_convert()
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))

        assert len(calls["flash"]) == 1
        assert calls["flash"][0] is root
        popup = app._completion_popup
        assert popup is not None and popup.winfo_exists()
        assert "song.mscz" in " ".join(
            str(w.cget("text"))
            for f in popup.winfo_children()
            for sub in f.winfo_children()
            for w in ([sub] + list(sub.winfo_children()))
            if hasattr(w, "cget") and "text" in w.keys()
        )

        # Theme toggle updates open completion popup cleanly
        app.toggle_theme()
        assert popup.cget("bg") == app.palette.card

        # Open button triggers open_file and closes popup
        popup.open_btn.invoke()
        assert calls["open_file"] == [str(Path("C:/x/song.mscz"))]
        assert app._completion_popup is None

        # Run again -> Reveal button triggers reveal_file and closes popup
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        app._completion_popup.reveal_btn.invoke()
        assert calls["reveal"] == [Path("C:/x/song.mscz")]
        assert app._completion_popup is None

        # Run again -> Close button closes popup; background error flashes taskbar
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        app._completion_popup.close_btn.invoke()
        assert app._completion_popup is None

        # Starting a new conversion closes an existing open popup automatically
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        FakePipeline.behaviour = "error"
        app.on_convert()
        assert app._completion_popup is None
        pump(app, root, lambda: app._error_popup is not None)
        assert len(calls["flash"]) == 5
    finally:
        close_app(app)


def test_gui_error_dialog_actions_save_xml_zip_copy_and_submit(root, calls, tmp_path):
    import zipfile
    from pdf2musescore.bug_report import BugReportError, BugReportResult

    staged_xml = tmp_path / "work" / "score.musicxml"
    staged_xml.parent.mkdir(parents=True, exist_ok=True)
    staged_xml.write_text("<score-partwise><part id='P1'/></score-partwise>", encoding="utf-8")

    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "logs" / "pdf2musescore.log").write_text(
        r"2026-11-25 INFO Converting C:\Users\Alice\Private.pdf" + "\n", encoding="utf-8"
    )

    saved_xml_out = tmp_path / "rescued" / "song.musicxml"
    saved_zip_out = tmp_path / "rescued" / "diag.zip"
    save_answers = [str(tmp_path / "x" / "song.mscz"), str(saved_xml_out), str(saved_zip_out)]

    def fake_ask_save(**k):
        calls["save_kwargs"] = k
        return save_answers.pop(0)

    # 1. Without Worker URL -> Send Bug Report opens pre-filled GitHub Issue URL
    FakePipeline.behaviour = "export_error"
    FakePipeline.staged_xml_path = staged_xml
    app = make_app(
        root,
        calls,
        tmp_path,
        open_path=r"C:\Users\Alice\Private.pdf",
        bug_report_url="",
    )
    app.ask_save = fake_ask_save
    try:
        app.on_load()
        app.on_convert()
        pump(app, root, lambda: app._error_popup is not None)
        popup = app._error_popup
        assert popup is not None and popup.save_xml_btn is not None

        # Preview is sanitized and shows MuseScore 4 error
        preview = popup.preview_text.get("1.0", "end")
        assert "[2009] Incomplete measure" in preview
        assert "Alice" not in preview
        assert "Private.pdf" not in preview

        # User note dynamically updates sanitized preview
        popup.note_text.insert("1.0", "Failed on bar 46")
        popup.refresh_preview()
        assert "Failed on bar 46" in popup.preview_text.get("1.0", "end")

        # Theme toggle updates open error popup cleanly
        app.toggle_theme()
        assert popup.cget("bg") == app.palette.card

        # Copy Report copies sanitized report to clipboard
        popup.copy_btn.invoke()
        assert "Copied" in popup.status_var.get()
        assert "Failed on bar 46" in root.clipboard_get()

        # Save MusicXML anyway copies staged score.musicxml
        popup.save_xml_btn.invoke()
        assert saved_xml_out.is_file()
        assert "<score-partwise>" in saved_xml_out.read_text(encoding="utf-8")

        # Save Diagnostic ZIP (with optional score.musicxml enabled)
        popup.include_xml_var.set(True)
        popup.save_zip_btn.invoke()
        assert saved_zip_out.is_file()
        with zipfile.ZipFile(saved_zip_out) as zf:
            assert {"bug_report.md", "pdf2musescore.log", "score.musicxml"}.issubset(set(zf.namelist()))
            assert "Alice" not in zf.read("pdf2musescore.log").decode("utf-8")

        # Send Bug Report without Worker URL -> opens pre-filled GitHub Issue URL
        popup.send_btn.invoke()
        assert calls["url"] and "github.com/tomermayost/pdf2musescore/issues/new?" in calls["url"][-1]
        assert "Opened pre-filled GitHub Issue" in popup.status_var.get()
        popup.close_btn.invoke()
        assert app._error_popup is None
    finally:
        FakePipeline.staged_xml_path = None
        close_app(app)

    # 2. With Worker URL -> sends in background, handles error fallback, then succeeds and shows clickable link
    calls["url"].clear()
    submit_modes = ["fail", "ok"]
    submitted_payloads = []

    def fake_submit(report, url):
        submitted_payloads.append((report, url))
        if submit_modes.pop(0) == "fail":
            raise BugReportError("HTTP 503: offline")
        return BugReportResult(
            issue_url="https://github.com/tomermayost/pdf2musescore/issues/77",
            issue_number=77,
            duplicate=True,
        )

    FakePipeline.behaviour = "error"
    app2 = make_app(
        root,
        calls,
        tmp_path,
        bug_report_url="https://bugs.example.workers.dev/report",
        report_submitter=fake_submit,
    )
    try:
        app2.on_load()
        app2.on_convert()
        pump(app2, root, lambda: app2._error_popup is not None)
        popup2 = app2._error_popup
        assert popup2 is not None

        # First attempt fails -> shows fallback GitHub button and clicking it opens GitHub URL
        popup2.send_btn.invoke()
        pump(app2, root, lambda: "Could not send automatically" in popup2.status_var.get())
        assert popup2.fallback_gh_btn.winfo_manager()
        popup2.fallback_gh_btn.invoke()
        assert calls["url"] and "github.com/tomermayost/pdf2musescore/issues/new?" in calls["url"][-1]

        # Retry succeeds -> displays clickable Issue link and disables Send button
        popup2.send_btn.invoke()
        pump(app2, root, lambda: "Issue #77" in popup2.status_var.get())
        assert str(popup2.send_btn["state"]) == "disabled"
        assert "issues/77" in popup2.issue_link_btn.cget("text")
        app2.toggle_theme()
        popup2.issue_link_btn.invoke()
        assert calls["url"][-1] == "https://github.com/tomermayost/pdf2musescore/issues/77"
    finally:
        close_app(app2)


def test_gui_previous_crash_banner_and_persistence(root, calls, tmp_path):
    from pdf2musescore.bug_report import BugReportResult

    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    prefs_file = tmp_path / "crash_prefs.json"
    crash_file = log_dir / "crash.log"

    # Clean header-only crash.log -> no banner
    crash_file.write_text("\n=== 2026-11-25T20:00:00 pdf2musescore 0.4.7 pid=12345 ===\n", encoding="utf-8")
    app_clean = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert not app_clean.crash_banner.winfo_manager()
    finally:
        close_app(app_clean)

    # Real prior crash -> shows banner, Report Previous Crash opens dialog, sending dismisses & persists
    crash_file.write_text(
        "\n=== 2026-11-25T20:05:00 pdf2musescore 0.4.7 pid=12345 ===\n"
        "Windows fatal exception: access violation\n",
        encoding="utf-8",
    )
    app_crash = make_app(
        root,
        calls,
        tmp_path,
        prefs_path=prefs_file,
        bug_report_url="https://bugs.example.workers.dev/report",
        report_submitter=lambda _r, _u: BugReportResult(
            issue_url="https://github.com/tomermayost/pdf2musescore/issues/88",
            issue_number=88,
            duplicate=False,
        ),
    )
    try:
        assert app_crash.crash_banner.winfo_manager()
        assert "2026-11-25 20:05:00" in app_crash.crash_banner_lbl.cget("text")
        app_crash.crash_report_btn.invoke()
        assert app_crash._error_popup is not None
        assert "access violation" in app_crash._error_popup.preview_text.get("1.0", "end")

        app_crash._error_popup.send_btn.invoke()
        pump(app_crash, root, lambda: not app_crash.crash_banner.winfo_manager())
        assert app_crash._dismissed_crash
    finally:
        close_app(app_crash)

    # Restart with same crash.log -> banner remains suppressed
    app_after = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert not app_after.crash_banner.winfo_manager()
    finally:
        close_app(app_after)

    # New crash -> banner appears again and dismiss button persists dismissal
    crash_file.write_text(
        "\n=== 2026-11-25T21:00:00 pdf2musescore 0.4.7 pid=54321 ===\n"
        "Fatal Python error: Segmentation fault\n",
        encoding="utf-8",
    )
    app_new = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert app_new.crash_banner.winfo_manager()
        app_new.crash_dismiss_btn.invoke()
        assert not app_new.crash_banner.winfo_manager()
    finally:
        close_app(app_new)

    app_new_after = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert not app_new_after.crash_banner.winfo_manager()
    finally:
        close_app(app_new_after)


def test_gui_progressive_disclosure_cta_badges_and_resize(root, calls, tmp_path, monkeypatch):
    FakePipeline.behaviour = "ok"
    app = make_app(root, calls, tmp_path, page_counter=lambda p: 1 if "single" in p.name else 4)
    try:
        # 1. Empty state: hero Load File button, flush preview column, divider above drawers, hidden controls
        assert str(app.load_btn.cget("style")) == "CompactPrimary.TButton"
        assert app.load_btn.cget("text") == "Load File..."
        sticky_val = str(app.preview_pane.grid_info()["sticky"])
        assert "n" in sticky_val and "s" in sticky_val
        score_slaves = app._drawers_separator.master.pack_slaves()
        assert (
            score_slaves.index(app._drawers_separator)
            < score_slaves.index(app.part_options_section)
            < score_slaves.index(app.advanced_section)
        )
        app.set_score_mode(True)
        assert not app.part_options_section.winfo_manager()
        app.set_score_mode(False)
        score_slaves_restored = app._drawers_separator.master.pack_slaves()
        assert (
            score_slaves_restored.index(app._drawers_separator)
            < score_slaves_restored.index(app.part_options_section)
            < score_slaves_restored.index(app.advanced_section)
        )
        assert not app._pages_row.winfo_manager()
        assert not app.preview_pane._nav_frame.winfo_manager()
        assert not app.preview_pane.pick_btn.winfo_manager()
        assert not app.abort_btn.winfo_manager()
        assert not app.progress.winfo_manager()

        # 2. Load 1-page file -> secondary Change File button, pages & preview nav remain hidden
        single_pdf = tmp_path / "single.pdf"
        single_pdf.write_bytes(b"%PDF-1.4")
        assert app.load_source(single_pdf) is True
        assert str(app.load_btn.cget("style")) == "Secondary.TButton"
        assert app.load_btn.cget("text") == "Change File..."
        assert not app._pages_row.winfo_manager()
        assert not app.preview_pane._nav_frame.winfo_manager()
        assert not app.preview_pane.pick_btn.winfo_manager()

        # 3. Load 4-page PDF -> pages row & preview nav/pick appear
        multi_pdf = tmp_path / "multi.pdf"
        multi_pdf.write_bytes(b"%PDF-1.4")
        assert app.load_source(multi_pdf) is True
        assert app._pages_row.winfo_manager()
        assert app.preview_pane._nav_frame.winfo_manager()
        assert app.preview_pane.pick_btn.winfo_manager()

        # 4. Collapsible Instrument/Clef/Transpose live badge + theme refresh + reset
        assert not app.part_options_section.badge_lbl.winfo_manager()
        app.instrument_var.set("Trombone")
        app.clef_var.set("bass")
        app.step_transpose(2)
        assert app.part_options_section.badge_lbl.winfo_manager()
        assert app.part_options_section.badge_lbl.cget("text") == "Trombone · Bass · +2"
        app.toggle_theme()
        assert app.part_options_section.badge_lbl.cget("background") == app.palette.accent_soft
        app.transpose_var.set("bad")
        assert "invalid" in app.part_options_section.badge_lbl.cget("text").lower()
        app.on_reset_options()
        assert not app.part_options_section.badge_lbl.winfo_manager()

        # 5. Model prefetch progress reveals progress bar without Abort, then hides on ready
        app.q.put(("models_progress", (40_000_000, 100_000_000)))
        app.process_queue()
        assert app.progress.winfo_manager()
        assert not app.abort_btn.winfo_manager()
        app.q.put(("models_ready", None))
        app.process_queue()
        assert not app.progress.winfo_manager()

        # 6. Conversion shows Abort + progress during run, hides Abort on completion, hides both on abort
        app.start_conversion(multi_pdf, tmp_path / "out.mscz")
        assert app.abort_btn.winfo_manager()
        assert str(app.abort_btn["state"]) == "normal"
        assert app.progress.winfo_manager()
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
        assert not app.abort_btn.winfo_manager()
        assert app.progress.winfo_manager()

        FakePipeline.behaviour = "abort"
        app.start_conversion(multi_pdf, tmp_path / "out2.mscz")
        pump(app, root, lambda: "aborted by user" in app.status_var.get())
        assert not app.abort_btn.winfo_manager()
        assert not app.progress.winfo_manager()

        # 7. Log drawer expand packing toggles between non-expanding collapsed and expanding open
        assert int(app.log_section.pack_info()["expand"]) == 0
        app.log_section.toggle()
        assert int(app.log_section.pack_info()["expand"]) == 1
        app.log_section.toggle()
        assert int(app.log_section.pack_info()["expand"]) == 0

        # 8. _fit_window_to_content grows on expand, shrinks on collapse, skips zoomed/withdrawn
        geo_calls: list[str] = []
        minsize_calls: list[tuple[int, int]] = []
        state_holder = {"state": "withdrawn", "req_h": 640, "cur_h": 500}

        monkeypatch.setattr(root, "wm_state", lambda: state_holder["state"])
        monkeypatch.setattr(root, "winfo_reqwidth", lambda: 860)
        monkeypatch.setattr(root, "winfo_reqheight", lambda: state_holder["req_h"])
        monkeypatch.setattr(root, "winfo_width", lambda: 860)
        monkeypatch.setattr(root, "winfo_height", lambda: state_holder["cur_h"])
        monkeypatch.setattr(root, "geometry", lambda g: geo_calls.append(g))
        monkeypatch.setattr(root, "minsize", lambda w, h: minsize_calls.append((w, h)))

        app._fit_window_to_content(shrink=False)
        assert geo_calls == []
        state_holder["state"] = "zoomed"
        app._fit_window_to_content(shrink=True)
        assert geo_calls == []

        state_holder["state"] = "normal"
        app._fit_window_to_content(shrink=False)
        assert geo_calls[-1] == "860x648"

        state_holder["cur_h"] = 648
        state_holder["req_h"] = 430
        app._fit_window_to_content(shrink=True)
        assert geo_calls[-1] == "860x438"
        assert minsize_calls[-1] == (780, 400)
    finally:
        close_app(app)


def test_gui_feedback_dialog_tk_exception_and_options_in_report(root, calls, tmp_path):
    from pdf2musescore.bug_report import BugReportResult

    submitted = []

    def fake_submit(report, url):
        submitted.append((report, url))
        return BugReportResult(
            issue_url="https://github.com/tomermayost/pdf2musescore/issues/99",
            issue_number=99,
            duplicate=False,
        )

    # 1. Feedback button opens built-in dialog, validates non-empty note, preserves accent on theme toggle, and submits
    app = make_app(
        root,
        calls,
        tmp_path,
        bug_report_url="https://bugs.example.workers.dev",
        report_submitter=fake_submit,
    )
    try:
        app.set_score_mode(True)
        app.feedback_btn.invoke()
        popup = app._error_popup
        assert popup is not None
        assert app._active_error_is_feedback is True
        assert "Feedback" in popup.title()
        assert popup.send_btn.cget("text") == "Send Feedback"
        assert app._error_accent.cget("bg") == app.palette.accent
        assert popup.known_issues_banner is not None
        assert popup.known_issues_btn is not None
        assert popup.known_issues_btn.cget("text") == "View Known Issues"
        assert popup.known_issues_banner.cget("bg") == app.palette.warn_bg

        # Theme toggle preserves accent bar color and updates Known Issues banner in feedback mode
        app.toggle_theme()
        assert app._error_accent.cget("bg") == app.palette.accent
        assert popup.known_issues_banner.cget("bg") == app.palette.warn_bg

        # Clicking 'View Known Issues' opens the built-in guide while keeping draft feedback intact
        popup.note_text.insert("1.0", "draft text")
        popup.known_issues_btn.invoke()
        assert app._guide_dialog is not None and app._guide_dialog.is_open()
        assert app._error_popup is popup
        app._guide_dialog.feedback_btn.invoke()
        assert app._guide_dialog is None
        assert app._error_popup is popup
        assert popup.note_text.get("1.0", "end-1c") == "draft text"
        popup.note_text.delete("1.0", "end")
        popup.refresh_preview()

        # Empty note disables Send Feedback, shows concise prompt, and attaches hover tooltip
        assert popup.send_btn.instate(["disabled"])
        assert popup.status_var.get() == "Please describe your feedback."
        assert "characters" not in popup.status_var.get()
        assert "Description required" in popup.send_btn_tip.text
        assert "10 characters" not in popup.send_btn_tip.text
        popup.send_btn.invoke()
        assert submitted == []

        # Short note (< 10 chars) keeps Send Feedback disabled and keeps tooltip active
        popup.note_text.insert("1.0", "hi")
        popup.refresh_preview()
        assert popup.send_btn.instate(["disabled"])
        assert popup.status_var.get() == "Please describe your feedback."
        assert "Description required" in popup.send_btn_tip.text
        popup.send_btn.invoke()
        assert submitted == []

        # Reaching >= 10 chars enables Send Feedback and clears status & tooltip; deleting back disables again
        popup.note_text.delete("1.0", "end")
        popup.note_text.insert("1.0", "Tuplet spacing in 6/8 looks tight")
        popup.refresh_preview()
        assert popup.send_btn.instate(["!disabled"])
        assert popup.status_var.get() == ""
        assert popup.send_btn_tip.text == ""

        popup.note_text.delete("1.0", "end")
        popup.note_text.insert("1.0", "short")
        popup.refresh_preview()
        assert popup.send_btn.instate(["disabled"])
        assert popup.status_var.get() == "Please describe your feedback."
        assert "Description required" in popup.send_btn_tip.text

        # Non-empty >= 10 char note submits kind="feedback"
        popup.note_text.delete("1.0", "end")
        popup.note_text.insert("1.0", "Tuplet spacing in 6/8 looks tight")
        popup.refresh_preview()
        assert popup.send_btn.instate(["!disabled"])
        assert popup.status_var.get() == ""
        assert popup.send_btn_tip.text == ""
        popup.send_btn.invoke()
        pump(app, root, lambda: "Issue #99" in popup.status_var.get())
        assert len(submitted) == 1
        rep, url = submitted[0]
        assert rep.report_kind == "feedback"
        assert rep.musescore_status == "installed"
        assert rep.conversion_options["full_score"] is True
        assert url == "https://bugs.example.workers.dev"
        popup.close_btn.invoke()

        # Without worker URL, Send Feedback opens GitHub URL with user-feedback label
        app.config_ = AppConfig(
            log_dir=tmp_path / "logs",
            work_dir=tmp_path / "work",
            check_updates=False,
            bug_report_url="",
        )
        app.feedback_btn.invoke()
        popup_gh = app._error_popup
        assert popup_gh is not None
        popup_gh.note_text.insert("1.0", "Feature request: batch export")
        popup_gh.refresh_preview()
        popup_gh.send_btn.invoke()
        assert calls["url"] and "labels=user-feedback" in calls["url"][-1]
        popup_gh.close_btn.invoke()

        # 2. Unhandled Tk callback exception triggers diagnostic error dialog
        try:
            raise ValueError("unexpected widget glitch")
        except ValueError as exc:
            app._report_tk_exception(ValueError, exc, exc.__traceback__)
        pump(app, root, lambda: app._error_popup is not None)
        assert app._active_error_report is not None
        assert app._active_error_report.error_type == "ValueError"
        assert app._error_popup.known_issues_banner is None
        assert "unexpected widget glitch" in app._error_popup.preview_text.get("1.0", "end")
        app._error_popup.close_btn.invoke()

        # 3. Conversion failure includes conversion_options and musescore_status
        FakePipeline.behaviour = "error"
        app.set_score_mode(False)
        app.start_conversion(tmp_path / "sample.pdf", tmp_path / "sample.mscz", pages_spec="1-2", options=ConversionOptions(render_dpi=350))
        pump(app, root, lambda: app._error_popup is not None)
        err_rep = app._active_error_report
        assert err_rep is not None
        assert err_rep.conversion_options["dpi"] == 350
        assert err_rep.conversion_options["pages"] == "1-2"
        assert err_rep.musescore_status == "installed"
    finally:
        close_app(app)


def test_gui_batch_mode_discoverability_queue_tooltips_and_flows(root, calls, tmp_path):
    FakePipeline.behaviour = "ok"
    FakePipeline.last_batch_call = None

    parts_dir = tmp_path / "ensemble"
    parts_dir.mkdir()
    empty_dir = tmp_path / "empty_folder"
    empty_dir.mkdir()
    f_flute = parts_dir / "1_Flute.pdf"
    f_clarinet = parts_dir / "2_Clarinet.pdf"
    f_trumpet = parts_dir / "10_Trumpet.png"
    f_extra = tmp_path / "extra_oboe.pdf"
    for f in (f_flute, f_clarinet, f_trumpet, f_extra):
        f.write_bytes(b"%PDF")
    (parts_dir / "notes.txt").write_text("ignore")
    out_dir = tmp_path / "converted_parts"

    open_many_queue = [
        [str(f_flute), str(f_clarinet)],
        [str(f_extra)],
        [str(f_extra)],
        [str(f_flute), str(f_clarinet)],
    ]
    dir_queue = [str(empty_dir), str(parts_dir), str(out_dir), str(out_dir), str(out_dir), ""]
    app = make_app(
        root,
        calls,
        tmp_path,
        open_many_paths=None,
        save_path=str(tmp_path / "combined_solo.mscz"),
        dir_path=None,
        page_counter=lambda p: 2 if "Clarinet" in p.name else 1,
    )
    app.ask_open_many = lambda **k: open_many_queue.pop(0) if open_many_queue else []
    app.ask_dir = lambda **k: dir_queue.pop(0) if dir_queue else ""
    try:
        # 1. Discoverability from first launch: 3 Score Mode buttons + plain-language tooltips
        assert set(app._all_mode_buttons) == {"single", "batch", "full"}
        assert app.batch_parts_btn.cget("text") == "Multiple Parts (Batch)"
        for tip_key in BATCH_TOOLTIPS:
            assert tip_key in app.tooltips
            txt = app.tooltips[tip_key].text.strip()
            assert len(txt) > 20
            for jargon in ("concatenate", "omr", "pipeline", "array"):
                assert jargon not in txt.lower()

        # 2. Selecting Multiple Parts (Batch) immediately reveals queue + output controls & dynamic CTA
        app.set_score_mode("batch")
        assert app.batch_queue_frame.winfo_manager()
        assert app.batch_output_frame.winfo_manager()
        assert not app._single_file_row.winfo_manager()
        assert str(app.convert_btn["state"]) == "disabled"
        assert "Add Parts Above" in app.convert_btn.cget("text")

        # 3. Switching back to Single, loading 1 file reveals "+ Add More..." button
        app.set_score_mode("single")
        assert app.load_source(f_flute) is True
        assert app.add_more_btn.winfo_manager()
        app.on_add_more_files()  # pops [f_flute, f_clarinet] -> auto-switches to batch & deduplicates
        assert app.score_mode_var.get() == "batch"
        assert app.batch_files == [f_flute, f_clarinet]
        assert "2 parts" in app.convert_btn.cget("text").lower()
        assert "2 separate" in app.batch_summary_var.get().lower()

        # 4. Add Folder on empty folder shows error; valid folder loads in natural order & skips notes.txt
        app.on_batch_add_folder()  # empty_dir
        assert calls["error"] and "No supported PDF or image" in calls["error"][-1]
        app.on_batch_add_folder()  # parts_dir
        assert app.batch_files == [f_flute, f_clarinet, f_trumpet]
        assert "skipped 1 unsupported" in app.status_var.get().lower()

        # Add Files button adds new file and reports duplicate on repeat
        app.on_batch_add_files()  # f_extra
        assert f_extra in app.batch_files
        app.on_batch_add_files()  # duplicate f_extra
        assert "already in the queue" in app.status_var.get().lower()
        app.batch_listbox.selection_clear(0, "end")
        app.batch_listbox.selection_set(3)
        app.on_batch_remove()
        assert app.batch_files == [f_flute, f_clarinet, f_trumpet]

        # 5. Reorder & select previews
        app.batch_listbox.selection_clear(0, "end")
        app.batch_listbox.selection_set(2)
        app._on_batch_select()
        assert app.pdf == f_trumpet
        app.move_batch_selected(-1)
        assert app.batch_files == [f_flute, f_trumpet, f_clarinet]
        app.move_batch_selected(1)
        assert app.batch_files == [f_flute, f_clarinet, f_trumpet]

        # 6. Theme switch keeps batch listbox & output toggle buttons themed cleanly
        assert str(app.batch_separate_btn.cget("style")) == "PresetActive.TButton"
        assert str(app.batch_combine_btn.cget("style")) == "Preset.TButton"
        app.toggle_theme()
        assert app.batch_listbox.cget("background") == app.palette.input_bg
        assert str(app.batch_separate_btn.cget("style")) == "PresetActive.TButton"

        # 7. Separate files conversion (default) -> asks dir, converts all, shows Open Output Folder
        app.batch_separate_btn.invoke()  # idempotent re-click on active button
        assert app.batch_output_mode_var.get() == "separate"
        assert app._on_shortcut_convert(tk.Event()) == "break"
        pump(app, root, lambda: app._completion_popup is not None)
        assert FakePipeline.last_batch_call["combine_into_one"] is False
        assert FakePipeline.last_batch_call["output_dir"] == out_dir
        assert "Converted all 3 parts" in app.result_msg_var.get()
        assert app.open_result_btn.cget("text") == "Open Output Folder"
        app.on_open_result()
        assert calls["open"][-1] == str(out_dir)
        app._completion_popup.open_folder_btn.invoke()
        assert calls["open"][-1] == str(out_dir)

        # 8. Partial failure in separate mode shows failed count and Report Failure action
        FakePipeline.behaviour = "partial_fail"
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        assert "2 of 3" in app.result_msg_var.get()
        assert app._completion_popup.report_btn is not None
        app._completion_popup.report_btn.invoke()
        assert app._error_popup is not None
        app._error_popup.close_btn.invoke()

        # 9. Abort in separate mode updates status cleanly
        FakePipeline.behaviour = "abort"
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        assert "cancelled" in app.status_var.get().lower()
        app._completion_popup.close_btn.invoke()

        # Cancelled directory picker does not start conversion
        FakePipeline.last_batch_call = None
        app.on_convert()  # pops "" from dir_queue
        assert FakePipeline.last_batch_call is None

        # 10. Combine into one part mode -> toggle pill flips style, hides format row, updates summary & CTA
        FakePipeline.behaviour = "ok"
        app.batch_combine_btn.invoke()
        assert app.batch_output_mode_var.get() == "combine"
        assert str(app.batch_combine_btn.cget("style")) == "PresetActive.TButton"
        assert str(app.batch_separate_btn.cget("style")) == "Preset.TButton"
        assert not app._batch_format_row.winfo_manager()
        assert "Combine 3 Files" in app.convert_btn.cget("text")
        assert "1 score file" in app.batch_summary_var.get()
        app.on_convert()
        pump(app, root, lambda: app._completion_popup is not None)
        assert FakePipeline.last_batch_call["combine_into_one"] is True
        assert FakePipeline.last_batch_call["combined_output"] == tmp_path / "combined_solo.mscz"
        assert app.open_result_btn.cget("text") == "Open in MuseScore"
        app._completion_popup.close_btn.invoke()

        # Switching back via Separate toggle restores format row & style
        app.batch_separate_btn.invoke()
        assert app.batch_output_mode_var.get() == "separate"
        assert str(app.batch_separate_btn.cget("style")) == "PresetActive.TButton"
        assert app._batch_format_row.winfo_manager()
        app.batch_combine_btn.invoke()

        # 11. Combined error and crash route to diagnostic error dialog
        FakePipeline.behaviour = "error"
        app.on_convert()
        pump(app, root, lambda: app._error_popup is not None)
        assert "friendly batch error" in app._error_popup.preview_text.get("1.0", "end")
        app._error_popup.close_btn.invoke()

        FakePipeline.behaviour = "crash"
        app.on_convert()
        pump(app, root, lambda: app._error_popup is not None)
        assert "batch boom" in app._error_popup.preview_text.get("1.0", "end")
        app._error_popup.close_btn.invoke()

        # 12. Remove & Clear queue, on_load with 2+ files, and switching back to single preserves active preview file
        app.batch_listbox.selection_clear(0, "end")
        app.batch_listbox.selection_set(0)
        app.on_batch_remove()
        assert len(app.batch_files) == 2
        app.set_score_mode("single")
        assert app.pdf == app.batch_files[0]
        app.set_score_mode("batch")
        app.on_batch_clear()
        assert app.batch_files == []
        assert str(app.convert_btn["state"]) == "disabled"
        app.set_score_mode("single")
        app.on_load()  # pops [f_flute, f_clarinet] -> auto-switches back to batch
        assert app.score_mode_var.get() == "batch"
        assert app.batch_files == [f_flute, f_clarinet]
    finally:
        FakePipeline.behaviour = "ok"
        close_app(app)


def test_gui_tips_and_limits_guide_and_full_score_banner(root, calls, tmp_path):
    from pdf2musescore.ui_guide import GUIDE_DOCS_URL

    prefs_file = tmp_path / "guide_prefs.json"
    app = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        # 1. Header pill button is visible and styled with Guide.TButton + tooltip
        assert app.guide_btn.winfo_manager()
        assert str(app.guide_btn.cget("style")) == "Guide.TButton"
        assert "Tips & Limits" in app.guide_btn.cget("text")
        assert "guide_btn" in app.tooltips

        # Full Score banner is hidden in Single Part mode
        assert not app.full_score_guide_banner.winfo_manager()

        # 2. Clicking guide_btn opens a single GuideDialog instance; clicking again reuses it
        app.guide_btn.invoke()
        dlg = app._guide_dialog
        assert dlg is not None and dlg.is_open()
        app.guide_btn.invoke()
        assert app._guide_dialog is dlg

        # Toggling theme re-themes the open guide dialog cleanly
        app.toggle_theme()
        assert dlg.window.cget("bg") == app.palette.card

        # Online Docs opens the expectations anchor
        dlg.docs_btn.invoke()
        assert calls["url"][-1] == GUIDE_DOCS_URL

        # Send Feedback closes GuideDialog and opens Feedback dialog
        dlg.feedback_btn.invoke()
        assert app._guide_dialog is None
        assert not dlg.is_open()
        assert app._error_popup is not None and app._active_error_is_feedback is True
        app._error_popup.close_btn.invoke()

        # 3. F1 shortcut opens the guide even when busy
        app._busy = True
        assert app._on_shortcut_guide(tk.Event()) == "break"
        assert app._guide_dialog is not None and app._guide_dialog.is_open()
        app._busy = False
        app._guide_dialog.got_it_btn.invoke()
        assert app._guide_dialog is None

        # 4. Full Score contextual banner toggles with mode and persists dismissal
        app.set_score_mode("full")
        assert app.full_score_guide_banner.winfo_manager()
        assert "5-line" in app.full_score_guide_lbl.cget("text")
        assert "still convert normally" in app.full_score_guide_lbl.cget("text")

        # Switching away hides it; switching back brings it back
        app.set_score_mode("single")
        assert not app.full_score_guide_banner.winfo_manager()
        app.set_score_mode("full")
        assert app.full_score_guide_banner.winfo_manager()

        # View Guide inside the banner opens the dialog
        app.full_score_guide_open_btn.invoke()
        assert app._guide_dialog is not None and app._guide_dialog.is_open()

        # Dismissing the banner hides it and persists in preferences
        app.full_score_guide_dismiss_btn.invoke()
        assert not app.full_score_guide_banner.winfo_manager()
        assert app._dismissed_full_score_guide is True
    finally:
        close_app(app)

    # Fresh App instance remembers dismissal even in Full Score mode
    app2 = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        assert app2.score_mode_var.get() == "full"
        assert app2._dismissed_full_score_guide is True
        assert not app2.full_score_guide_banner.winfo_manager()
        # Guide button remains accessible from the header
        app2.guide_btn.invoke()
        assert app2._guide_dialog is not None and app2._guide_dialog.is_open()
    finally:
        close_app(app2)


def test_user_error_skips_bug_report_dialog(root, calls, tmp_path):
    app = make_app(root, calls, tmp_path)
    try:
        app.on_load()
        FakePipeline.behaviour = "user_error"
        app.on_convert()
        pump(app, root, lambda: len(calls["error"]) >= 1)
        assert app._error_popup is None
        assert "No sheet music was found in this image." in calls["error"][-1]
        assert app.status_var.get() == "Could not convert file. See message for tips."

        calls["error"].clear()
        app.start_batch_conversion(
            [app.pdf],
            combine_into_one=True,
            combined_output=tmp_path / "combined.musicxml",
        )
        pump(app, root, lambda: len(calls["error"]) >= 1)
        assert app._error_popup is None
        assert "No sheet music was found in this image." in calls["error"][-1]
    finally:
        FakePipeline.behaviour = "ok"
        close_app(app)


def test_private_attachment_checkbox_opt_in_and_size_limit(root, calls, tmp_path, monkeypatch):
    from pdf2musescore import gui as gui_mod
    from pdf2musescore.bug_report import BugReportResult

    pdf_file = tmp_path / "private_sonata.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n" + b"0" * 128)
    submitted = []

    def fake_submit(report, url, **kwargs):
        submitted.append((report, url, kwargs))
        return BugReportResult(
            issue_url="https://github.com/tomermayost/pdf2musescore/issues/123",
            issue_number=123,
            duplicate=False,
            attachment_uploaded=bool(kwargs.get("attachment_path")),
        )

    app = make_app(
        root,
        calls,
        tmp_path,
        open_path=str(pdf_file),
        bug_report_url="https://bugs.example.workers.dev",
        report_submitter=fake_submit,
    )
    try:
        app.on_load()
        assert app.pdf == pdf_file

        # 1. Callout card visible, unchecked by default -> no attachment_path passed
        app.feedback_btn.invoke()
        popup = app._error_popup
        assert popup is not None
        assert popup.include_source_card is not None
        assert popup.include_source_enabled is True
        assert popup.include_source_var.get() is False
        assert popup.include_source_badge_lbl.cget("text") == "Recommended"
        assert popup.include_source_card.cget("bg") == app.palette.accent_soft
        assert "private_sonata.pdf" in popup.include_source_detail_lbl.cget("text")
        assert "14 days" in popup.include_source_detail_lbl.cget("text")

        popup.note_text.insert("1.0", "Measure alignment broke on system 2")
        popup.refresh_preview()
        popup.send_btn.invoke()
        pump(app, root, lambda: "Issue #123" in popup.status_var.get())
        assert len(submitted) == 1
        assert submitted[0][2] == {}
        assert "with private attachment" not in popup.status_var.get()
        popup.close_btn.invoke()

        # 2. Toggling card checks box, updates badge/colors across theme toggle, and passes attachment_path
        app.feedback_btn.invoke()
        popup2 = app._error_popup
        assert popup2 is not None
        popup2.toggle_source_attachment()
        assert popup2.include_source_var.get() is True
        assert popup2.include_source_badge_lbl.cget("text") == "✓ Attached"
        assert popup2.include_source_card.cget("bg") == app.palette.success_bg

        app.toggle_theme()
        assert popup2.include_source_card.cget("bg") == app.palette.success_bg

        popup2.note_text.insert("1.0", "Attached original PDF for debugging")
        popup2.refresh_preview()
        popup2.send_btn.invoke()
        pump(app, root, lambda: "Issue #123" in popup2.status_var.get())
        assert len(submitted) == 2
        assert submitted[1][2] == {"attachment_path": pdf_file}
        assert "(with private attachment)" in popup2.status_var.get()
        popup2.close_btn.invoke()

        # 3. File exceeding MAX_ATTACHMENT_BYTES disables card toggle
        monkeypatch.setattr(gui_mod, "MAX_ATTACHMENT_BYTES", 32)
        app.feedback_btn.invoke()
        popup3 = app._error_popup
        assert popup3 is not None
        assert popup3.include_source_card is not None
        assert popup3.include_source_enabled is False
        assert popup3.include_source_badge_lbl.cget("text") == "Too large"
        assert "exceeds private attachment limit" in popup3.include_source_title_lbl.cget("text")
        popup3.toggle_source_attachment()
        assert popup3.include_source_var.get() is False
        popup3.close_btn.invoke()
    finally:
        close_app(app)


def test_full_score_mode_updates_dpi_and_preset_tooltips(root, calls, tmp_path):
    assert get_preset_tooltip("clean", full_score=False) == PRESET_TOOLTIPS["clean"]
    assert "Settings: 500 DPI (Full Score)" in get_preset_tooltip("clean", full_score=True)
    assert "Settings: 500 DPI (Full Score)" in get_preset_tooltip("faded", full_score=True)
    assert "Settings: 500 DPI (Full Score)" in get_preset_tooltip("photo", full_score=True)

    app = make_app(root, calls, tmp_path)
    try:
        dpi_tips = app._tooltip_groups["render_dpi"]
        assert len(dpi_tips) == 2  # entry + companion label
        assert all("(Default: 400)" in t.text for t in dpi_tips)
        assert "Settings: 400 DPI" in app.tooltips["preset_clean"].text
        assert "Settings: 400 DPI" in app.tooltips["preset_faded"].text
        assert "Settings: 400 DPI" in app.tooltips["preset_photo"].text

        # Switching to Full Score updates both DPI tooltips (entry & label) and all 3 preset tooltips
        app.set_score_mode("full")
        assert all("(Default: 500 in Full Score)" in t.text for t in dpi_tips)
        for key in ("preset_clean", "preset_faded", "preset_photo"):
            assert "Settings: 500 DPI (Full Score)" in app.tooltips[key].text

        # Theme update applies palette to secondary companion tooltips too
        app.apply_theme("dark")
        assert dpi_tips[1].palette.is_dark is True

        # Switching to Batch reverts back to Single/Batch tooltip defaults
        app.set_score_mode("batch")
        assert all("(Default: 400)" in t.text for t in dpi_tips)
        assert "Settings: 400 DPI ·" in app.tooltips["preset_clean"].text
        assert "Settings: 400 DPI ·" in app.tooltips["preset_faded"].text

        # Switching back to Full Score and calling Reset restores Full Score=False tooltips
        app.set_score_mode("full")
        assert all("(Default: 500 in Full Score)" in t.text for t in dpi_tips)
        app.on_reset_options()
        assert all("(Default: 400)" in t.text for t in dpi_tips)
        assert "Settings: 400 DPI ·" in app.tooltips["preset_clean"].text
    finally:
        close_app(app)

    # Startup with persisted full_score=True starts directly with Full Score tooltips active
    prefs_file = tmp_path / "fs_prefs" / "preferences.json"
    save_preferences(UserPreferences(render_dpi=500, full_score=True), prefs_file)
    fs_app = make_app(root, calls, tmp_path, prefs_path=prefs_file)
    try:
        fs_dpi_tips = fs_app._tooltip_groups["render_dpi"]
        assert all("(Default: 500 in Full Score)" in t.text for t in fs_dpi_tips)
        assert "Settings: 500 DPI (Full Score)" in fs_app.tooltips["preset_faded"].text
    finally:
        close_app(fs_app)


def test_activity_log_filter_pills_interactive_live_and_theme(root, calls, tmp_path, monkeypatch):
    app = make_app(root, calls, tmp_path, theme="light")
    try:
        app.log_section.set_expanded(False)
        assert app.log_section.is_expanded is False
        assert not app.log_warn_pill.winfo_manager()
        assert not app.log_err_pill.winfo_manager()
        assert not app.log_all_pill.winfo_manager()
        for key, pill in (
            ("log_warn_pill", app.log_warn_pill),
            ("log_err_pill", app.log_err_pill),
            ("log_all_pill", app.log_all_pill),
        ):
            assert key in app.tooltips
            assert pill.master is app.log_section.header_frame
            assert bool(pill.bind("<Button-1>"))

        # Mixed severity entries make both warning and error pills visible simultaneously
        app._append_log((logging.DEBUG, "run1 debug"))
        app._append_log((logging.INFO, "run1 info"))
        app._append_log((logging.WARNING, "run1 warning"))
        app._append_log((logging.ERROR, "run1 error"))
        app._append_log((logging.CRITICAL, "run1 critical"))

        assert app.log_warn_pill.winfo_manager()
        assert app.log_err_pill.winfo_manager()
        assert not app.log_all_pill.winfo_manager()
        assert app.log_warn_pill.cget("text") == "⚠ 1 warning(s)"
        assert app.log_err_pill.cget("text") == "✕ 2 error(s)"
        assert app.log_section.is_expanded is False

        # Clicking Warning pill expands drawer, filters to WARNING only, and returns "break"
        inactive_warn_bg = app.log_warn_pill.cget("background")
        assert app._on_log_pill_click("WARNING") == "break"
        assert app.log_section.is_expanded is True
        assert app._log_filter == "WARNING"
        assert app.log_all_pill.winfo_manager()
        assert app.log_all_pill.cget("text") == "Show all"
        assert app.log_warn_pill.cget("background") != inactive_warn_bg
        assert "Showing Warnings Only" in app.tooltips["log_warn_pill"].text

        filtered_warn_text = app.log_text.get("1.0", "end")
        assert "run1 warning" in filtered_warn_text
        assert "run1 info" not in filtered_warn_text
        assert "run1 debug" not in filtered_warn_text
        assert "run1 error" not in filtered_warn_text
        assert "run1 critical" not in filtered_warn_text

        # Live incoming logs while filtered: matching warnings append live; others update counts only
        app._append_log((logging.INFO, "live info ignored"))
        app._append_log((logging.WARNING, "live warning 2"))
        app._append_log((logging.ERROR, "live error 3"))
        live_warn_text = app.log_text.get("1.0", "end")
        assert "live warning 2" in live_warn_text
        assert "live info ignored" not in live_warn_text
        assert "live error 3" not in live_warn_text
        assert app.log_warn_pill.cget("text") == "⚠ 2 warning(s)"
        assert app.log_err_pill.cget("text") == "✕ 3 error(s)"

        # Clicking Error pill switches directly to ERROR + CRITICAL filter without collapsing drawer
        inactive_err_bg = app.log_err_pill.cget("background")
        assert app._on_log_pill_click("ERROR") == "break"
        assert app.log_section.is_expanded is True
        assert app._log_filter == "ERROR"
        assert app.log_warn_pill.cget("background") == inactive_warn_bg
        assert app.log_err_pill.cget("background") != inactive_err_bg
        assert "Showing Errors Only" in app.tooltips["log_err_pill"].text

        filtered_err_text = app.log_text.get("1.0", "end")
        assert "run1 error" in filtered_err_text
        assert "run1 critical" in filtered_err_text
        assert "live error 3" in filtered_err_text
        assert "run1 warning" not in filtered_err_text
        assert "live warning 2" not in filtered_err_text
        assert "run1 info" not in filtered_err_text

        # Theme toggling updates active/inactive pill colors and tooltip palettes in Dark and Light
        light_active_err_bg = app.log_err_pill.cget("background")
        light_inactive_warn_bg = app.log_warn_pill.cget("background")
        app.toggle_theme()
        assert app.palette.is_dark is True
        assert app.log_warn_pill.cget("background") == app.palette.warn_bg
        assert app.log_warn_pill.cget("background") != light_inactive_warn_bg
        assert app.log_all_pill.cget("background") == app.palette.pill_bg
        assert app.tooltips["log_err_pill"].palette.is_dark is True
        # Dark mode active warning pill uses distinct amber highlight and hides open tooltip on click
        app.tooltips["log_warn_pill"].show()
        assert app.tooltips["log_warn_pill"].tip_window is not None
        assert app._on_log_pill_click("WARNING") == "break"
        assert app.tooltips["log_warn_pill"].tip_window is None
        assert app.log_warn_pill.cget("background") == "#F59E0B"
        assert app._on_log_pill_click("ERROR") == "break"

        app.toggle_theme()
        assert app.palette.is_dark is False
        assert app.log_err_pill.cget("background") == light_active_err_bg
        assert app.log_warn_pill.cget("background") == light_inactive_warn_bg
        assert app.tooltips["log_err_pill"].palette.is_dark is False

        # Clicking active pill again restores full log and hides "Show all" without collapsing drawer
        assert app._on_log_pill_click("ERROR") == "break"
        assert app._log_filter == "ALL"
        assert app.log_section.is_expanded is True
        assert not app.log_all_pill.winfo_manager()
        restored_text = app.log_text.get("1.0", "end")
        for expected in ("run1 debug", "run1 info", "run1 warning", "run1 error", "run1 critical", "live info ignored"):
            assert expected in restored_text

        # Filter again and click "Show all" pill to restore full log (and verify idempotent "ALL" reset)
        app._on_log_pill_click("WARNING")
        assert app._log_filter == "WARNING"
        assert app._on_log_pill_click("ALL") == "break"
        assert app._on_log_pill_click("ALL") == "break"
        assert app._log_filter == "ALL"
        assert not app.log_all_pill.winfo_manager()

        # Starting a new single or batch conversion resets counts, filter, and scopes future filters to the new run
        app._on_log_pill_click("WARNING")
        assert app._log_filter == "WARNING"
        FakePipeline.behaviour = "ok"
        app.start_conversion(tmp_path / "in2.pdf", tmp_path / "out2.mscz")
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
        assert app._log_filter == "ALL"
        assert app._log_warning_count == 0 and app._log_error_count == 0
        assert not app.log_warn_pill.winfo_manager()
        assert not app.log_err_pill.winfo_manager()
        assert not app.log_all_pill.winfo_manager()

        app._append_log((logging.WARNING, "run2 warning"))
        app._on_log_pill_click("WARNING")
        run2_warn_text = app.log_text.get("1.0", "end")
        assert "run2 warning" in run2_warn_text
        assert "run1 warning" not in run2_warn_text

        # Error-only run shows only the error pill (no warning pill) and filters cleanly from collapsed
        app.start_conversion(tmp_path / "in3.pdf", tmp_path / "out3.mscz")
        pump(app, root, lambda: bool(app.result_banner.winfo_manager()))
        app.log_section.set_expanded(False)
        app._append_log((logging.INFO, "run3 info"))
        app._append_log((logging.ERROR, "run3 error only"))
        assert not app.log_warn_pill.winfo_manager()
        assert app.log_err_pill.winfo_manager()
        assert app.log_err_pill.cget("text") == "✕ 1 error(s)"
        assert app._on_log_pill_click("ERROR") == "break"
        assert app.log_section.is_expanded is True
        run3_err_text = app.log_text.get("1.0", "end")
        assert "run3 error only" in run3_err_text
        assert "run3 info" not in run3_err_text
        assert "run1 error" not in run3_err_text

        # Batch conversion also resets active filter and counts
        out_dir = tmp_path / "batch_out"
        out_dir.mkdir()
        app.start_batch_conversion([tmp_path / "a.pdf"], output_dir=out_dir)
        pump(app, root, lambda: not app._busy)
        assert app._log_filter == "ALL"
        assert app._log_warning_count == 0 and app._log_error_count == 0
        assert not app.log_warn_pill.winfo_manager()
        assert not app.log_err_pill.winfo_manager()

        # Bounded log buffer trims oldest entries cleanly while preserving run boundary
        monkeypatch.setattr(app, "MAX_LOG_ENTRIES", 5)
        app._reset_log_run_state()
        for i in range(6):
            app._append_log((logging.WARNING if i == 5 else logging.INFO, f"capped line {i}"))
        assert len(app._log_entries) == 5
        assert app._log_run_start == 0
        app._on_log_pill_click("WARNING")
        assert "capped line 5" in app.log_text.get("1.0", "end")
    finally:
        close_app(app)


def test_gui_prefetch_cancel_on_destroy_load_source_preservation_and_model_error_no_attach(
    root, calls, tmp_path
) -> None:
    import threading
    from pdf2musescore.model_store import ModelDownloadError, ModelStatus

    sample_pdf = tmp_path / "sonata.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%fake\n")

    # 1. App.destroy() sets _prefetch_cancel_event and load_source() during active prefetch
    #    does not hide progress bar or clobber downloading status.
    entered_ensure = threading.Event()
    saw_cancelled = threading.Event()

    class _BlockingPrefetchManager:
        def status(self):
            return ModelStatus(ready=False, missing=("homr",), homr_dir=tmp_path, ocr_dir=tmp_path)

        def ensure(self, progress=None, is_cancelled=lambda: False):
            entered_ensure.set()
            if progress:
                progress(40_000_000, 180_000_000)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if is_cancelled():
                    saw_cancelled.set()
                    raise CancelledError("cancelled by destroy")
                time.sleep(0.01)
            return ModelStatus(ready=True, missing=(), homr_dir=tmp_path, ocr_dir=tmp_path)

    app = App(
        root,
        AppConfig(log_dir=tmp_path / "logs1", work_dir=tmp_path / "work1", check_updates=False),
        musescore_available=lambda: True,
        page_counter=lambda _p: 2,
        page_renderer=lambda _p, _pg, _sz: Image.new("RGB", (80, 100), (255, 255, 255)),
        prefs_path=tmp_path / "prefs_prefetch1.json",
        model_manager=_BlockingPrefetchManager(),
        prefetch_models=True,
    )
    try:
        assert entered_ensure.wait(timeout=2.0)
        pump(app, root, lambda: "Downloading AI models" in app.status_var.get())
        assert app._prefetch_active is True
        assert app.progress.winfo_manager()

        # Loading a source file while prefetch is active keeps progress bar visible & downloading status intact
        assert app.load_source(sample_pdf) is True
        assert app.progress.winfo_manager()
        assert "Downloading AI models" in app.status_var.get()
        assert app.progress["value"] > 0

        # Calling destroy() cancels _prefetch_cancel_event so the background thread exits promptly
        app.destroy()
        assert app._prefetch_cancel_event.is_set()
        assert saw_cancelled.wait(timeout=1.0)
        app.model_thread.join(timeout=2.0)
        assert not app.model_thread.is_alive()
    finally:
        for name in list(app.__dict__):
            if name.endswith("_var"):
                delattr(app, name)
        gc.collect()

    # 2. load_source() after models_error preserves actionable status note (models still not ready)
    class _FailingPrefetchManager:
        def status(self):
            return ModelStatus(ready=False, missing=("homr",), homr_dir=tmp_path, ocr_dir=tmp_path)

        def ensure(self, progress=None, is_cancelled=lambda: False):
            raise ModelDownloadError("dns failed")

    app2 = App(
        root,
        AppConfig(log_dir=tmp_path / "logs2", work_dir=tmp_path / "work2", check_updates=False),
        musescore_available=lambda: True,
        page_counter=lambda _p: 2,
        page_renderer=lambda _p, _pg, _sz: Image.new("RGB", (80, 100), (255, 255, 255)),
        prefs_path=tmp_path / "prefs_prefetch2.json",
        model_manager=_FailingPrefetchManager(),
        prefetch_models=True,
    )
    try:
        pump(app2, root, lambda: not app2.model_thread.is_alive() and app2._prefetch_error is not None)
        assert "could not be downloaded" in app2.status_var.get()
        assert app2.load_source(sample_pdf) is True
        assert "AI models still need to be downloaded on Convert" in app2.status_var.get()
    finally:
        close_app(app2)

    # 3. ModelDownloadError disables/unchecks source-PDF attachment in error dialog
    from pdf2musescore.bug_report import collect_bug_report

    app3 = make_app(
        root,
        calls,
        tmp_path,
        bug_report_url="https://bugs.example.workers.dev/report",
    )
    try:
        dl_report = collect_bug_report(
            user_message="The AI models could not be downloaded.",
            error_detail="ModelDownloadError: URLError: getaddrinfo failed",
            error_type="ModelDownloadError",
            stage="Downloading AI models",
            source_path=sample_pdf,
        )
        app3._show_error_dialog(dl_report, is_crash=False)
        popup = app3._error_popup
        assert popup is not None and popup.winfo_exists()
        assert popup.include_source_var.get() is False
        assert popup.include_source_card is None
    finally:
        close_app(app3)


def test_conftest_blocks_live_updater_calls_when_check_updates_enabled(root, tmp_path, monkeypatch):
    import pdf2musescore.updater as upd_mod

    live_calls: list[str] = []
    monkeypatch.setattr(upd_mod, "open_https_with_fallback", lambda *a, **k: live_calls.append("hit"))
    app = App(
        root,
        AppConfig(log_dir=tmp_path / "logs", work_dir=tmp_path / "work", check_updates=True),
        musescore_available=lambda: True,
        prefs_path=tmp_path / "prefs_guard.json",
        prefetch_models=False,
    )
    try:
        if app.update_thread is not None:
            app.update_thread.join(timeout=2.0)
        assert live_calls == []
    finally:
        close_app(app)


@pytest.mark.parametrize(
    "error_type,error_detail,stage",
    [
        ("InstallError", "InstallError: Could not install MuseScore", "Installing MuseScore"),
        ("ToolNotFoundError", "ToolNotFoundError: MuseScore is required", "Checking MuseScore"),
    ],
)
def test_show_error_dialog_hides_source_attachment_for_install_and_tool_not_found(
    root, calls, tmp_path, error_type: str, error_detail: str, stage: str
) -> None:
    from pdf2musescore.bug_report import collect_bug_report

    sample_pdf = tmp_path / "sonata.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%fake\n")

    app = make_app(
        root,
        calls,
        tmp_path,
        bug_report_url="https://bugs.example.workers.dev/report",
    )
    try:
        report = collect_bug_report(
            user_message="MuseScore setup could not be completed.",
            error_detail=error_detail,
            error_type=error_type,
            stage=stage,
            source_path=sample_pdf,
        )
        app._show_error_dialog(report, is_crash=False)
        popup = app._error_popup
        assert popup is not None and popup.winfo_exists()
        assert popup.include_source_var.get() is False
        assert popup.include_source_card is None
    finally:
        close_app(app)
