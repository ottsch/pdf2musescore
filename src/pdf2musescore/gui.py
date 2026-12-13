"""Studio desktop window: PDF Preview -> Source & Presets -> Score Setup -> Convert / Open."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Any, Callable, Optional, Sequence
import webbrowser

from PIL import Image, ImageTk

from . import APP_NAME, AUTHOR_CREDIT, __version__
from .bug_report import (
    ATTACHMENT_RETENTION_DAYS,
    MAX_ATTACHMENT_BYTES,
    MIN_FEEDBACK_NOTE_CHARS,
    BugReport,
    BugReportResult,
    CrashInfo,
    build_github_issue_url,
    collect_bug_report,
    create_diagnostic_zip,
    detect_previous_crash,
    format_byte_size,
    submit_bug_report,
)
from .config import AppConfig, is_msix_package
from .deps import MUSESCORE, find_tool
from .engines.homr_engine import (
    CancelledError,
    get_engine_version,
    get_pdf_page_count,
    is_supported_input,
    parse_page_spec,
)
from .install_detect import (
    MSIX_STORE_URI,
    MSIX_STORE_WEB_URL,
    WINDOWS_INSTALLED_APPS_URI,
    DualInstallNotice,
    check_dual_install,
)
from .options import (
    CLEF_CHOICES,
    FULL_SCORE_DEFAULT_DPI,
    FULL_SCORE_DEFAULT_WIDTH,
    FULL_SCORE_MAX_WIDTH,
    FULL_SCORE_MIN_WIDTH,
    INSTRUMENT_PRESETS,
    PREPROCESS_MODES,
    SCAN_PRESETS,
    ConversionOptions,
    OptionsError,
    detect_scan_preset,
    get_parameter_tooltip,
    get_scan_preset,
)
from .model_store import ModelManager
from .pipeline import (
    BatchItemResult,
    BatchResult,
    ConversionError,
    Pipeline,
    discover_supported_files,
)
from .preferences import (
    UserPreferences,
    default_preferences_path,
    load_preferences,
    save_preferences as write_preferences,
)
from .ui_guide import FULL_SCORE_BANNER_TEXT, GUIDE_BUTTON_TOOLTIP, GuideDialog
from .ui_theme import (
    THEMES,
    ThemePalette,
    apply_windows_titlebar_theme,
    configure_ttk_style,
    enable_high_dpi,
    flash_windows_taskbar,
    format_elapsed,
    format_transpose_label,
    get_assets_dir,
    get_theme,
    pick_font_family,
    toggle_page_in_spec,
)
from .ui_widgets import CollapsibleSection, PdfPreviewPane, ToolTip, render_pdf_page_image
from .updater import UpdateError, UpdateInfo, check_for_update, download_installer
from .win_dnd import DropHandle, install_file_drop_handler

log = logging.getLogger(__name__)

MSCZ_TYPE = ("MuseScore file", "*.mscz")
XML_TYPE = ("MusicXML file", "*.musicxml")
GITHUB_REPO_URL = "https://github.com/tomermayost/pdf2musescore"
_SUPPORTED_IMAGE_GLOB = "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"
_NO_SOURCE_ATTACHMENT_ERROR_TYPES = frozenset(
    {"ModelDownloadError", "InstallError", "ToolNotFoundError"}
)

PAGES_TOOLTIP = (
    "Which Pages to Convert  (Default: all pages)\n"
    "Examples: 2-3 (pages 2 to 3), 1, 4 (only pages 1 and 4)\n\n"
    "Leave empty to convert the entire PDF, type a range, or click "
    "'Pick page' under the preview on the left."
)

BATCH_TOOLTIPS: dict[str, str] = {
    "single_mode": (
        "Single Part\n"
        "Convert one individual instrument part or solo score (1 file becomes 1 score)."
    ),
    "batch_mode": (
        "Multiple Parts (Batch)\n"
        "Convert several single-part files in one go — either saving each part to its own file, "
        "or joining separate page photos or movements into one continuous part."
    ),
    "load_files": (
        "Load Sheet Music\n"
        "Pick one file, or select several PDFs or photos at once "
        "(you can also drag and drop files onto the window)."
    ),
    "add_more": (
        "Add More Parts or Pages\n"
        "Pick additional sheet music files to convert together and switch into Multiple Parts (Batch) mode."
    ),
    "batch_add_files": (
        "Add Files to List\n"
        "Pick one or more sheet music PDFs or photos to add to your conversion list "
        "(you can also drag and drop files or folders onto the window)."
    ),
    "batch_add_folder": (
        "Add Entire Folder\n"
        "Load all supported sheet music PDFs and photos from a folder at once — "
        "great for a folder of band or ensemble parts."
    ),
    "batch_move_up": (
        "Move File Up\n"
        "Moves the selected file higher in the list. When 'Combine all files into one part' is selected, "
        "this controls the exact page or section order in the final score."
    ),
    "batch_move_down": (
        "Move File Down\n"
        "Moves the selected file lower in the list. When 'Combine all files into one part' is selected, "
        "this controls the exact page or section order in the final score."
    ),
    "batch_remove": (
        "Remove Selected File\n"
        "Removes only the highlighted file from the list. Your original file on disk is never modified or deleted."
    ),
    "batch_clear": (
        "Clear List\n"
        "Empties the conversion list in the app. Your original files on disk are never modified or deleted."
    ),
    "batch_separate": (
        "Separate File for Each Part (Default)\n"
        "Saves each file in your list as its own separate score in a folder you choose. "
        "Best when converting different instrument parts or separate pieces."
    ),
    "batch_combine": (
        "Combine All Files Into One Part\n"
        "Joins all files in your list — from top to bottom — into one continuous part. "
        "Best when each file is a separate page photo or movement of the same piece."
    ),
    "batch_format": (
        "Output File Format\n"
        "MuseScore file (.mscz) opens directly in MuseScore 4; "
        "MusicXML (.musicxml) works in MuseScore, Finale, Sibelius, and Dorico."
    ),
}

PRESET_TOOLTIPS: dict[str, str] = {
    "clean": (
        "Clean PDF  (Recommended for digital & dense sheet music)\n"
        "Settings: 400 DPI · Auto cleanup · No deskew · Normal reading\n\n"
        "Best for digital PDFs and printed editions with crisp, sharp noteheads."
    ),
    "faded": (
        "Faded Scan  (Recommended for old or light photocopies)\n"
        "Settings: 400 DPI · Faded ink contrast boost · Auto straighten · Careful reading\n\n"
        "Sharpens light staff lines and straightens slightly crooked flatbed scans."
    ),
    "photo": (
        "Phone Photo  (Recommended for camera pictures of sheet music)\n"
        "Settings: 400 DPI · Shadow-removing B&W · Auto straighten · Careful reading\n\n"
        "Removes uneven lighting/shadows from smartphone photos and ignores paper grain."
    ),
}


def get_preset_tooltip(preset_key: str, *, full_score: bool = False) -> str:
    """Return hover tooltip copy for ``preset_key``, adjusted for Full Score DPI floor when active."""
    base = PRESET_TOOLTIPS[preset_key]
    if not full_score:
        return base
    preset = get_scan_preset(preset_key)
    fs_dpi = max(preset.render_dpi, FULL_SCORE_DEFAULT_DPI)
    return base.replace(f"Settings: {preset.render_dpi} DPI", f"Settings: {fs_dpi} DPI (Full Score)", 1)

_TEXT_INPUT_WIDGET_CLASSES = {"TEntry", "Entry", "TCombobox", "Text", "TSpinbox", "Spinbox"}


def _default_open_path(target: str) -> None:  # pragma: no cover - invokes OS shell
    opener = getattr(os, "startfile", None)
    if opener is not None:
        opener(target)


def _default_reveal_file(path: Path, open_folder: Callable[[str], None]) -> None:  # pragma: no cover
    if sys.platform == "win32":
        try:
            subprocess.Popen(["explorer", f"/select,{path.resolve()}"])
            return
        except Exception:
            pass
    open_folder(str(path.parent))


class QueueLogHandler(logging.Handler):
    """Forwards log records (levelno + formatted line) to the GUI thread via a queue."""

    def __init__(self, q: "queue.Queue") -> None:
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.q.put(("log", (record.levelno, self.format(record))))


@dataclass(frozen=True)
class _ConversionFailure:
    error_type: str
    user_message: str
    detail: str
    stage: str
    mode: str
    musescore_error: str = ""
    traceback_text: str = ""
    staged_musicxml: Optional[Path] = None
    source_path: Optional[Path] = None
    output_path: Optional[Path] = None
    is_user_error: bool = False


def _format_conversion_options(
    options: Optional[ConversionOptions],
    pages_spec: Optional[str] = None,
) -> dict[str, Any]:
    if options is None:
        return {"pages": pages_spec.strip()} if pages_spec and pages_spec.strip() else {}
    opts: dict[str, Any] = {
        "dpi": options.render_dpi,
        "cleanup": options.preprocess_mode,
        "deskew": options.deskew,
        "step_px": options.segnet_step_size,
        "min_note_px": options.min_notehead_size,
        "full_score": options.full_score,
    }
    if options.full_score:
        opts["full_score_width"] = options.full_score_target_width
    else:
        opts["transpose"] = options.transpose_semitones
        opts["clef"] = options.clef_override
        opts["instrument"] = options.instrument_name
    opts["keep_line_breaks"] = options.keep_line_breaks
    if pages_spec and pages_spec.strip():
        opts["pages"] = pages_spec.strip()
    return opts


class App(ttk.Frame):
    POLL_MS = 100
    MAX_LOG_ENTRIES = 5000

    def __init__(
        self,
        master: tk.Misc,
        config: AppConfig,
        pipeline_factory: Callable[..., Pipeline] = Pipeline,
        musescore_available: Optional[Callable[[], bool]] = None,
        page_counter: Callable[[Path], int] = get_pdf_page_count,
        page_renderer: Optional[Callable[[Path, int, tuple[int, int]], Image.Image]] = None,
        ask_open: Callable[..., str] = filedialog.askopenfilename,
        ask_open_many: Optional[Callable[..., Any]] = None,
        ask_save: Callable[..., str] = filedialog.asksaveasfilename,
        ask_dir: Callable[..., str] = filedialog.askdirectory,
        ask_yes_no: Callable[[str, str], bool] = messagebox.askyesno,
        show_error: Callable[[str, str], None] = messagebox.showerror,
        show_info: Callable[[str, str], None] = messagebox.showinfo,
        open_folder: Callable[[str], None] = _default_open_path,
        open_file: Optional[Callable[[str], None]] = None,
        reveal_file: Optional[Callable[[Path], None]] = None,
        engine_version: Optional[str] = None,
        update_checker: Optional[Callable[[str], Optional[UpdateInfo]]] = None,
        installer_downloader: Callable[..., Path] = download_installer,
        launch_installer: Callable[[str], None] = _default_open_path,
        open_url: Callable[[str], bool] = webbrowser.open,
        on_exit: Optional[Callable[[], None]] = None,
        theme: Optional[str] = None,
        prefs_path: Optional[Path] = None,
        store_mode: Optional[bool] = None,
        enable_dnd: bool = True,
        model_manager: Optional[ModelManager] = None,
        prefetch_models: bool = True,
        dual_install_checker: Optional[Callable[[], Optional[DualInstallNotice]]] = None,
        flash_taskbar: Optional[Callable[[tk.Misc], Any]] = None,
        report_submitter: Optional[Callable[[BugReport, str], BugReportResult]] = None,
    ) -> None:
        self.config_ = config
        self._store_mode = is_msix_package() if store_mode is None else bool(store_mode)
        self.model_manager: ModelManager = (
            model_manager if model_manager is not None else ModelManager(Path(config.models_dir))
        )
        self._prefs_path: Path = Path(prefs_path) if prefs_path is not None else default_preferences_path()
        self._prefs: UserPreferences = load_preferences(self._prefs_path, default_dpi=self.config_.render_dpi)
        self._last_dir: str = self._prefs.last_dir
        self._dismissed_dual_install: str = self._prefs.dismissed_dual_install
        self._dual_install_notice: Optional[DualInstallNotice] = None
        self._dual_install_checker: Callable[[], Optional[DualInstallNotice]] = (
            dual_install_checker
            if dual_install_checker is not None
            else (lambda: check_dual_install(__version__, store_mode=self._store_mode))
        )
        self.pipeline_factory = pipeline_factory
        self.musescore_available = musescore_available or (
            lambda: find_tool(MUSESCORE, config.musescore_path) is not None
        )
        self.page_counter = page_counter
        self.page_renderer = render_pdf_page_image if page_renderer is None else page_renderer
        self.ask_open, self.ask_save = ask_open, ask_save
        self.ask_open_many = ask_open_many
        self.ask_dir = ask_dir
        self.ask_yes_no, self.show_error, self.show_info = ask_yes_no, show_error, show_info
        self.open_folder = open_folder
        self.open_file = open_file if open_file is not None else _default_open_path
        self.reveal_file = reveal_file if reveal_file is not None else (
            lambda p: _default_reveal_file(p, self.open_folder)
        )
        self.engine_version = engine_version if engine_version is not None else get_engine_version()
        self.update_checker = check_for_update if update_checker is None else update_checker
        self.installer_downloader = installer_downloader
        self.launch_installer = launch_installer
        self.open_url = open_url
        self._on_exit = on_exit or self._default_exit
        self._flash_taskbar: Callable[[tk.Misc], Any] = (
            flash_windows_taskbar if flash_taskbar is None else flash_taskbar
        )
        self._completion_popup: Optional[tk.Toplevel] = None
        self._completion_accent: Optional[tk.Frame] = None
        self._error_popup: Optional[tk.Toplevel] = None
        self._error_accent: Optional[tk.Frame] = None
        self._error_widgets: dict[str, Any] = {}
        self._active_error_report: Optional[BugReport] = None
        self._active_error_is_crash: bool = False
        self._active_error_is_feedback: bool = False
        self._crash_notice: Optional[CrashInfo] = None
        self._dismissed_crash: str = self._prefs.dismissed_crash
        self._guide_dialog: Optional[GuideDialog] = None
        self._dismissed_full_score_guide: bool = self._prefs.dismissed_full_score_guide
        self._report_submitter: Callable[[BugReport, str], BugReportResult] = (
            submit_bug_report if report_submitter is None else report_submitter
        )
        self._report_thread: Optional[threading.Thread] = None
        self._last_source_for_report: Optional[Path] = None
        self._last_output_for_report: Optional[Path] = None
        self._last_options_for_report: Optional[ConversionOptions] = None
        self._last_pages_spec_for_report: Optional[str] = None

        chosen_theme = theme if theme is not None else self._prefs.theme
        self.theme_name = "dark" if (chosen_theme or "").strip().lower() == "dark" else "light"
        self.palette: ThemePalette = get_theme(self.theme_name)
        self._style = ttk.Style(master)
        try:
            avail_fonts = tkfont.families(master)
        except Exception:
            avail_fonts = ()
        self._ui_font = pick_font_family(avail_fonts, ("Segoe UI Variable Text", "Segoe UI"), "TkDefaultFont")
        self._mono_font = pick_font_family(avail_fonts, ("Cascadia Mono", "Consolas"), "TkFixedFont")
        configure_ttk_style(self._style, self.palette, self._ui_font)

        super().__init__(master, style="App.TFrame", padding=(14, 10, 14, 10))

        self.q: "queue.Queue" = queue.Queue()
        self.pdf: Optional[Path] = None
        self.total_pages: int = 0
        self.worker: Optional[threading.Thread] = None
        self.update_thread: Optional[threading.Thread] = None
        self.model_thread: Optional[threading.Thread] = None
        self._available_update: Optional[UpdateInfo] = None
        self._last_output: Optional[Path] = None
        self._last_batch_dir: Optional[Path] = None
        self._last_batch_result: Optional[BatchResult] = None
        self._last_result_is_batch_folder: bool = False
        self.batch_files: list[Path] = []
        self._batch_page_counts: dict[Path, int] = {}
        self._batch_statuses: dict[int, str] = {}
        self._batch_errors: dict[int, str] = {}
        self._batch_output_dir: str = self._prefs.batch_output_dir
        self._busy = False
        self._converting = False
        self._started_at = 0.0
        self._cancel_event = threading.Event()
        self._prefetch_cancel_event = threading.Event()
        self._prefetch_active = False
        self._prefetch_error: Optional[str] = None
        self._confirm_answer = False
        self._confirm_event = threading.Event()
        self.tooltips: dict[str, ToolTip] = {}
        self._tooltip_groups: dict[str, list[ToolTip]] = {}
        self.preset_buttons: dict[str, ttk.Button] = {}
        self.score_mode_buttons: dict[bool, ttk.Button] = {}
        self._all_mode_buttons: dict[str, ttk.Button] = {}
        self._cards: list[tk.Frame] = []
        self._trace_guard = False
        self._log_warning_count = 0
        self._log_error_count = 0
        self._log_entries: list[tuple[str, str]] = []
        self._log_run_start: int = 0
        self._log_filter: str = "ALL"
        self._elapsed_after_id: Optional[str] = None
        self._shortcut_bindings: list[tuple[str, str]] = []
        self._drop_handle: Optional[DropHandle] = None

        self.log_handler = QueueLogHandler(self.q)
        logging.getLogger(APP_NAME).addHandler(self.log_handler)
        self._orig_tk_exception_handler = getattr(self.master, "report_callback_exception", None)
        self.master.report_callback_exception = self._report_tk_exception

        self._build()
        self.apply_theme(self.theme_name)
        self._bind_shortcuts()
        if enable_dnd:
            self._drop_handle = install_file_drop_handler(self.master, self.on_drop_files)
        self.pack(fill="both", expand=True)

        self._after_id: Optional[str] = self.after(self.POLL_MS, self._poll)
        if self._store_mode:
            log.info("Microsoft Store MSIX mode active; external installers disabled (updates open Microsoft Store)")
        if self.config_.check_updates:
            self._start_update_check()
        if prefetch_models and not self.model_manager.status().ready:
            self._start_model_prefetch()
        self._check_and_show_dual_install()
        self._check_previous_crash()

    def _default_exit(self) -> None:  # pragma: no cover - terminates interactive Tk root
        try:
            self.master.quit()
            self.master.destroy()
        except Exception:
            pass

    def _attach_tip(self, key: str, *widgets: tk.Widget, custom_text: Optional[str] = None) -> None:
        text = custom_text if custom_text is not None else get_parameter_tooltip(key)
        group: list[ToolTip] = []
        for idx, w in enumerate(widgets):
            tip = ToolTip(w, text, palette=self.palette)
            group.append(tip)
            if idx == 0:
                self.tooltips[key] = tip
        if group:
            self._tooltip_groups[key] = group

    def _iter_all_tooltips(self) -> list[ToolTip]:
        seen: set[int] = set()
        out: list[ToolTip] = []
        for tip in self.tooltips.values():
            seen.add(id(tip))
            out.append(tip)
        for group in self._tooltip_groups.values():
            for tip in group:
                if id(tip) not in seen:
                    seen.add(id(tip))
                    out.append(tip)
        return out

    def _set_tip_text(self, key: str, text: str) -> None:
        group = self._tooltip_groups.get(key)
        if group:
            for tip in group:
                tip.set_text(text)
        elif key in self.tooltips:
            self.tooltips[key].set_text(text)

    def _make_card(self, parent: tk.Misc, padx: int = 14, pady: int = 12) -> tuple[tk.Frame, ttk.Frame]:
        outer = tk.Frame(
            parent,
            background=self.palette.card,
            highlightbackground=self.palette.border,
            highlightthickness=1,
            padx=padx,
            pady=pady,
        )
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="both", expand=True)
        self._cards.append(outer)
        return outer, inner

    # ---------- UI Construction ----------
    def _build(self) -> None:
        self.master.title(f"PDF to MuseScore {__version__} (homr {self.engine_version})")
        self.master.minsize(780, 400)

        self._has_musescore = bool(self.musescore_available())
        self._build_variables()
        self._build_header()
        self._build_dual_install_banner()
        self._build_crash_banner()
        self._build_full_score_guide_banner()

        # Two-column workspace body (left preview, right cards)
        workspace = ttk.Frame(self, style="App.TFrame")
        workspace.pack(fill="x", pady=(6, 4))
        workspace.columnconfigure(1, weight=1)
        self._workspace = workspace

        self.preview_pane = PdfPreviewPane(
            workspace,
            on_browse=self.on_load,
            on_toggle_page=self._on_toggle_preview_page,
            page_renderer=self.page_renderer,
            palette=self.palette,
        )
        self.preview_pane.grid(row=0, column=0, sticky="nsw", padx=(0, 12))

        right_col = ttk.Frame(workspace, style="App.TFrame")
        right_col.grid(row=0, column=1, sticky="nsew")

        self._build_source_card(right_col)
        self._build_score_card(right_col)
        self._build_action_card(right_col)

        self._build_log_drawer()
        self._build_footer()

        self._attach_traces()
        self._sync_source_ui()
        self._sync_score_mode_ui()
        self._sync_batch_ui()
        self._sync_part_options_badge()
        self._sync_preset_indicators()
        self._sync_transpose_hint()
        self._sync_pages_feedback()
        self._sync_log_drawer_packing()

    def _build_variables(self) -> None:
        self.file_var = tk.StringVar(self, value="No file selected")
        self.file_meta_var = tk.StringVar(
            self, value="Supports PDF, PNG, JPG, WebP, BMP, TIFF — 1 file or multiple parts"
        )
        self.pages_var = tk.StringVar(self, value="")
        self.pages_feedback_var = tk.StringVar(self, value="Leave empty to convert all pages")
        self.preset_badge_var = tk.StringVar(self, value="")

        tr_val = self._prefs.transpose_semitones
        self.dpi_var = tk.StringVar(self, value=str(self._prefs.render_dpi))
        self.preprocess_var = tk.StringVar(self, value=self._prefs.preprocess_mode)
        self.deskew_var = tk.BooleanVar(self, value=self._prefs.deskew)
        self.step_size_var = tk.StringVar(self, value=str(self._prefs.segnet_step_size))
        self.min_notehead_var = tk.StringVar(self, value=str(self._prefs.min_notehead_size))

        self.transpose_var = tk.StringVar(self, value=f"+{tr_val}" if tr_val > 0 else str(tr_val))
        self.transpose_hint_var = tk.StringVar(self, value="Original pitch")
        self.clef_var = tk.StringVar(self, value=self._prefs.clef_override)
        self.instrument_var = tk.StringVar(self, value=self._prefs.instrument_name)
        self.keep_breaks_var = tk.BooleanVar(self, value=self._prefs.keep_line_breaks)
        self.full_score_var = tk.BooleanVar(self, value=self._prefs.full_score)
        self.score_mode_var = tk.StringVar(self, value="full" if self._prefs.full_score else "single")
        self.full_score_width_var = tk.StringVar(self, value=str(self._prefs.full_score_target_width))
        self.score_mode_hint_var = tk.StringVar(self, value="")
        self._standard_dpi_memory: int = (
            self.config_.render_dpi if self._prefs.full_score else self._prefs.render_dpi
        )

        self.batch_output_mode_var = tk.StringVar(self, value="separate")
        default_batch_fmt = self._prefs.batch_output_format if self._has_musescore else ".musicxml"
        self.batch_format_var = tk.StringVar(self, value=default_batch_fmt)
        self.batch_summary_var = tk.StringVar(self, value="")
        self.batch_count_var = tk.StringVar(self, value="0 parts in queue")

        self.status_var = tk.StringVar(self, value="Select or drop a sheet music file to get started.")
        self.pct_var = tk.StringVar(self, value="0%")
        self.elapsed_var = tk.StringVar(self, value="")
        self.result_msg_var = tk.StringVar(self, value="")

    def _build_header(self) -> None:
        header = ttk.Frame(self, style="App.TFrame")
        header.pack(fill="x", pady=(0, 2))

        ttk.Label(
            header,
            text="Convert sheet music PDFs & photos into editable MuseScore & MusicXML scores",
            style="HeaderSub.TLabel",
        ).pack(side="left", anchor="w")

        right = ttk.Frame(header, style="App.TFrame")
        right.pack(side="right", anchor="e")

        self.theme_btn = ttk.Button(
            right,
            text="🌙 Dark",
            style="Secondary.TButton",
            command=self.toggle_theme,
        )
        self.theme_btn.pack(side="right")

        self.guide_btn = ttk.Button(
            right,
            text="✦ Tips & Limits",
            style="Guide.TButton",
            command=self.on_open_guide,
        )
        self.guide_btn.pack(side="right", padx=(0, 8))
        self._attach_tip("guide_btn", self.guide_btn, custom_text=GUIDE_BUTTON_TOOLTIP)

        # Packed dynamically only when a newer GitHub release is found
        self.update_btn = ttk.Button(
            right,
            text="",
            style="Update.TButton",
            command=self.on_update_clicked,
        )

    def _build_dual_install_banner(self) -> None:
        self.dual_install_banner = tk.Frame(
            self,
            background=self.palette.warn_bg,
            highlightbackground=self.palette.warn_border,
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        self.dual_install_dismiss_btn = ttk.Button(
            self.dual_install_banner,
            text="×",
            width=2,
            style="Secondary.TButton",
            command=self.on_dismiss_dual_install,
        )
        self.dual_install_dismiss_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "dual_install_dismiss",
            self.dual_install_dismiss_btn,
            custom_text="Dismiss this notice until an installed version changes",
        )

        self.dual_install_apps_btn = ttk.Button(
            self.dual_install_banner,
            text="Installed Apps",
            style="Secondary.TButton",
            command=self.on_open_installed_apps,
        )
        self.dual_install_apps_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "dual_install_apps",
            self.dual_install_apps_btn,
            custom_text="Open Windows Installed Apps settings to remove any duplicate installation",
        )

        self.dual_install_store_btn = ttk.Button(
            self.dual_install_banner,
            text="Open Microsoft Store",
            style="Secondary.TButton",
            command=self.on_open_store_page,
        )
        self._attach_tip(
            "dual_install_store",
            self.dual_install_store_btn,
            custom_text="Open PDF2MuseScore in the Microsoft Store app to check for updates",
        )

        self.dual_install_lbl = ttk.Label(
            self.dual_install_banner,
            text="",
            style="WarnBannerText.TLabel",
            wraplength=560,
            justify="left",
        )
        self.dual_install_lbl.pack(side="left", fill="x", expand=True)

    def _build_crash_banner(self) -> None:
        self.crash_banner = tk.Frame(
            self,
            background=self.palette.warn_bg,
            highlightbackground=self.palette.warn_border,
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        self.crash_dismiss_btn = ttk.Button(
            self.crash_banner,
            text="×",
            width=2,
            style="Secondary.TButton",
            command=self.on_dismiss_crash_banner,
        )
        self.crash_dismiss_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "crash_dismiss",
            self.crash_dismiss_btn,
            custom_text="Dismiss this previous crash notice",
        )

        self.crash_report_btn = ttk.Button(
            self.crash_banner,
            text="Report Previous Crash",
            style="Secondary.TButton",
            command=self.on_report_previous_crash,
        )
        self.crash_report_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "crash_report",
            self.crash_report_btn,
            custom_text="Inspect the sanitized crash log and send or save a bug report",
        )

        self.crash_banner_lbl = ttk.Label(
            self.crash_banner,
            text="",
            style="WarnBannerText.TLabel",
            wraplength=560,
            justify="left",
        )
        self.crash_banner_lbl.pack(side="left", fill="x", expand=True)

    def _build_full_score_guide_banner(self) -> None:
        self.full_score_guide_banner = tk.Frame(
            self,
            background=self.palette.accent_soft,
            highlightbackground=self.palette.accent,
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        self.full_score_guide_dismiss_btn = ttk.Button(
            self.full_score_guide_banner,
            text="×",
            width=2,
            style="Secondary.TButton",
            command=self.on_dismiss_full_score_guide,
        )
        self.full_score_guide_dismiss_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "full_score_guide_dismiss",
            self.full_score_guide_dismiss_btn,
            custom_text="Dismiss this Full Score tip banner (you can always reopen Tips & Limits in the header)",
        )

        self.full_score_guide_open_btn = ttk.Button(
            self.full_score_guide_banner,
            text="View Guide",
            style="Guide.TButton",
            command=self.on_open_guide,
        )
        self.full_score_guide_open_btn.pack(side="right", padx=(6, 0))
        self._attach_tip(
            "full_score_guide_open",
            self.full_score_guide_open_btn,
            custom_text="Open the Best Results & Known Limitations guide",
        )

        self.full_score_guide_lbl = ttk.Label(
            self.full_score_guide_banner,
            text=FULL_SCORE_BANNER_TEXT,
            style="InfoBannerText.TLabel",
            wraplength=580,
            justify="left",
        )
        self.full_score_guide_lbl.pack(side="left", fill="x", expand=True)

    def _build_source_card(self, parent: ttk.Frame) -> None:
        card_outer, card = self._make_card(parent, padx=14, pady=9)
        card_outer.pack(fill="x", pady=(0, 8))

        top_bar = ttk.Frame(card, style="Card.TFrame")
        top_bar.pack(fill="x")
        ttk.Label(top_bar, text="1. SOURCE & SCAN PRESET", style="SectionHeader.TLabel").pack(side="left")
        self.preset_pill_lbl = ttk.Label(top_bar, textvariable=self.preset_badge_var, style="AccentHint.TLabel")
        self.preset_pill_lbl.pack(side="right")

        file_row = ttk.Frame(card, style="Card.TFrame")
        file_row.pack(fill="x", pady=(6, 6))
        self._single_file_row = file_row
        # Pack buttons first on the right so long paths never squish the Load/Add buttons
        self.add_more_btn = ttk.Button(
            file_row,
            text="+ Add More...",
            style="Secondary.TButton",
            command=self.on_add_more_files,
        )
        self._attach_tip("add_more", self.add_more_btn, custom_text=BATCH_TOOLTIPS["add_more"])

        self.load_btn = ttk.Button(
            file_row,
            text="Load File...",
            style="CompactPrimary.TButton",
            command=self.on_load,
        )
        self.load_btn.pack(side="right", padx=(8, 0))
        self._attach_tip("load_files", self.load_btn, custom_text=BATCH_TOOLTIPS["load_files"])
        file_info = ttk.Frame(file_row, style="Card.TFrame")
        file_info.pack(side="left", fill="x", expand=True)
        ttk.Label(file_info, textvariable=self.file_var, style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(file_info, textvariable=self.file_meta_var, style="Hint.TLabel").pack(anchor="w", pady=(1, 0))

        # Batch queue panel (shown instead of single file row when Multiple Parts (Batch) mode is active)
        batch_frame = ttk.Frame(card, style="Card.TFrame")
        self.batch_queue_frame = batch_frame

        batch_bar = ttk.Frame(batch_frame, style="Card.TFrame")
        batch_bar.pack(fill="x", pady=(0, 6))
        self.batch_add_files_btn = ttk.Button(
            batch_bar,
            text="+ Add Files...",
            style="CompactPrimary.TButton",
            command=self.on_batch_add_files,
        )
        self.batch_add_files_btn.pack(side="left", padx=(0, 6))
        self._attach_tip("batch_add_files", self.batch_add_files_btn, custom_text=BATCH_TOOLTIPS["batch_add_files"])

        self.batch_add_folder_btn = ttk.Button(
            batch_bar,
            text="+ Add Folder...",
            style="Secondary.TButton",
            command=self.on_batch_add_folder,
        )
        self.batch_add_folder_btn.pack(side="left", padx=(0, 8))
        self._attach_tip("batch_add_folder", self.batch_add_folder_btn, custom_text=BATCH_TOOLTIPS["batch_add_folder"])

        self.batch_clear_btn = ttk.Button(
            batch_bar,
            text="Clear",
            style="Secondary.TButton",
            command=self.on_batch_clear,
        )
        self.batch_clear_btn.pack(side="right")
        self._attach_tip("batch_clear", self.batch_clear_btn, custom_text=BATCH_TOOLTIPS["batch_clear"])

        self.batch_remove_btn = ttk.Button(
            batch_bar,
            text="Remove",
            style="Secondary.TButton",
            command=self.on_batch_remove,
        )
        self.batch_remove_btn.pack(side="right", padx=(0, 6))
        self._attach_tip("batch_remove", self.batch_remove_btn, custom_text=BATCH_TOOLTIPS["batch_remove"])

        self.batch_down_btn = ttk.Button(
            batch_bar,
            text="↓",
            width=3,
            style="Stepper.TButton",
            command=lambda: self.move_batch_selected(1),
        )
        self.batch_down_btn.pack(side="right", padx=(0, 6))
        self._attach_tip("batch_move_down", self.batch_down_btn, custom_text=BATCH_TOOLTIPS["batch_move_down"])

        self.batch_up_btn = ttk.Button(
            batch_bar,
            text="↑",
            width=3,
            style="Stepper.TButton",
            command=lambda: self.move_batch_selected(-1),
        )
        self.batch_up_btn.pack(side="right", padx=(0, 4))
        self._attach_tip("batch_move_up", self.batch_up_btn, custom_text=BATCH_TOOLTIPS["batch_move_up"])

        self.batch_list_frame = tk.Frame(
            batch_frame,
            background=self.palette.input_bg,
            highlightbackground=self.palette.input_border,
            highlightthickness=1,
        )
        self.batch_list_frame.pack(fill="x")
        self.batch_scroll = ttk.Scrollbar(
            self.batch_list_frame,
            orient="vertical",
            style="Studio.Vertical.TScrollbar",
        )
        self.batch_scroll.pack(side="right", fill="y")
        self.batch_listbox = tk.Listbox(
            self.batch_list_frame,
            height=4,
            exportselection=False,
            activestyle="none",
            font=(self._ui_font, 9),
            background=self.palette.input_bg,
            foreground=self.palette.text,
            selectbackground=self.palette.accent,
            selectforeground=self.palette.accent_text,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            yscrollcommand=self.batch_scroll.set,
        )
        self.batch_listbox.pack(side="left", fill="x", expand=True, padx=4, pady=2)
        self.batch_scroll.configure(command=self.batch_listbox.yview)
        self.batch_listbox.bind("<<ListboxSelect>>", self._on_batch_select, add="+")

        ttk.Label(batch_frame, textvariable=self.batch_count_var, style="Hint.TLabel").pack(
            anchor="w", pady=(3, 0)
        )

        # Pages selector + live feedback (shown only when a multi-page document is loaded)
        pages_row = ttk.Frame(card, style="Card.TFrame")
        self._pages_row = pages_row
        pages_lbl = ttk.Label(pages_row, text="Pages:", style="Card.TLabel")
        pages_lbl.pack(side="left")
        self.pages_entry = ttk.Entry(pages_row, textvariable=self.pages_var, width=18, style="Studio.TEntry")
        self.pages_entry.pack(side="left", padx=(8, 10))
        self.pages_feedback_lbl = ttk.Label(pages_row, textvariable=self.pages_feedback_var, style="Hint.TLabel")
        self.pages_feedback_lbl.pack(side="left")
        self._attach_tip("pages", self.pages_entry, pages_lbl, custom_text=PAGES_TOOLTIP)

        # Scan type one-click presets
        preset_row = ttk.Frame(card, style="Card.TFrame")
        preset_row.pack(fill="x")
        self._preset_row = preset_row
        ttk.Label(preset_row, text="Scan Type:", style="Card.TLabel").pack(side="left", padx=(0, 8))
        for preset in SCAN_PRESETS:
            btn = ttk.Button(
                preset_row,
                text=preset.label,
                style="Preset.TButton",
                command=lambda k=preset.key: self.apply_preset(k),
            )
            btn.pack(side="left", padx=(0, 6))
            self.preset_buttons[preset.key] = btn
            self._attach_tip(f"preset_{preset.key}", btn, custom_text=PRESET_TOOLTIPS[preset.key])

    def _build_score_card(self, parent: ttk.Frame) -> None:
        card_outer, card = self._make_card(parent, padx=14, pady=9)
        card_outer.pack(fill="x", pady=(0, 8))

        ttk.Label(card, text="2. SCORE SETUP", style="SectionHeader.TLabel").pack(anchor="w", pady=(0, 6))

        mode_row = ttk.Frame(card, style="Card.TFrame")
        mode_row.pack(fill="x", pady=(0, 4))
        self._mode_row = mode_row
        mode_lbl = ttk.Label(mode_row, text="Score Mode:", style="Card.TLabel")
        mode_lbl.pack(side="left", padx=(0, 8))
        self.single_part_btn = ttk.Button(
            mode_row,
            text="Single Part",
            style="Preset.TButton",
            command=lambda: self.set_score_mode("single"),
        )
        self.single_part_btn.pack(side="left", padx=(0, 6))
        self._attach_tip("single_mode", self.single_part_btn, custom_text=BATCH_TOOLTIPS["single_mode"])

        self.batch_parts_btn = ttk.Button(
            mode_row,
            text="Multiple Parts (Batch)",
            style="Preset.TButton",
            command=lambda: self.set_score_mode("batch"),
        )
        self.batch_parts_btn.pack(side="left", padx=(0, 6))
        self._attach_tip("batch_mode", self.batch_parts_btn, custom_text=BATCH_TOOLTIPS["batch_mode"])

        self.full_score_btn = ttk.Button(
            mode_row,
            text="Full Score (Conductor)",
            style="Preset.TButton",
            command=lambda: self.set_score_mode("full"),
        )
        self.full_score_btn.pack(side="left")
        self.score_mode_buttons = {False: self.single_part_btn, True: self.full_score_btn}
        self._all_mode_buttons = {
            "single": self.single_part_btn,
            "batch": self.batch_parts_btn,
            "full": self.full_score_btn,
        }
        self._attach_tip("full_score", self.full_score_btn, mode_lbl)

        self.score_mode_hint_lbl = ttk.Label(
            card, textvariable=self.score_mode_hint_var, style="AccentHint.TLabel"
        )

        # Batch output options (shown only when Multiple Parts (Batch) mode is selected)
        batch_out = ttk.Frame(card, style="Card.TFrame")
        self.batch_output_frame = batch_out

        out_mode_row = ttk.Frame(batch_out, style="Card.TFrame")
        out_mode_row.pack(fill="x", pady=(4, 4))
        ttk.Label(out_mode_row, text="Output:", style="Card.TLabel").pack(side="left", padx=(0, 8))
        self.batch_separate_btn = ttk.Button(
            out_mode_row,
            text="Separate file per part",
            style="PresetActive.TButton",
            command=lambda: self.set_batch_output_mode("separate"),
        )
        self.batch_separate_btn.pack(side="left", padx=(0, 6))
        self._attach_tip("batch_separate", self.batch_separate_btn, custom_text=BATCH_TOOLTIPS["batch_separate"])

        self.batch_combine_btn = ttk.Button(
            out_mode_row,
            text="Combine into 1 part (Chain)",
            style="Preset.TButton",
            command=lambda: self.set_batch_output_mode("combine"),
        )
        self.batch_combine_btn.pack(side="left")
        self._attach_tip("batch_combine", self.batch_combine_btn, custom_text=BATCH_TOOLTIPS["batch_combine"])
        self.batch_output_buttons = {
            "separate": self.batch_separate_btn,
            "combine": self.batch_combine_btn,
        }

        fmt_row = ttk.Frame(batch_out, style="Card.TFrame")
        self._batch_format_row = fmt_row
        fmt_lbl = ttk.Label(fmt_row, text="Save format:", style="Card.TLabel")
        fmt_lbl.pack(side="left", padx=(0, 8))
        self.batch_format_combo = ttk.Combobox(
            fmt_row,
            textvariable=self.batch_format_var,
            values=[".mscz", ".musicxml"],
            width=12,
            state="readonly",
            style="Studio.TCombobox",
        )
        self.batch_format_combo.pack(side="left")
        self._attach_tip("batch_format", self.batch_format_combo, fmt_lbl, custom_text=BATCH_TOOLTIPS["batch_format"])

        self.batch_summary_lbl = ttk.Label(
            batch_out,
            textvariable=self.batch_summary_var,
            style="AccentHint.TLabel",
            wraplength=500,
            justify="left",
        )
        self.batch_summary_lbl.pack(anchor="w", pady=(3, 0))

        # Single divider separating primary Score Mode selection from optional drawers
        self._drawers_separator = ttk.Separator(card, orient="horizontal", style="Studio.TSeparator")
        self._drawers_separator.pack(fill="x", pady=(8, 6))

        # Optional Single-Part overrides (collapsed by default so beginners aren't confronted with a form)
        self.part_options_section = CollapsibleSection(
            card,
            title="Instrument, Clef & Transpose",
            expanded=False,
            palette=self.palette,
            card_surface=True,
            on_toggle=self._on_part_options_toggled,
        )
        self.part_options_section.pack(fill="x", pady=(0, 6))

        grid = ttk.Frame(self.part_options_section.content, style="Card.TFrame")
        grid.pack(fill="x")
        self._score_grid = grid
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(2, weight=1)

        # Col 0: Instrument
        c0 = ttk.Frame(grid, style="Card.TFrame")
        c0.grid(row=0, column=0, sticky="new", padx=(0, 10))
        inst_lbl = ttk.Label(c0, text="Instrument", style="Card.TLabel")
        inst_lbl.pack(anchor="w", pady=(0, 3))
        self.instrument_combo = ttk.Combobox(
            c0,
            textvariable=self.instrument_var,
            values=list(INSTRUMENT_PRESETS),
            width=14,
            style="Studio.TCombobox",
        )
        self.instrument_combo.pack(fill="x")
        self._attach_tip("instrument_name", self.instrument_combo, inst_lbl)

        # Col 1: Clef
        c1 = ttk.Frame(grid, style="Card.TFrame")
        c1.grid(row=0, column=1, sticky="new", padx=(0, 10))
        clef_lbl = ttk.Label(c1, text="Clef", style="Card.TLabel")
        clef_lbl.pack(anchor="w", pady=(0, 3))
        self.clef_combo = ttk.Combobox(
            c1,
            textvariable=self.clef_var,
            values=list(CLEF_CHOICES),
            width=10,
            state="readonly",
            style="Studio.TCombobox",
        )
        self.clef_combo.pack(fill="x")
        self._attach_tip("clef_override", self.clef_combo, clef_lbl)

        # Col 2: Transpose stepper
        c2 = ttk.Frame(grid, style="Card.TFrame")
        c2.grid(row=0, column=2, sticky="new")
        tr_lbl = ttk.Label(c2, text="Transpose (Half-Steps)", style="Card.TLabel")
        tr_lbl.pack(anchor="w", pady=(0, 3))
        tr_ctrl = ttk.Frame(c2, style="Card.TFrame")
        tr_ctrl.pack(fill="x")
        self.tr_minus_btn = ttk.Button(
            tr_ctrl, text="−", width=2, style="Stepper.TButton", command=lambda: self.step_transpose(-1)
        )
        self.tr_minus_btn.pack(side="left")
        self.transpose_entry = ttk.Entry(
            tr_ctrl, textvariable=self.transpose_var, width=5, justify="center", style="Studio.TEntry"
        )
        self.transpose_entry.pack(side="left", padx=4)
        self.tr_plus_btn = ttk.Button(
            tr_ctrl, text="+", width=2, style="Stepper.TButton", command=lambda: self.step_transpose(1)
        )
        self.tr_plus_btn.pack(side="left")
        ttk.Label(c2, textvariable=self.transpose_hint_var, style="Hint.TLabel").pack(anchor="w", pady=(2, 0))
        self._attach_tip("transpose_semitones", self.transpose_entry, tr_lbl)

        # Collapsible Advanced AI & Layout Drawer (compact 2-column grid to keep card narrow)
        self.advanced_section = CollapsibleSection(
            card,
            title="Advanced AI & Layout Settings",
            expanded=self._prefs.advanced_expanded,
            palette=self.palette,
            card_surface=True,
            on_toggle=self._on_drawer_toggled,
        )
        self.advanced_section.pack(fill="x")
        adv = self.advanced_section.content

        adv_grid = ttk.Frame(adv, style="Card.TFrame")
        adv_grid.pack(fill="x")
        adv_grid.columnconfigure(0, weight=1)
        adv_grid.columnconfigure(1, weight=1)

        # Row 0: Scan Quality (DPI) | Page Cleanup
        f_dpi = ttk.Frame(adv_grid, style="Card.TFrame")
        f_dpi.grid(row=0, column=0, sticky="ew", padx=(0, 10), pady=(0, 5))
        dpi_lbl = ttk.Label(f_dpi, text="Scan Quality (DPI):", style="Card.TLabel")
        dpi_lbl.pack(side="left")
        self.dpi_entry = ttk.Entry(f_dpi, textvariable=self.dpi_var, width=6, style="Studio.TEntry")
        self.dpi_entry.pack(side="right")
        self._attach_tip("render_dpi", self.dpi_entry, dpi_lbl)

        f_prep = ttk.Frame(adv_grid, style="Card.TFrame")
        f_prep.grid(row=0, column=1, sticky="ew", pady=(0, 5))
        prep_lbl = ttk.Label(f_prep, text="Page Cleanup:", style="Card.TLabel")
        prep_lbl.pack(side="left")
        self.preprocess_combo = ttk.Combobox(
            f_prep,
            textvariable=self.preprocess_var,
            values=list(PREPROCESS_MODES),
            width=10,
            state="readonly",
            style="Studio.TCombobox",
        )
        self.preprocess_combo.pack(side="right")
        self._attach_tip("preprocess_mode", self.preprocess_combo, prep_lbl)

        # Row 1: Reading Thoroughness | Smallest Note Size
        f_step = ttk.Frame(adv_grid, style="Card.TFrame")
        f_step.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(0, 5))
        step_lbl = ttk.Label(f_step, text="Reading Thoroughness (px):", style="Card.TLabel")
        step_lbl.pack(side="left")
        self.step_entry = ttk.Entry(f_step, textvariable=self.step_size_var, width=6, style="Studio.TEntry")
        self.step_entry.pack(side="right")
        self._attach_tip("segnet_step_size", self.step_entry, step_lbl)

        f_nh = ttk.Frame(adv_grid, style="Card.TFrame")
        f_nh.grid(row=1, column=1, sticky="ew", pady=(0, 5))
        nh_lbl = ttk.Label(f_nh, text="Smallest Note Size (px):", style="Card.TLabel")
        nh_lbl.pack(side="left")
        self.notehead_entry = ttk.Entry(f_nh, textvariable=self.min_notehead_var, width=6, style="Studio.TEntry")
        self.notehead_entry.pack(side="right")
        self._attach_tip("min_notehead_size", self.notehead_entry, nh_lbl)

        # Row 2: Deskew checkbox | Keep Line Breaks + Reset Defaults
        self.deskew_check = ttk.Checkbutton(
            adv_grid, text="Straighten Tilted Page", variable=self.deskew_var, style="Studio.TCheckbutton"
        )
        self.deskew_check.grid(row=2, column=0, sticky="w", padx=(0, 10))
        self._attach_tip("deskew", self.deskew_check)

        f_brk = ttk.Frame(adv_grid, style="Card.TFrame")
        f_brk.grid(row=2, column=1, sticky="ew")
        self.keep_breaks_check = ttk.Checkbutton(
            f_brk,
            text="Keep Line Breaks",
            variable=self.keep_breaks_var,
            style="Studio.TCheckbutton",
        )
        self.keep_breaks_check.pack(side="left", padx=(0, 12))
        self._attach_tip("keep_line_breaks", self.keep_breaks_check)

        self.reset_opts_btn = ttk.Button(
            f_brk,
            text="Reset",
            style="Secondary.TButton",
            command=self.on_reset_options,
        )
        self.reset_opts_btn.pack(side="right", padx=(8, 0))

        # Row 3: Full Score Target Width (shown only when Full Score Mode is selected)
        f_fsw = ttk.Frame(adv_grid, style="Card.TFrame")
        self._full_score_width_frame = f_fsw
        fsw_lbl = ttk.Label(f_fsw, text="Full Score Width (px):", style="Card.TLabel")
        fsw_lbl.pack(side="left")
        self.full_score_width_entry = ttk.Entry(
            f_fsw, textvariable=self.full_score_width_var, width=6, style="Studio.TEntry"
        )
        self.full_score_width_entry.pack(side="right")
        self._attach_tip("full_score_target_width", self.full_score_width_entry, fsw_lbl)

        self._single_part_widgets = (
            self.instrument_combo,
            self.clef_combo,
            self.transpose_entry,
            self.tr_minus_btn,
            self.tr_plus_btn,
        )
        self._option_widgets = (
            self.dpi_entry,
            self.preprocess_combo,
            self.deskew_check,
            self.step_entry,
            self.notehead_entry,
            self.keep_breaks_check,
            self.full_score_width_entry,
            self.transpose_entry,
            self.tr_minus_btn,
            self.tr_plus_btn,
            self.clef_combo,
            self.instrument_combo,
            self.reset_opts_btn,
        )

    def _build_action_card(self, parent: ttk.Frame) -> None:
        card_outer, card = self._make_card(parent, padx=14, pady=12)
        card_outer.pack(fill="x")

        btn_row = ttk.Frame(card, style="Card.TFrame")
        btn_row.pack(fill="x")

        cta_label = self._primary_cta_label()
        self.convert_btn = ttk.Button(
            btn_row,
            text=cta_label,
            style="Primary.TButton",
            command=self.on_convert,
            state="disabled",
        )
        self.convert_btn.pack(side="left", fill="x", expand=True)

        self.abort_btn = ttk.Button(
            btn_row,
            text="Abort",
            style="Danger.TButton",
            command=self.on_abort,
            state="disabled",
        )

        self.progress = ttk.Progressbar(card, maximum=100, style="Studio.Horizontal.TProgressbar")
        self._progress_visible = False

        status_row = ttk.Frame(card, style="Card.TFrame")
        status_row.pack(fill="x", pady=(8, 0))
        self._status_row = status_row
        ttk.Label(status_row, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        self.pct_lbl = ttk.Label(status_row, textvariable=self.pct_var, style="Card.TLabel")
        self.elapsed_lbl = ttk.Label(status_row, textvariable=self.elapsed_var, style="Hint.TLabel")

        # Inline success banner (hidden until a conversion completes)
        self.result_banner = tk.Frame(
            card,
            background=self.palette.success_bg,
            highlightbackground=self.palette.success_border,
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        self.reveal_result_btn = ttk.Button(
            self.result_banner,
            text="Show Folder",
            style="Secondary.TButton",
            command=self.on_reveal_result,
        )
        self.reveal_result_btn.pack(side="right", padx=(6, 0))

        self.open_result_btn = ttk.Button(
            self.result_banner,
            text="Open in MuseScore",
            style="Success.TButton",
            command=self.on_open_result,
        )
        self.open_result_btn.pack(side="right", padx=(8, 0))

        self.result_text_lbl = ttk.Label(
            self.result_banner,
            textvariable=self.result_msg_var,
            style="BannerText.TLabel",
        )
        self.result_text_lbl.pack(side="left", fill="x", expand=True)

    def _build_log_drawer(self) -> None:
        expanded = bool(self._prefs.log_expanded)
        self.log_section = CollapsibleSection(
            self,
            title="Activity Log",
            expanded=expanded,
            palette=self.palette,
            card_surface=False,
            on_toggle=self._on_drawer_toggled,
        )
        self.log_section.pack(fill="both" if expanded else "x", expand=expanded, pady=(4, 0))

        self.log_warn_pill = self._create_log_filter_pill(
            key="log_warn_pill",
            filter_mode="WARNING",
            tooltip="Filter Warnings\nClick to show only warning entries from the current run.",
        )
        self.log_err_pill = self._create_log_filter_pill(
            key="log_err_pill",
            filter_mode="ERROR",
            tooltip="Filter Errors\nClick to show only error entries from the current run.",
        )
        self.log_all_pill = self._create_log_filter_pill(
            key="log_all_pill",
            filter_mode="ALL",
            tooltip="Show Full Log\nClear the active filter and restore all Activity Log entries.",
            text="Show all",
        )
        self._sync_log_filter_pills()

        self.log_frame = tk.Frame(
            self.log_section.content,
            background=self.palette.log_bg,
            highlightbackground=self.palette.border_strong,
            highlightthickness=1,
        )
        self.log_frame.pack(fill="both", expand=True)

        self.log_scroll = ttk.Scrollbar(
            self.log_frame,
            orient="vertical",
            style="Studio.Vertical.TScrollbar",
        )
        self.log_scroll.pack(side="right", fill="y")

        self.log_text = tk.Text(
            self.log_frame,
            height=4,
            state="disabled",
            font=(self._mono_font, 8),
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=8,
            pady=6,
            yscrollcommand=self.log_scroll.set,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_scroll.configure(command=self.log_text.yview)

    def _create_log_filter_pill(
        self,
        *,
        key: str,
        filter_mode: str,
        tooltip: str,
        text: str = "",
    ) -> tk.Label:
        pill = tk.Label(
            self.log_section.header_frame,
            text=text,
            font=(self._ui_font, 8, "bold"),
            padx=7,
            pady=1,
            highlightthickness=1,
            cursor="hand2",
        )
        pill.bind("<Button-1>", lambda _e, m=filter_mode: self._on_log_pill_click(m))
        self._attach_tip(key, pill, custom_text=tooltip)
        return pill

    def _log_pill_colors(self, kind: str, active: bool) -> tuple[str, str, str]:
        """Return ``(background, foreground, border)`` colors for a log filter pill."""
        p = self.palette
        if kind == "WARNING":
            if active:
                if p.is_dark:
                    return ("#F59E0B", "#0F172A", "#FCD34D")
                return ("#B45309", "#FFFFFF", "#92400E")
            return (p.warn_bg, p.warn_text, p.warn_border)
        if kind == "ERROR":
            if active:
                return ("#DC2626" if p.is_dark else p.danger, "#FFFFFF", "#FCA5A5" if p.is_dark else "#991B1B")
            return (p.danger_soft, p.danger, "#991B1B" if p.is_dark else "#FCA5A5")
        return (p.pill_bg, p.pill_text, p.border_strong)

    def _sync_log_filter_pills(self) -> None:
        warn_active = self._log_filter == "WARNING"
        err_active = self._log_filter == "ERROR"
        show_warn = self._log_warning_count > 0
        show_err = self._log_error_count > 0
        show_all = self._log_filter != "ALL"

        specs: list[tuple[tk.Label, str, str, bool, bool, int]] = [
            (
                self.log_warn_pill,
                "WARNING",
                f"⚠ {self._log_warning_count} warning(s)",
                warn_active,
                show_warn,
                8,
            ),
            (
                self.log_err_pill,
                "ERROR",
                f"✕ {self._log_error_count} error(s)",
                err_active,
                show_err,
                6 if show_warn else 8,
            ),
            (
                self.log_all_pill,
                "ALL",
                "Show all",
                False,
                show_all,
                6 if (show_warn or show_err) else 8,
            ),
        ]
        for widget, kind, label_text, active, _vis, _pad in specs:
            bg, fg, bd = self._log_pill_colors(kind, active)
            widget.configure(
                text=label_text,
                background=bg,
                foreground=fg,
                highlightbackground=bd,
                highlightcolor=bd,
            )

        self._set_tip_text(
            "log_warn_pill",
            "Showing Warnings Only\nClick again to show the full Activity Log."
            if warn_active
            else "Filter Warnings\nClick to show only warning entries from the current run.",
        )
        self._set_tip_text(
            "log_err_pill",
            "Showing Errors Only\nClick again to show the full Activity Log."
            if err_active
            else "Filter Errors\nClick to show only error entries from the current run.",
        )

        # Repack only when visibility or pad dependencies change to preserve canonical left-to-right order
        target_state = tuple((vis, pad) for _w, _k, _t, _a, vis, pad in specs)
        if getattr(self, "_log_pills_pack_state", None) != target_state:
            for widget, _k, _t, _a, _vis, _pad in specs:
                widget.pack_forget()
            for widget, _k, _t, _a, vis, pad in specs:
                if vis:
                    widget.pack(side="left", padx=(pad, 0))
            self._log_pills_pack_state = target_state

    def _matches_log_filter(self, tag: str, log_filter: Optional[str] = None) -> bool:
        active = self._log_filter if log_filter is None else log_filter
        if active == "WARNING":
            return tag == "WARNING"
        if active == "ERROR":
            return tag in ("ERROR", "CRITICAL")
        return True

    def _render_log_entries(self) -> None:
        if self._log_filter == "ALL":
            entries = self._log_entries
        else:
            entries = [
                (tag, text)
                for tag, text in self._log_entries[self._log_run_start :]
                if self._matches_log_filter(tag)
            ]
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        for tag, text in entries:
            self.log_text.insert("end", text + "\n", (tag,))
        self.log_text.yview_moveto(1.0)
        self.log_text.configure(state="disabled")

    def _hide_log_pill_tooltips(self) -> None:
        for key in ("log_warn_pill", "log_err_pill", "log_all_pill"):
            self.tooltips[key].hide()

    def _set_log_filter(self, filter_mode: str, *, expand_drawer: bool = False) -> None:
        normalized = filter_mode if filter_mode in ("ALL", "WARNING", "ERROR") else "ALL"
        self._hide_log_pill_tooltips()
        if expand_drawer and normalized != "ALL" and not self.log_section.is_expanded:
            self.log_section.set_expanded(True)
        if normalized != self._log_filter:
            self._log_filter = normalized
            self._render_log_entries()
            log.debug("Activity Log filter set to %s", normalized)
        self._sync_log_filter_pills()

    def _on_log_pill_click(self, filter_mode: str) -> str:
        if filter_mode == "ALL":
            self._set_log_filter("ALL")
        else:
            target = "ALL" if self._log_filter == filter_mode else filter_mode
            self._set_log_filter(target, expand_drawer=target != "ALL")
        return "break"

    def _reset_log_run_state(self) -> None:
        self._log_warning_count = 0
        self._log_error_count = 0
        self._log_run_start = len(self._log_entries)
        was_filtered = self._log_filter != "ALL"
        self._log_filter = "ALL"
        self.log_section.set_badge("")
        if was_filtered:
            self._render_log_entries()
        self._sync_log_filter_pills()

    def _build_footer(self) -> None:
        footer = ttk.Frame(self, style="App.TFrame")
        footer.pack(fill="x", pady=(8, 0))

        self.credit_label = ttk.Label(footer, text=AUTHOR_CREDIT, style="Footer.TLabel")
        self.credit_label.pack(side="left")

        has_ms = self._has_musescore
        ms_text = "● MuseScore detected" if has_ms else "○ MusicXML export mode"
        ms_style = "FooterBadgeOk.TLabel" if has_ms else "FooterBadgeMuted.TLabel"
        self.ms_badge_lbl = ttk.Label(footer, text=ms_text, style=ms_style)
        self.ms_badge_lbl.pack(side="left", padx=(12, 0))

        self.edition_badge_lbl: Optional[ttk.Label] = None
        if self._store_mode:
            self.edition_badge_lbl = ttk.Label(
                footer,
                text="Microsoft Store",
                style="FooterBadgeMuted.TLabel",
            )
            self.edition_badge_lbl.pack(side="left", padx=(12, 0))

        self.logs_btn = ttk.Button(footer, text="Open log folder", style="Ghost.TButton", command=self.on_open_logs)
        self.logs_btn.pack(side="right")

        self.feedback_btn = ttk.Button(footer, text="Feedback", style="Ghost.TButton", command=self.on_open_feedback)
        self.feedback_btn.pack(side="right", padx=(0, 8))
        self._attach_tip(
            "feedback_link",
            self.feedback_btn,
            custom_text="Send Feedback or Report a Bug\nSend a privacy-sanitized report directly (no GitHub account required).",
        )

        self.github_btn = ttk.Button(footer, text="GitHub ★", style="Ghost.TButton", command=self.on_open_github)
        self.github_btn.pack(side="right", padx=(0, 4))
        self._attach_tip(
            "github_link",
            self.github_btn,
            custom_text="Open Source on GitHub\nView the source code, release notes, or star PDF2MuseScore!",
        )

    def _primary_cta_label(self) -> str:
        mode = self.score_mode_var.get() if hasattr(self, "score_mode_var") else "single"
        if mode == "batch":
            count = len(self.batch_files)
            combine = self.batch_output_mode_var.get() == "combine"
            if combine:
                if count <= 0:
                    return "♪  Add Files Above to Combine..."
                return f"♪  Combine {count} File{'s' if count != 1 else ''} & Save as One Part..."
            if count <= 0:
                return "♪  Add Parts Above to Convert..."
            return f"♪  Convert {count} Part{'s' if count != 1 else ''} & Choose Output Folder..."
        if self._has_musescore:
            return "♪  Convert & Save as MuseScore (.mscz)..."
        return "♪  Convert & Save as MusicXML (.musicxml)..."

    def _sync_convert_button(self) -> None:
        if not hasattr(self, "convert_btn"):
            return
        self.convert_btn.configure(text=self._primary_cta_label())
        mode = self.score_mode_var.get()
        ready = bool(self.batch_files) if mode == "batch" else (self.pdf is not None)
        self.convert_btn.configure(state="disabled" if (self._busy or not ready) else "normal")

    # ---------- Traces & Reactive UI State ----------
    def _attach_traces(self) -> None:
        for var in (
            self.dpi_var,
            self.preprocess_var,
            self.deskew_var,
            self.step_size_var,
            self.min_notehead_var,
            self.keep_breaks_var,
            self.full_score_var,
            self.full_score_width_var,
        ):
            var.trace_add("write", lambda *_a: self._sync_preset_indicators())

        self.transpose_var.trace_add("write", lambda *_a: self._sync_transpose_hint())
        self.pages_var.trace_add("write", lambda *_a: self._sync_pages_feedback())
        for var in (self.instrument_var, self.clef_var, self.transpose_var):
            var.trace_add("write", lambda *_a: self._sync_part_options_badge())
        for var in (self.batch_output_mode_var, self.batch_format_var):
            var.trace_add("write", lambda *_a: self._sync_batch_ui())

    def _sync_source_ui(self) -> None:
        is_batch = self.score_mode_var.get() == "batch"
        is_full = self.score_mode_var.get() == "full"
        has_file = self.pdf is not None
        is_multipage = (not is_batch) and has_file and self.total_pages > 1

        if is_batch:
            if self._single_file_row.winfo_manager():
                self._single_file_row.pack_forget()
            if self._pages_row.winfo_manager():
                self._pages_row.pack_forget()
            if not self.batch_queue_frame.winfo_manager():
                self.batch_queue_frame.pack(fill="x", pady=(6, 6), before=self._preset_row)
            self.preview_pane.set_pick_enabled(False)
        else:
            if self.batch_queue_frame.winfo_manager():
                self.batch_queue_frame.pack_forget()
            if not self._single_file_row.winfo_manager():
                self._single_file_row.pack(fill="x", pady=(6, 6), before=self._preset_row)
            if has_file:
                self.load_btn.configure(text="Change File...", style="Secondary.TButton")
                if not is_full:
                    if not self.add_more_btn.winfo_manager():
                        self.add_more_btn.pack(side="right", padx=(6, 0), before=self.load_btn)
                elif self.add_more_btn.winfo_manager():
                    self.add_more_btn.pack_forget()
            else:
                self.load_btn.configure(text="Load File...", style="CompactPrimary.TButton")
                if self.add_more_btn.winfo_manager():
                    self.add_more_btn.pack_forget()

            if is_multipage:
                if not self._pages_row.winfo_manager():
                    self._pages_row.pack(fill="x", pady=(2, 8), before=self._preset_row)
                    log.debug("Shown Pages selector row (pages=%d)", self.total_pages)
            elif self._pages_row.winfo_manager():
                self._pages_row.pack_forget()
                log.debug("Hidden Pages selector row (has_file=%s, pages=%d)", has_file, self.total_pages)
            self.preview_pane.set_pick_enabled(True)
        self._sync_convert_button()

    @staticmethod
    def _format_batch_status_label(status: str, err_msg: str = "") -> str:
        labels = {
            "pending": "Pending",
            "converting": "Converting...",
            "done": "✓ Done",
            "failed": f"✕ Failed ({err_msg})" if err_msg else "✕ Failed",
            "cancelled": "Cancelled",
        }
        return labels.get(status, status or "Pending")

    def _refresh_batch_listbox(self, *, select_index: Optional[int] = None) -> None:
        if not hasattr(self, "batch_listbox"):
            return
        cur_sel = self.batch_listbox.curselection()
        target_sel = select_index if select_index is not None else (cur_sel[0] if cur_sel else None)
        self.batch_listbox.delete(0, "end")
        for idx, src in enumerate(self.batch_files):
            pg = self._batch_page_counts.get(src, 1)
            st = self._batch_statuses.get(idx, "pending")
            err = self._batch_errors.get(idx, "")
            st_lbl = self._format_batch_status_label(st, err)
            self.batch_listbox.insert("end", f"{idx + 1}. {src.name}  ({pg} page{'s' if pg != 1 else ''})  —  {st_lbl}")
        if self.batch_files:
            if target_sel is None or not (0 <= target_sel < len(self.batch_files)):
                target_sel = 0
            self.batch_listbox.selection_clear(0, "end")
            self.batch_listbox.selection_set(target_sel)
            self.batch_listbox.activate(target_sel)
            self.batch_listbox.see(target_sel)
        n = len(self.batch_files)
        self.batch_count_var.set(
            "No files in queue yet — click '+ Add Files...', '+ Add Folder...', or drop files here"
            if n == 0
            else f"{n} file{'s' if n != 1 else ''} in queue (all pages of each file will be converted)"
        )
        self.batch_add_files_btn.configure(style="CompactPrimary.TButton" if n == 0 else "Secondary.TButton")

    def set_batch_output_mode(self, mode: str) -> None:
        """Switch Batch output between ``'separate'`` and ``'combine'``."""
        target = "combine" if (mode or "").strip().lower() == "combine" else "separate"
        if self.batch_output_mode_var.get() == target:
            self._sync_batch_ui()
            return
        self.batch_output_mode_var.set(target)
        self._fit_window_to_content(shrink=(target == "combine"))
        log.debug("Batch output mode switched to %s", target)

    def _sync_batch_ui(self) -> None:
        if self._trace_guard or not hasattr(self, "batch_listbox"):
            return
        self._refresh_batch_listbox()
        combine = self.batch_output_mode_var.get() == "combine"
        active_out = "combine" if combine else "separate"
        for out_key, btn in self.batch_output_buttons.items():
            btn.configure(style="PresetActive.TButton" if out_key == active_out else "Preset.TButton")
        if not combine and self._has_musescore:
            if not self._batch_format_row.winfo_manager():
                self._batch_format_row.pack(fill="x", pady=(2, 2), before=self.batch_summary_lbl)
        elif self._batch_format_row.winfo_manager():
            self._batch_format_row.pack_forget()

        n = len(self.batch_files)
        fmt = self.batch_format_var.get() if self._has_musescore else ".musicxml"
        fmt_label = "MuseScore (.mscz)" if fmt == ".mscz" else "MusicXML (.musicxml)"
        if combine:
            if n == 0:
                summary = "Add 2 or more files above — they will be joined in order into 1 score file."
            else:
                summary = f"Will combine {n} file{'s' if n != 1 else ''} (in list order) into 1 score file you name."
        else:
            if n == 0:
                summary = f"Add parts above — each file will be saved as its own {fmt_label} file."
            else:
                summary = f"Will save {n} separate {fmt_label} file{'s' if n != 1 else ''} into a folder you choose."
        self.batch_summary_var.set(summary)
        self._sync_batch_action_states()
        self._sync_convert_button()

    def _sync_batch_action_states(self) -> None:
        if not hasattr(self, "batch_listbox"):
            return
        busy = self._busy
        n = len(self.batch_files)
        sel = self.batch_listbox.curselection()
        idx = sel[0] if sel else -1
        self.batch_add_files_btn.configure(state="disabled" if busy else "normal")
        self.batch_add_folder_btn.configure(state="disabled" if busy else "normal")
        self.batch_remove_btn.configure(state="normal" if (not busy and idx >= 0) else "disabled")
        self.batch_clear_btn.configure(state="normal" if (not busy and n > 0) else "disabled")
        self.batch_up_btn.configure(state="normal" if (not busy and idx > 0) else "disabled")
        self.batch_down_btn.configure(state="normal" if (not busy and 0 <= idx < n - 1) else "disabled")
        for btn in self.batch_output_buttons.values():
            btn.configure(state="disabled" if busy else "normal")
        self.batch_format_combo.configure(state="disabled" if busy else "readonly")

    def _on_part_options_toggled(self, expanded: bool) -> None:
        log.debug("Part options drawer toggled (expanded=%s)", expanded)
        self._fit_window_to_content(shrink=not expanded)

    def _sync_part_options_badge(self) -> None:
        if self._trace_guard:
            return
        parts: list[str] = []
        inst = (self.instrument_var.get() or "").strip()
        if inst and inst.lower() != "auto":
            parts.append(inst)
        clef = (self.clef_var.get() or "").strip().lower()
        if clef and clef != "auto":
            parts.append(clef.capitalize())
        tr_raw = (self.transpose_var.get() or "").strip()
        try:
            semi = int(tr_raw)
        except ValueError:
            parts.append("Transpose invalid")
        else:
            if semi != 0:
                parts.append(f"+{semi}" if semi > 0 else str(semi))
        badge = " · ".join(parts)
        tone = "warn" if "invalid" in badge.lower() else "accent"
        self.part_options_section.set_badge(badge, tone=tone)

    def _sync_log_drawer_packing(self) -> None:
        expanded = bool(self.log_section.is_expanded)
        self.log_section.pack_configure(fill="both" if expanded else "x", expand=expanded)
        log.debug("Log drawer packing updated (expanded=%s)", expanded)

    def _set_abort_visible(self, visible: bool) -> None:
        currently = bool(self.abort_btn.winfo_manager())
        if visible and not currently:
            self.abort_btn.pack(side="left", padx=(8, 0))
            log.debug("Abort button shown")
        elif not visible and currently:
            self.abort_btn.pack_forget()
            log.debug("Abort button hidden")

    def _set_progress_visible(self, visible: bool) -> None:
        want = bool(visible)
        if want == self._progress_visible:
            return
        self._progress_visible = want
        if want:
            self.progress.pack(fill="x", pady=(10, 4), before=self._status_row)
            self._status_row.pack_configure(pady=(0, 0))
            self.pct_lbl.pack(side="right")
            self.elapsed_lbl.pack(side="right", padx=(0, 8))
        else:
            self.progress.pack_forget()
            self._status_row.pack_configure(pady=(8, 0))
            self.pct_lbl.pack_forget()
            self.elapsed_lbl.pack_forget()
        log.debug("Progress bar visibility changed: %s", want)
        self._fit_window_to_content(shrink=not want)

    def _sync_preset_indicators(self) -> None:
        if self._trace_guard:
            return
        matched: Optional[str] = None
        adv_customized = False
        try:
            opts = self.collect_options()
            matched = detect_scan_preset(opts)
            defaults = ConversionOptions()
            expected_dpi = FULL_SCORE_DEFAULT_DPI if opts.full_score else defaults.render_dpi
            adv_customized = any(
                (
                    opts.render_dpi != expected_dpi,
                    opts.preprocess_mode != defaults.preprocess_mode,
                    opts.deskew != defaults.deskew,
                    opts.segnet_step_size != defaults.segnet_step_size,
                    opts.min_notehead_size != defaults.min_notehead_size,
                    opts.keep_line_breaks != defaults.keep_line_breaks,
                    opts.full_score_target_width != defaults.full_score_target_width,
                )
            )
        except OptionsError:
            adv_customized = True

        for key, btn in self.preset_buttons.items():
            btn.configure(style="PresetActive.TButton" if key == matched else "Preset.TButton")

        self.preset_badge_var.set("" if matched is not None else "Custom")

        self.advanced_section.set_badge("Customized" if adv_customized else "", tone="accent")

    def _sync_transpose_hint(self) -> None:
        raw = self.transpose_var.get().strip()
        try:
            semi = int(raw)
        except ValueError:
            self.transpose_hint_var.set("Enter integer (-24..+24)")
            return
        self.transpose_hint_var.set(format_transpose_label(semi))

    def _sync_pages_feedback(self) -> None:
        spec = self.pages_var.get().strip()
        if not self.pdf or self.total_pages <= 0:
            self.pages_feedback_var.set(f"Range: {spec}" if spec else "Leave empty to convert all pages")
            self.pages_feedback_lbl.configure(style="Hint.TLabel")
            self.preview_pane.update_selection_state(None)
            return

        if not spec or spec.lower() == "all":
            self.pages_feedback_var.set(
                f"Converting all {self.total_pages} page{'s' if self.total_pages != 1 else ''}"
            )
            self.pages_feedback_lbl.configure(style="Hint.TLabel")
            self.preview_pane.update_selection_state(None)
            return

        try:
            selected = parse_page_spec(spec, self.total_pages)
        except Exception as exc:
            self.pages_feedback_var.set(str(exc))
            self.pages_feedback_lbl.configure(style="ErrorHint.TLabel")
            self.preview_pane.update_selection_state(None)
            return

        self.pages_feedback_var.set(f"Converting {len(selected)} of {self.total_pages} page(s)")
        self.pages_feedback_lbl.configure(style="AccentHint.TLabel")
        self.preview_pane.update_selection_state(set(selected))

    def _on_toggle_preview_page(self, page: int) -> None:
        if not self.pdf or self.total_pages <= 0 or self._busy:
            return
        try:
            new_spec = toggle_page_in_spec(self.pages_var.get(), page, self.total_pages)
        except Exception:
            new_spec = str(page)
        self.pages_var.set(new_spec)

    # ---------- Theme & Shortcuts ----------
    def apply_theme(self, name: str) -> None:
        self.theme_name = "dark" if (name or "").strip().lower() == "dark" else "light"
        p = get_theme(self.theme_name)
        self.palette = p

        configure_ttk_style(self._style, p, self._ui_font)
        try:
            self.master.configure(background=p.bg)
            self.master.option_add("*TCombobox*Listbox.background", p.input_bg)
            self.master.option_add("*TCombobox*Listbox.foreground", p.text)
            self.master.option_add("*TCombobox*Listbox.selectBackground", p.accent)
            self.master.option_add("*TCombobox*Listbox.selectForeground", p.accent_text)
        except Exception:
            pass
        apply_windows_titlebar_theme(self.master, p.is_dark)

        for card in self._cards:
            card.configure(background=p.card, highlightbackground=p.border)

        self.preview_pane.apply_theme(p)
        self.part_options_section.apply_theme(p)
        self.advanced_section.apply_theme(p)
        self.log_section.apply_theme(p)
        self._sync_log_filter_pills()
        self._sync_part_options_badge()
        self.dual_install_banner.configure(background=p.warn_bg, highlightbackground=p.warn_border)
        self.crash_banner.configure(background=p.warn_bg, highlightbackground=p.warn_border)
        self.full_score_guide_banner.configure(background=p.accent_soft, highlightbackground=p.accent)
        self.result_banner.configure(background=p.success_bg, highlightbackground=p.success_border)
        self.log_frame.configure(background=p.log_bg, highlightbackground=p.border_strong)
        if hasattr(self, "batch_list_frame"):
            self.batch_list_frame.configure(background=p.input_bg, highlightbackground=p.input_border)
            self.batch_listbox.configure(
                background=p.input_bg,
                foreground=p.text,
                selectbackground=p.accent,
                selectforeground=p.accent_text,
            )

        self.log_text.configure(
            background=p.log_bg,
            foreground=p.log_fg,
            insertbackground=p.log_fg,
        )
        self.log_text.tag_configure("DEBUG", foreground=p.log_debug)
        self.log_text.tag_configure("INFO", foreground=p.log_fg)
        self.log_text.tag_configure("WARNING", foreground=p.log_warn)
        self.log_text.tag_configure("ERROR", foreground=p.log_err)
        self.log_text.tag_configure("CRITICAL", foreground=p.log_err)

        for tip in self._iter_all_tooltips():
            tip.set_palette(p)

        self.theme_btn.configure(text="☀ Light" if p.is_dark else "🌙 Dark")
        self._sync_score_mode_ui()
        self._sync_preset_indicators()
        self._sync_batch_ui()

        if self._guide_dialog is not None and self._guide_dialog.is_open():
            self._guide_dialog.apply_theme(p)

        if self._completion_popup is not None and self._completion_popup.winfo_exists():
            try:
                self._completion_popup.configure(bg=p.card)
                if self._completion_accent is not None and self._completion_accent.winfo_exists():
                    self._completion_accent.configure(bg=p.success_border)
                if self._master_window_state() != "withdrawn":
                    apply_windows_titlebar_theme(self._completion_popup, p.is_dark)
            except Exception:
                pass

        if self._error_popup is not None and self._error_popup.winfo_exists():
            try:
                self._error_popup.configure(bg=p.card)
                if self._error_accent is not None and self._error_accent.winfo_exists():
                    self._error_accent.configure(bg=p.accent if self._active_error_is_feedback else p.danger)
                note_w = self._error_widgets.get("note_text")
                if note_w is not None and note_w.winfo_exists():
                    note_w.configure(
                        background=p.input_bg,
                        foreground=p.text,
                        insertbackground=p.text,
                        highlightbackground=p.input_border,
                        highlightcolor=p.accent,
                    )
                prev_frame = self._error_widgets.get("preview_frame")
                if prev_frame is not None and prev_frame.winfo_exists():
                    prev_frame.configure(background=p.log_bg, highlightbackground=p.border_strong)
                prev_w = self._error_widgets.get("preview_text")
                if prev_w is not None and prev_w.winfo_exists():
                    prev_w.configure(background=p.log_bg, foreground=p.log_fg, insertbackground=p.log_fg)
                link_w = self._error_widgets.get("issue_link")
                if link_w is not None and link_w.winfo_exists():
                    link_w.configure(
                        background=p.card,
                        foreground=p.accent,
                        activebackground=p.card,
                        activeforeground=p.accent_hover,
                    )
                refresh_attach = self._error_widgets.get("refresh_attach_card")
                if callable(refresh_attach):
                    refresh_attach(p)
                refresh_ki = self._error_widgets.get("refresh_known_issues_banner")
                if callable(refresh_ki):
                    refresh_ki(p)
                tip_w = self._error_widgets.get("send_btn_tip")
                if tip_w is not None:
                    tip_w.set_palette(p)
                if self._master_window_state() != "withdrawn":
                    apply_windows_titlebar_theme(self._error_popup, p.is_dark)
            except Exception:
                pass

    def toggle_theme(self) -> None:
        self.apply_theme("light" if self.theme_name == "dark" else "dark")
        self.save_preferences()

    def _on_drawer_toggled(self, expanded: bool) -> None:
        self._sync_log_drawer_packing()
        self._fit_window_to_content(shrink=not expanded)
        self.save_preferences()

    @staticmethod
    def _safe_int(raw: str, lo: int, hi: int, fallback: int) -> int:
        try:
            val = int(raw.strip())
        except ValueError:
            return fallback
        return val if lo <= val <= hi else fallback

    def snapshot_preferences(self) -> UserPreferences:
        """Capture current UI settings cleanly, keeping previous valid values if an entry is mid-edit."""
        prep = (self.preprocess_var.get() or "auto").strip().lower()
        if prep not in PREPROCESS_MODES:
            prep = self._prefs.preprocess_mode
        clef = (self.clef_var.get() or "auto").strip().lower()
        if clef not in CLEF_CHOICES:
            clef = self._prefs.clef_override
        inst = (self.instrument_var.get() or "").strip() or "auto"
        return UserPreferences(
            theme=self.theme_name,
            advanced_expanded=bool(self.advanced_section.is_expanded),
            log_expanded=bool(self.log_section.is_expanded),
            render_dpi=self._safe_int(self.dpi_var.get(), 100, 600, self._prefs.render_dpi),
            preprocess_mode=prep,
            deskew=bool(self.deskew_var.get()),
            segnet_step_size=self._safe_int(self.step_size_var.get(), 80, 320, self._prefs.segnet_step_size),
            min_notehead_size=self._safe_int(self.min_notehead_var.get(), 2, 12, self._prefs.min_notehead_size),
            transpose_semitones=self._safe_int(self.transpose_var.get(), -24, 24, self._prefs.transpose_semitones),
            clef_override=clef,
            instrument_name=inst,
            keep_line_breaks=bool(self.keep_breaks_var.get()),
            full_score=bool(self.full_score_var.get()),
            full_score_target_width=self._safe_int(
                self.full_score_width_var.get(),
                FULL_SCORE_MIN_WIDTH,
                FULL_SCORE_MAX_WIDTH,
                self._prefs.full_score_target_width,
            ),
            last_dir=self._last_dir,
            batch_output_format=(
                self.batch_format_var.get()
                if self.batch_format_var.get() in (".mscz", ".musicxml")
                else self._prefs.batch_output_format
            ),
            batch_output_dir=self._batch_output_dir,
            dismissed_dual_install=self._dismissed_dual_install,
            dismissed_crash=self._dismissed_crash,
            dismissed_full_score_guide=self._dismissed_full_score_guide,
        )

    def save_preferences(self) -> bool:
        """Persist current user preferences cleanly to disk."""
        prefs = self.snapshot_preferences()
        self._prefs = prefs
        return write_preferences(prefs, self._prefs_path)

    def _bind_shortcuts(self) -> None:
        def bind(seq: str, fn: Callable[[tk.Event], Optional[str]]) -> None:
            fid = self.master.bind(seq, fn, add="+")
            if fid:
                self._shortcut_bindings.append((seq, fid))

        bind("<Control-o>", self._on_shortcut_load)
        bind("<Control-O>", self._on_shortcut_load)
        bind("<Control-Return>", self._on_shortcut_convert)
        bind("<Escape>", self._on_shortcut_abort)
        bind("<Left>", lambda e: self._on_shortcut_page(e, -1))
        bind("<Right>", lambda e: self._on_shortcut_page(e, +1))
        bind("<F1>", self._on_shortcut_guide)

    def _on_shortcut_load(self, _event: tk.Event) -> Optional[str]:
        if not self._busy:
            self.on_load()
            return "break"
        return None

    def _on_shortcut_convert(self, _event: tk.Event) -> Optional[str]:
        if self._busy:
            return None
        ready = bool(self.batch_files) if self.score_mode_var.get() == "batch" else (self.pdf is not None)
        if ready:
            self.on_convert()
            return "break"
        return None

    def _on_shortcut_abort(self, _event: tk.Event) -> Optional[str]:
        if self._busy:
            self.on_abort()
            return "break"
        return None

    def _on_shortcut_guide(self, _event: tk.Event) -> str:
        self.on_open_guide()
        return "break"

    def _on_shortcut_page(self, event: tk.Event, delta: int) -> Optional[str]:
        widget = getattr(event, "widget", None)
        if widget is not None:
            try:
                if widget.winfo_class() in _TEXT_INPUT_WIDGET_CLASSES:
                    return None
            except Exception:
                pass
        if delta < 0:
            self.preview_pane.go_prev()
        else:
            self.preview_pane.go_next()
        return "break"

    # ---------- Options, Presets & Steppers ----------
    def _sync_score_mode_ui(self) -> None:
        mode = self.score_mode_var.get()
        is_full = mode == "full"
        is_batch = mode == "batch"
        for mode_key, btn in self._all_mode_buttons.items():
            btn.configure(style="PresetActive.TButton" if mode_key == mode else "Preset.TButton")

        if is_full:
            self.score_mode_hint_var.set(
                "Conductor mode · 500 DPI · Auto instrument names & playback transpositions"
            )
            if not self.score_mode_hint_lbl.winfo_manager():
                self.score_mode_hint_lbl.pack(anchor="w", pady=(0, 2), after=self._mode_row)
            if self.batch_output_frame.winfo_manager():
                self.batch_output_frame.pack_forget()
            if self.part_options_section.winfo_manager():
                self.part_options_section.pack_forget()
            if not self._full_score_width_frame.winfo_manager():
                self._full_score_width_frame.grid(row=3, column=0, sticky="ew", padx=(0, 10), pady=(5, 0))
        else:
            self.score_mode_hint_var.set("")
            if self.score_mode_hint_lbl.winfo_manager():
                self.score_mode_hint_lbl.pack_forget()
            if is_batch:
                if not self.batch_output_frame.winfo_manager():
                    self.batch_output_frame.pack(fill="x", pady=(4, 0), before=self._drawers_separator)
            elif self.batch_output_frame.winfo_manager():
                self.batch_output_frame.pack_forget()
            if not self.part_options_section.winfo_manager():
                self.part_options_section.pack(fill="x", pady=(0, 6), before=self.advanced_section)
            if self._full_score_width_frame.winfo_manager():
                self._full_score_width_frame.grid_remove()

        if not self._busy:
            for w in self._single_part_widgets:
                if is_full:
                    w.configure(state="disabled")
                elif w is self.clef_combo:
                    w.configure(state="readonly")
                else:
                    w.configure(state="normal")
            self.full_score_width_entry.configure(state="normal" if is_full else "disabled")
            self._sync_batch_action_states()
        self._set_tip_text("render_dpi", get_parameter_tooltip("render_dpi", full_score=is_full))
        for preset in SCAN_PRESETS:
            self._set_tip_text(
                f"preset_{preset.key}",
                get_preset_tooltip(preset.key, full_score=is_full),
            )
        self._sync_convert_button()
        self._sync_full_score_guide_banner()

    def _sync_full_score_guide_banner(self) -> None:
        want = (self.score_mode_var.get() == "full") and not self._dismissed_full_score_guide
        currently = bool(self.full_score_guide_banner.winfo_manager())
        if want and not currently:
            self.full_score_guide_banner.pack(fill="x", pady=(4, 4), before=self._workspace)
            log.debug("Shown Full Score contextual tips banner")
        elif not want and currently:
            self.full_score_guide_banner.pack_forget()
            log.debug("Hidden Full Score contextual tips banner")

    def set_score_mode(self, mode: bool | str) -> None:
        """Switch between ``'single'``, ``'batch'``, and ``'full'`` modes (accepts bool for compatibility)."""
        if isinstance(mode, bool):
            target_mode = "full" if mode else "single"
        else:
            cleaned = (mode or "single").strip().lower()
            target_mode = cleaned if cleaned in ("single", "batch", "full") else "single"

        prev_mode = self.score_mode_var.get()
        if target_mode == prev_mode:
            self._sync_source_ui()
            self._sync_score_mode_ui()
            self._sync_batch_ui()
            return

        target_full = target_mode == "full"
        cur_dpi = self._safe_int(self.dpi_var.get(), 100, 600, self.config_.render_dpi)
        self._trace_guard = True
        try:
            self.score_mode_var.set(target_mode)
            self.full_score_var.set(target_full)
            if target_full:
                self._standard_dpi_memory = cur_dpi
                if cur_dpi < FULL_SCORE_DEFAULT_DPI:
                    self.dpi_var.set(str(FULL_SCORE_DEFAULT_DPI))
            elif cur_dpi == FULL_SCORE_DEFAULT_DPI and self._standard_dpi_memory < FULL_SCORE_DEFAULT_DPI:
                self.dpi_var.set(str(self._standard_dpi_memory))
        finally:
            self._trace_guard = False

        if target_mode == "batch":
            if self.pdf is not None and not self.batch_files:
                self._add_to_batch_queue([self.pdf])
            elif self.batch_files:
                self._preview_batch_index(0)
        elif prev_mode == "batch" and self.batch_files:
            sel = self.batch_listbox.curselection()
            idx = sel[0] if sel else 0
            chosen = self.batch_files[idx] if 0 <= idx < len(self.batch_files) else self.batch_files[0]
            if self.pdf != chosen:
                self.load_source(chosen, _keep_mode=True)

        self._sync_source_ui()
        self._sync_score_mode_ui()
        self._sync_batch_ui()
        self._sync_preset_indicators()
        self._fit_window_to_content(shrink=True)
        self.save_preferences()
        log.debug("Score mode switched to %s", target_mode)

    def apply_preset(self, preset_key: str) -> None:
        preset = get_scan_preset(preset_key)
        target_dpi = (
            max(preset.render_dpi, FULL_SCORE_DEFAULT_DPI)
            if self.full_score_var.get()
            else preset.render_dpi
        )
        self._trace_guard = True
        try:
            self.dpi_var.set(str(target_dpi))
            self.preprocess_var.set(preset.preprocess_mode)
            self.deskew_var.set(preset.deskew)
            self.step_size_var.set(str(preset.segnet_step_size))
            self.min_notehead_var.set(str(preset.min_notehead_size))
        finally:
            self._trace_guard = False
        self._sync_preset_indicators()
        self.save_preferences()

    def step_transpose(self, delta: int) -> None:
        if self._busy or self.full_score_var.get():
            return
        try:
            current = int(self.transpose_var.get().strip())
        except ValueError:
            current = 0
        clamped = max(-24, min(24, current + delta))
        self.transpose_var.set(f"+{clamped}" if clamped > 0 else str(clamped))
        self.save_preferences()

    def on_reset_options(self) -> None:
        self._trace_guard = True
        try:
            if self.score_mode_var.get() == "full":
                self.score_mode_var.set("single")
            self.full_score_var.set(False)
            self._standard_dpi_memory = self.config_.render_dpi
            self.dpi_var.set(str(self.config_.render_dpi))
            self.preprocess_var.set("auto")
            self.deskew_var.set(False)
            self.step_size_var.set("320")
            self.min_notehead_var.set("4")
            self.full_score_width_var.set(str(FULL_SCORE_DEFAULT_WIDTH))
            self.keep_breaks_var.set(False)
            self.transpose_var.set("0")
            self.clef_var.set("auto")
            self.instrument_var.set("auto")
        finally:
            self._trace_guard = False
        self._sync_source_ui()
        self._sync_score_mode_ui()
        self._sync_batch_ui()
        self._sync_part_options_badge()
        self._sync_preset_indicators()
        self._sync_transpose_hint()
        self._fit_window_to_content(shrink=True)
        self.save_preferences()

    def collect_options(self) -> ConversionOptions:
        try:
            dpi = int(self.dpi_var.get().strip())
        except ValueError as exc:
            raise OptionsError(f"Render DPI must be an integer (e.g. 400), got {self.dpi_var.get()!r}") from exc
        try:
            step = int(self.step_size_var.get().strip())
        except ValueError as exc:
            raise OptionsError(
                f"SegNet Tile Step must be an integer (e.g. 320), got {self.step_size_var.get()!r}"
            ) from exc
        try:
            min_nh = int(self.min_notehead_var.get().strip())
        except ValueError as exc:
            raise OptionsError(
                f"Min Notehead Size must be an integer (e.g. 4), got {self.min_notehead_var.get()!r}"
            ) from exc
        try:
            transpose = int(self.transpose_var.get().strip())
        except ValueError as exc:
            raise OptionsError(
                f"Transpose semitones must be an integer (e.g. 0 or +2), got {self.transpose_var.get()!r}"
            ) from exc
        try:
            fs_width = int(self.full_score_width_var.get().strip())
        except ValueError as exc:
            raise OptionsError(
                f"Full Score Width must be an integer (e.g. 3840), got {self.full_score_width_var.get()!r}"
            ) from exc

        return ConversionOptions(
            render_dpi=dpi,
            preprocess_mode=self.preprocess_var.get(),
            deskew=bool(self.deskew_var.get()),
            segnet_step_size=step,
            min_notehead_size=min_nh,
            transpose_semitones=transpose,
            clef_override=self.clef_var.get(),
            instrument_name=self.instrument_var.get(),
            keep_line_breaks=bool(self.keep_breaks_var.get()),
            full_score=bool(self.full_score_var.get()),
            full_score_target_width=fs_width,
        )

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.load_btn.configure(state=state)
        self.add_more_btn.configure(state=state)
        self.pages_entry.configure(state=state)
        for btn in self.preset_buttons.values():
            btn.configure(state=state)
        for btn in self._all_mode_buttons.values():
            btn.configure(state=state)
        for w in self._option_widgets:
            if w in (self.preprocess_combo, self.clef_combo):
                w.configure(state="disabled" if busy else "readonly")
            else:
                w.configure(state=state)
        self._sync_batch_action_states()
        self._sync_convert_button()
        show_abort = bool(busy and self._converting)
        self._set_abort_visible(show_abort)
        self.abort_btn.configure(state="normal" if show_abort else "disabled")
        self.preview_pane.set_busy(busy)
        if self._available_update is not None:
            self.update_btn.configure(state=state)
        if not busy:
            self._converting = False
            self._sync_score_mode_ui()
            if self._elapsed_after_id:
                try:
                    self.after_cancel(self._elapsed_after_id)
                except Exception:
                    pass
                self._elapsed_after_id = None

    def _tick_elapsed(self) -> None:
        if not self._busy or not self._converting:
            self._elapsed_after_id = None
            return
        self.elapsed_var.set(format_elapsed(time.monotonic() - self._started_at))
        self._elapsed_after_id = self.after(1000, self._tick_elapsed)

    def _fit_window_to_content(self, *, shrink: bool = False) -> None:
        """Adjust top-level window height smoothly to match visible sections."""
        try:
            self.master.update_idletasks()
            state = self.master.wm_state()
            if state != "normal":
                return
            req_w = self.master.winfo_reqwidth()
            req_h = self.master.winfo_reqheight()
            cur_w = self.master.winfo_width()
            cur_h = self.master.winfo_height()
            max_w = max(820, self.master.winfo_screenwidth() - 60)
            max_h = max(440, self.master.winfo_screenheight() - 80)
            target_w = min(max_w, max(cur_w, req_w))
            desired_h = req_h + 8
            target_h = min(max_h, desired_h) if shrink else min(max_h, max(cur_h, desired_h))
            if shrink:
                self.master.minsize(min(780, target_w), min(400, target_h))
            if target_w != cur_w or target_h != cur_h:
                self.master.geometry(f"{target_w}x{target_h}")
                log.debug(
                    "Resized window to %dx%d (req=%dx%d, shrink=%s)",
                    target_w,
                    target_h,
                    req_w,
                    req_h,
                    shrink,
                )
        except Exception:
            pass

    def _hide_result_banner(self) -> None:
        if self.result_banner.winfo_manager():
            self.result_banner.pack_forget()

    def _show_result_banner(self, out_path: Path) -> None:
        self._last_result_is_batch_folder = False
        self._last_output = out_path
        short_name = out_path.name if len(out_path.name) <= 28 else out_path.name[:25] + "..."
        self.result_msg_var.set(f"✓  Saved {short_name}")
        is_mscz = out_path.suffix.lower() == ".mscz"
        self.open_result_btn.configure(
            text="Open in MuseScore" if (is_mscz or self.musescore_available()) else "Open Score"
        )
        if not self.reveal_result_btn.winfo_manager():
            self.reveal_result_btn.pack(side="right", padx=(6, 0), before=self.open_result_btn)
        if not self.result_banner.winfo_manager():
            self.result_banner.pack(fill="x", pady=(8, 0))
            self._fit_window_to_content()

    def _show_batch_result_banner(self, res: BatchResult) -> None:
        self._last_result_is_batch_folder = True
        self._last_batch_dir = res.output_dir
        self._last_output = res.succeeded[0].output if res.succeeded else None
        ok_count = len(res.succeeded)
        fail_count = len(res.failed)
        if res.cancelled:
            msg = f"Cancelled — saved {ok_count} of {res.total} part(s)"
        elif fail_count:
            msg = f"✓  Converted {ok_count} of {res.total} parts ({fail_count} failed)"
        else:
            msg = f"✓  Converted all {ok_count} parts"
        self.result_msg_var.set(msg)
        self.open_result_btn.configure(text="Open Output Folder")
        if self.reveal_result_btn.winfo_manager():
            self.reveal_result_btn.pack_forget()
        if not self.result_banner.winfo_manager():
            self.result_banner.pack(fill="x", pady=(8, 0))
            self._fit_window_to_content()

    def _master_window_state(self) -> str:
        try:
            return str(self.master.state()).lower()
        except Exception:
            return "normal"

    def _notify_taskbar(self) -> None:
        try:
            self._flash_taskbar(self.master)
        except Exception as exc:
            log.debug("Taskbar flash callback failed: %s", exc)

    def _close_completion_popup(self) -> None:
        popup = self._completion_popup
        self._completion_popup = None
        self._completion_accent = None
        if popup is not None:
            try:
                if popup.winfo_exists():
                    popup.destroy()
            except Exception:
                pass

    def _show_completion_popup(self, out_path: Path, elapsed_text: str = "") -> tk.Toplevel:
        """Show a themed on-top completion popup with quick Open/Reveal actions."""
        self._close_completion_popup()
        master_state = self._master_window_state()

        popup = tk.Toplevel(self.master)
        popup.withdraw()
        popup.title("Conversion Complete — PDF to MuseScore")
        popup.resizable(False, False)
        popup.configure(bg=self.palette.card)

        try:
            ico_path = get_assets_dir() / "icon.ico"
            if ico_path.is_file():
                popup.iconbitmap(default=str(ico_path))
        except Exception:
            pass

        accent_bar = tk.Frame(popup, bg=self.palette.success_border, height=4)
        accent_bar.pack(fill="x")
        self._completion_accent = accent_bar

        body = ttk.Frame(popup, style="Card.TFrame", padding=(20, 14, 20, 16))
        body.pack(fill="both", expand=True)

        hdr = ttk.Frame(body, style="Card.TFrame")
        hdr.pack(fill="x")
        ttk.Label(hdr, text="✓  Conversion complete", style="CardTitle.TLabel").pack(side="left")
        if elapsed_text:
            ttk.Label(hdr, text=f"Completed in {elapsed_text}", style="Hint.TLabel").pack(
                side="right", padx=(16, 0)
            )

        ttk.Label(body, text=out_path.name, style="CardTitle.TLabel").pack(anchor="w", pady=(10, 2))
        ttk.Label(
            body,
            text=str(out_path.parent),
            style="Hint.TLabel",
            wraplength=380,
        ).pack(anchor="w", pady=(0, 14))

        is_mscz = out_path.suffix.lower() == ".mscz"
        open_label = "Open in MuseScore" if (is_mscz or self.musescore_available()) else "Open Score"

        def _open_and_close() -> None:
            self._close_completion_popup()
            self.on_open_result()

        def _reveal_and_close() -> None:
            self._close_completion_popup()
            self.on_reveal_result()

        btn_row = ttk.Frame(body, style="Card.TFrame")
        btn_row.pack(fill="x")
        open_btn = ttk.Button(
            btn_row,
            text=open_label,
            style="Primary.TButton",
            command=_open_and_close,
        )
        open_btn.pack(side="left", padx=(0, 8))
        reveal_btn = ttk.Button(
            btn_row,
            text="Show in Folder",
            style="Secondary.TButton",
            command=_reveal_and_close,
        )
        reveal_btn.pack(side="left", padx=(0, 8))
        close_btn = ttk.Button(
            btn_row,
            text="Close",
            style="Secondary.TButton",
            command=self._close_completion_popup,
        )
        close_btn.pack(side="right")

        popup.open_btn = open_btn  # type: ignore[attr-defined]
        popup.reveal_btn = reveal_btn  # type: ignore[attr-defined]
        popup.close_btn = close_btn  # type: ignore[attr-defined]

        popup.protocol("WM_DELETE_WINDOW", self._close_completion_popup)
        popup.bind("<Escape>", lambda _e: self._close_completion_popup())
        popup.bind("<Return>", lambda _e: _open_and_close())

        popup.update_idletasks()
        w = max(360, popup.winfo_reqwidth())
        h = popup.winfo_reqheight()
        sw = max(w, popup.winfo_screenwidth())
        sh = max(h, popup.winfo_screenheight())
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        popup.geometry(f"{w}x{h}+{x}+{y}")

        try:
            popup.attributes("-topmost", True)
        except Exception:
            pass

        if master_state != "withdrawn":
            apply_windows_titlebar_theme(popup, self.palette.is_dark)
            popup.deiconify()
            popup.lift()
            popup.focus_force()

        self._completion_popup = popup
        log.info("Displayed completion popup for %s", out_path.name)
        return popup

    def _show_batch_completion_popup(self, res: BatchResult, elapsed_text: str = "") -> tk.Toplevel:
        """Show a themed completion summary popup for separate-files batch conversions."""
        self._close_completion_popup()
        master_state = self._master_window_state()
        p = self.palette
        has_fail = bool(res.failed)
        accent_color = p.warn_border if (has_fail or res.cancelled) else p.success_border

        popup = tk.Toplevel(self.master)
        popup.withdraw()
        popup.title("Batch Conversion Complete — PDF to MuseScore")
        popup.resizable(False, False)
        popup.configure(bg=p.card)

        try:
            ico_path = get_assets_dir() / "icon.ico"
            if ico_path.is_file():
                popup.iconbitmap(default=str(ico_path))
        except Exception:
            pass

        accent_bar = tk.Frame(popup, bg=accent_color, height=4)
        accent_bar.pack(fill="x")
        self._completion_accent = accent_bar

        body = ttk.Frame(popup, style="Card.TFrame", padding=(20, 14, 20, 16))
        body.pack(fill="both", expand=True)

        hdr = ttk.Frame(body, style="Card.TFrame")
        hdr.pack(fill="x")
        if res.cancelled:
            heading = "Batch cancelled"
        elif has_fail:
            heading = "⚠  Batch finished with some errors"
        else:
            heading = "✓  Batch conversion complete"
        ttk.Label(hdr, text=heading, style="CardTitle.TLabel").pack(side="left")
        if elapsed_text:
            ttk.Label(hdr, text=f"Completed in {elapsed_text}", style="Hint.TLabel").pack(
                side="right", padx=(16, 0)
            )

        summary_line = f"{len(res.succeeded)} of {res.total} part(s) converted"
        if has_fail:
            summary_line += f" · {len(res.failed)} failed"
        if res.cancelled_items:
            summary_line += f" · {len(res.cancelled_items)} cancelled"
        ttk.Label(body, text=summary_line, style="CardTitle.TLabel").pack(anchor="w", pady=(10, 2))
        if res.output_dir is not None:
            ttk.Label(
                body,
                text=f"Saved to: {res.output_dir}",
                style="Hint.TLabel",
                wraplength=420,
            ).pack(anchor="w", pady=(0, 8))

        if has_fail:
            lines = []
            for item in res.failed[:4]:
                reason = item.error.user_message if item.error else "Conversion failed"
                lines.append(f"• {item.source.name}: {reason}")
            if len(res.failed) > 4:
                lines.append(f"• ...and {len(res.failed) - 4} more (see Activity Log)")
            ttk.Label(
                body,
                text="\n".join(lines),
                style="ErrorHint.TLabel",
                wraplength=420,
                justify="left",
            ).pack(anchor="w", pady=(0, 10))

        def _open_folder_and_close() -> None:
            out_dir = res.output_dir
            self._close_completion_popup()
            if out_dir is not None:
                self.open_folder(str(out_dir))

        def _report_first_failure() -> None:
            first_fail = res.failed[0]
            err = first_fail.error
            self._close_completion_popup()
            report = collect_bug_report(
                user_message=err.user_message if err else "Batch item failed.",
                error_detail=err.detail if err else "",
                error_type=type(err.__cause__).__name__ if (err and err.__cause__) else "ConversionError",
                stage=err.stage if err else "Batch Conversion",
                mode="Single Part (Batch)",
                musescore_error=err.musescore_error if err else "",
                log_dir=Path(self.config_.log_dir),
                source_path=first_fail.source,
                staged_musicxml=err.staged_musicxml if err else None,
                conversion_options=_format_conversion_options(self._last_options_for_report, None),
                musescore_status=self._musescore_status_label(),
            )
            self._show_error_dialog(report, is_crash=False)

        btn_row = ttk.Frame(body, style="Card.TFrame")
        btn_row.pack(fill="x", pady=(4, 0))
        open_folder_btn = ttk.Button(
            btn_row,
            text="Open Output Folder",
            style="Primary.TButton",
            command=_open_folder_and_close,
        )
        open_folder_btn.pack(side="left", padx=(0, 8))

        report_btn: Optional[ttk.Button] = None
        if has_fail:
            report_btn = ttk.Button(
                btn_row,
                text="Report Failure",
                style="Secondary.TButton",
                command=_report_first_failure,
            )
            report_btn.pack(side="left", padx=(0, 8))

        close_btn = ttk.Button(
            btn_row,
            text="Close",
            style="Secondary.TButton",
            command=self._close_completion_popup,
        )
        close_btn.pack(side="right")

        popup.open_folder_btn = open_folder_btn  # type: ignore[attr-defined]
        popup.report_btn = report_btn  # type: ignore[attr-defined]
        popup.close_btn = close_btn  # type: ignore[attr-defined]

        popup.protocol("WM_DELETE_WINDOW", self._close_completion_popup)
        popup.bind("<Escape>", lambda _e: self._close_completion_popup())
        popup.bind("<Return>", lambda _e: _open_folder_and_close())

        popup.update_idletasks()
        w = max(390, popup.winfo_reqwidth())
        h = popup.winfo_reqheight()
        sw = max(w, popup.winfo_screenwidth())
        sh = max(h, popup.winfo_screenheight())
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        popup.geometry(f"{w}x{h}+{x}+{y}")

        try:
            popup.attributes("-topmost", True)
        except Exception:
            pass

        if master_state != "withdrawn":
            apply_windows_titlebar_theme(popup, p.is_dark)
            popup.deiconify()
            popup.lift()
            popup.focus_force()

        self._completion_popup = popup
        log.info(
            "Displayed batch completion popup (%d/%d succeeded, %d failed)",
            len(res.succeeded),
            res.total,
            len(res.failed),
        )
        return popup

    def _close_error_popup(self) -> None:
        popup = self._error_popup
        tip_w = self._error_widgets.get("send_btn_tip")
        if tip_w is not None:
            try:
                tip_w.hide()
            except Exception:
                pass
        self._error_popup = None
        self._error_accent = None
        self._error_widgets.clear()
        self._active_error_report = None
        self._active_error_is_crash = False
        self._active_error_is_feedback = False
        if popup is not None:
            try:
                if popup.winfo_exists():
                    popup.destroy()
            except Exception:
                pass

    def _musescore_status_label(self) -> str:
        if self._has_musescore:
            return "installed (configured path)" if self.config_.musescore_path else "installed"
        return "not installed"

    def _build_report_from_failure(self, failure: _ConversionFailure) -> BugReport:
        return collect_bug_report(
            user_message=failure.user_message,
            error_detail=failure.detail,
            error_type=failure.error_type,
            stage=failure.stage,
            mode=failure.mode,
            musescore_error=failure.musescore_error,
            traceback_text=failure.traceback_text,
            log_dir=Path(self.config_.log_dir),
            source_path=failure.source_path,
            output_path=failure.output_path,
            staged_musicxml=failure.staged_musicxml,
            conversion_options=_format_conversion_options(
                self._last_options_for_report,
                self._last_pages_spec_for_report,
            ),
            musescore_status=self._musescore_status_label(),
        )

    def _acknowledge_crash(self) -> None:
        if self.crash_banner.winfo_manager():
            self.crash_banner.pack_forget()
            self._fit_window_to_content(shrink=True)
        if self._crash_notice is not None:
            self._dismissed_crash = self._crash_notice.signature
            self._crash_notice = None
            self.save_preferences()

    def _show_error_dialog(
        self,
        report: BugReport,
        *,
        is_crash: bool = False,
        is_feedback: bool = False,
    ) -> tk.Toplevel:
        """Show a themed diagnostic & bug-report dialog for a failure, prior crash, or user feedback."""
        self._close_error_popup()
        master_state = self._master_window_state()
        p = self.palette
        self._active_error_report = report
        self._active_error_is_crash = is_crash
        self._active_error_is_feedback = is_feedback

        popup = tk.Toplevel(self.master)
        popup.withdraw()
        if is_feedback:
            dialog_title = "Send Feedback / Report a Bug — PDF to MuseScore"
        elif is_crash:
            dialog_title = "Previous Session Crash — PDF to MuseScore"
        else:
            dialog_title = "Conversion Failed — PDF to MuseScore"
        popup.title(dialog_title)
        popup.resizable(False, False)
        popup.configure(bg=p.card)

        try:
            ico_path = get_assets_dir() / "icon.ico"
            if ico_path.is_file():
                popup.iconbitmap(default=str(ico_path))
        except Exception:
            pass

        accent_bar = tk.Frame(popup, bg=p.accent if is_feedback else p.danger, height=4)
        accent_bar.pack(fill="x")
        self._error_accent = accent_bar

        body = ttk.Frame(popup, style="Card.TFrame", padding=(20, 14, 20, 16))
        body.pack(fill="both", expand=True)

        hdr = ttk.Frame(body, style="Card.TFrame")
        hdr.pack(fill="x")
        if is_feedback:
            heading_text = "💬  Send Feedback or Report an Issue"
        elif is_crash:
            heading_text = "⚠  Previous session closed unexpectedly"
        else:
            heading_text = "✕  Conversion failed"
        ttk.Label(hdr, text=heading_text, style="CardTitle.TLabel").pack(side="left")
        meta_text = f"{report.mode}  ·  {report.stage or 'Conversion'}"
        ttk.Label(hdr, text=meta_text, style="Hint.TLabel").pack(side="right", padx=(16, 0))

        ttk.Label(
            body,
            text=report.user_message or "Something went wrong.",
            style="Card.TLabel",
            wraplength=600,
            justify="left",
        ).pack(anchor="w", pady=(8, 2))

        if report.musescore_error:
            ttk.Label(
                body,
                text=f"MuseScore 4 error: {report.musescore_error}",
                style="ErrorHint.TLabel",
                wraplength=600,
                justify="left",
            ).pack(anchor="w", pady=(2, 2))

        ttk.Label(
            body,
            text="Privacy: personal paths and filenames are automatically redacted; your file is never posted publicly and is only shared privately if you opt in below.",
            style="Hint.TLabel",
            wraplength=600,
        ).pack(anchor="w", pady=(2, 8))

        known_issues_banner: Optional[tk.Frame] = None
        known_issues_btn: Optional[ttk.Button] = None
        _refresh_known_issues_cb: Optional[Callable[[ThemePalette], None]] = None
        if is_feedback:
            known_issues_banner = tk.Frame(body, highlightthickness=1)
            known_issues_banner.pack(fill="x", pady=(0, 8))

            ki_stripe = tk.Frame(known_issues_banner, width=4)
            ki_stripe.pack(side="left", fill="y")

            ki_inner = tk.Frame(known_issues_banner)
            ki_inner.pack(side="left", fill="both", expand=True, padx=10, pady=8)

            known_issues_btn = ttk.Button(
                ki_inner,
                text="View Known Issues",
                style="Secondary.TButton",
                command=self.on_open_guide,
            )
            known_issues_btn.pack(side="right", padx=(10, 0))

            ki_lbl = tk.Label(
                ki_inner,
                text=(
                    "✦  Before sending, click View Known Issues — missed repeats, D.C./Coda, "
                    "8va, hairpins, fermatas, small-print cue notes, and 1-line drums are already documented or fixed for a coming update."
                ),
                font=(self._ui_font, 9, "bold"),
                anchor="w",
                justify="left",
                wraplength=410,
            )
            ki_lbl.pack(side="left", fill="x", expand=True)

            def _style_known_issues_banner(pal: ThemePalette) -> None:
                if known_issues_banner is None or not known_issues_banner.winfo_exists():
                    return
                known_issues_banner.configure(
                    bg=pal.warn_bg,
                    highlightbackground=pal.warn_border,
                    highlightcolor=pal.warn_border,
                )
                ki_stripe.configure(bg=pal.warn_text)
                ki_inner.configure(bg=pal.warn_bg)
                ki_lbl.configure(bg=pal.warn_bg, fg=pal.warn_text)

            _refresh_known_issues_cb = _style_known_issues_banner
            _style_known_issues_banner(p)

        note_prompt = (
            "Describe the issue, tricky scan, or feature idea (required):"
            if is_feedback
            else "Optional note (what were you converting or trying to do?):"
        )
        ttk.Label(
            body,
            text=note_prompt,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 3))

        note_text = tk.Text(
            body,
            height=3,
            width=72,
            wrap="word",
            font=(self._ui_font, 9),
            background=p.input_bg,
            foreground=p.text,
            insertbackground=p.text,
            relief="flat",
            borderwidth=0,
            highlightbackground=p.input_border,
            highlightcolor=p.accent,
            highlightthickness=1,
            padx=6,
            pady=4,
        )
        if report.user_note:
            note_text.insert("1.0", report.user_note)
        note_text.pack(fill="x", pady=(0, 8))

        candidate_source = (
            report.source_path
            if (
                report.error_type not in _NO_SOURCE_ATTACHMENT_ERROR_TYPES
                and report.source_path is not None
                and report.source_path.is_file()
                and is_supported_input(report.source_path)
            )
            else None
        )
        include_source_var = tk.BooleanVar(popup, value=False)
        include_source_enabled = False
        include_source_card: Optional[tk.Frame] = None
        include_source_box: Optional[tk.Canvas] = None
        include_source_title_lbl: Optional[tk.Label] = None
        include_source_detail_lbl: Optional[tk.Label] = None
        include_source_badge_lbl: Optional[tk.Label] = None
        _refresh_attach_card_cb: Optional[Callable[[ThemePalette], None]] = None

        if candidate_source is not None and bool((self.config_.bug_report_url or "").strip()):
            try:
                src_size = candidate_source.stat().st_size
            except OSError:
                src_size = -1
            if src_size > 0:
                include_source_enabled = src_size <= MAX_ATTACHMENT_BYTES
                hand = "hand2" if include_source_enabled else ""
                include_source_card = tk.Frame(
                    body,
                    highlightthickness=1,
                    takefocus=1 if include_source_enabled else 0,
                    cursor=hand,
                )
                include_source_card.pack(fill="x", pady=(0, 8))

                include_source_stripe = tk.Frame(include_source_card, width=4, cursor=hand)
                include_source_stripe.pack(side="left", fill="y")

                include_source_inner = tk.Frame(include_source_card, cursor=hand)
                include_source_inner.pack(side="left", fill="both", expand=True, padx=12, pady=10)

                include_source_box = tk.Canvas(
                    include_source_inner,
                    width=22,
                    height=22,
                    highlightthickness=0,
                    bd=0,
                    cursor=hand,
                )
                include_source_box.pack(side="left", anchor="n", padx=(0, 10), pady=(2, 0))

                include_source_text_col = tk.Frame(include_source_inner, cursor=hand)
                include_source_text_col.pack(side="left", fill="both", expand=True)

                include_source_title_row = tk.Frame(include_source_text_col, cursor=hand)
                include_source_title_row.pack(fill="x")

                title_msg = (
                    "Help us fix this much faster — attach your file privately"
                    if include_source_enabled
                    else "Source file exceeds private attachment limit"
                )
                detail_msg = (
                    f"📎 {candidate_source.name} ({format_byte_size(src_size)}) · "
                    f"Private to maintainers · Auto-deleted after {ATTACHMENT_RETENTION_DAYS} days"
                    if include_source_enabled
                    else (
                        f"{candidate_source.name} ({format_byte_size(src_size)} > "
                        f"{format_byte_size(MAX_ATTACHMENT_BYTES)} limit)"
                    )
                )

                include_source_badge_lbl = tk.Label(
                    include_source_title_row,
                    text="",
                    font=(self._ui_font, 8, "bold"),
                    padx=8,
                    pady=2,
                    cursor=hand,
                )
                include_source_badge_lbl.pack(side="right", padx=(10, 0))

                include_source_title_lbl = tk.Label(
                    include_source_title_row,
                    text=title_msg,
                    font=(self._ui_font, 10, "bold"),
                    anchor="w",
                    justify="left",
                    cursor=hand,
                )
                include_source_title_lbl.pack(side="left", fill="x", expand=True, anchor="w")

                include_source_detail_lbl = tk.Label(
                    include_source_text_col,
                    text=detail_msg,
                    font=(self._ui_font, 9),
                    anchor="w",
                    justify="left",
                    wraplength=540,
                    cursor=hand,
                )
                include_source_detail_lbl.pack(anchor="w", pady=(3, 0))

                def _style_attach_card(pal: ThemePalette) -> None:
                    if include_source_card is None or not include_source_card.winfo_exists():
                        return
                    if not include_source_enabled:
                        card_bg = pal.card_alt
                        card_border = pal.border_strong
                        stripe_bg = pal.border_strong
                        title_fg = pal.text_muted
                        detail_fg = pal.text_subtle
                        badge_text = "Too large"
                        badge_bg = pal.pill_bg
                        badge_fg = pal.pill_text
                        box_fill = pal.card
                        box_outline = pal.border_strong
                    elif include_source_var.get():
                        emerald = "#059669"
                        card_bg = pal.success_bg
                        card_border = emerald
                        stripe_bg = emerald
                        title_fg = pal.success_text
                        detail_fg = pal.success_text
                        badge_text = "✓ Attached"
                        badge_bg = emerald
                        badge_fg = "#FFFFFF"
                        box_fill = emerald
                        box_outline = emerald
                    else:
                        card_bg = pal.accent_soft
                        card_border = pal.accent
                        stripe_bg = pal.accent
                        title_fg = pal.text
                        detail_fg = pal.text_muted
                        badge_text = "Recommended"
                        badge_bg = pal.accent
                        badge_fg = pal.accent_text
                        box_fill = pal.input_bg
                        box_outline = pal.accent

                    include_source_card.configure(
                        bg=card_bg,
                        highlightbackground=card_border,
                        highlightcolor=card_border,
                    )
                    include_source_stripe.configure(bg=stripe_bg)
                    for fr in (include_source_inner, include_source_text_col, include_source_title_row):
                        fr.configure(bg=card_bg)
                    if include_source_title_lbl is not None:
                        include_source_title_lbl.configure(bg=card_bg, fg=title_fg)
                    if include_source_detail_lbl is not None:
                        include_source_detail_lbl.configure(bg=card_bg, fg=detail_fg)
                    if include_source_badge_lbl is not None:
                        include_source_badge_lbl.configure(text=badge_text, bg=badge_bg, fg=badge_fg)
                    if include_source_box is not None:
                        include_source_box.configure(bg=card_bg)
                        include_source_box.delete("all")
                        include_source_box.create_rectangle(
                            2, 2, 20, 20, fill=box_fill, outline=box_outline, width=2
                        )
                        if include_source_enabled and include_source_var.get():
                            include_source_box.create_line(
                                6,
                                11,
                                10,
                                15,
                                16,
                                7,
                                fill="#FFFFFF",
                                width=2.5,
                                capstyle="round",
                                joinstyle="round",
                            )

                _refresh_attach_card_cb = _style_attach_card
                _style_attach_card(p)

        def _toggle_source_attachment(_event: Optional[tk.Event] = None) -> None:
            if not include_source_enabled:
                return
            include_source_var.set(not bool(include_source_var.get()))

        if include_source_card is not None:
            include_source_var.trace_add(
                "write",
                lambda *_a: _refresh_attach_card_cb(self.palette) if _refresh_attach_card_cb else None,
            )
            if include_source_enabled:
                for w in (
                    include_source_card,
                    include_source_stripe,
                    include_source_inner,
                    include_source_box,
                    include_source_text_col,
                    include_source_title_row,
                    include_source_title_lbl,
                    include_source_badge_lbl,
                    include_source_detail_lbl,
                ):
                    if w is not None:
                        w.bind("<Button-1>", _toggle_source_attachment, add="+")
                include_source_card.bind("<Key-space>", _toggle_source_attachment, add="+")
                include_source_card.bind("<Return>", _toggle_source_attachment, add="+")

        ttk.Label(body, text="Sanitized report preview:", style="Muted.TLabel").pack(anchor="w", pady=(0, 3))
        preview_frame = tk.Frame(
            body,
            background=p.log_bg,
            highlightbackground=p.border_strong,
            highlightthickness=1,
        )
        preview_frame.pack(fill="both", expand=True)

        preview_scroll = ttk.Scrollbar(preview_frame, orient="vertical", style="Studio.Vertical.TScrollbar")
        preview_scroll.pack(side="right", fill="y")

        preview_text = tk.Text(
            preview_frame,
            height=8 if include_source_card is not None else 11,
            width=72,
            wrap="word",
            font=(self._mono_font, 8),
            background=p.log_bg,
            foreground=p.log_fg,
            insertbackground=p.log_fg,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=8,
            pady=6,
            yscrollcommand=preview_scroll.set,
        )
        preview_text.pack(side="left", fill="both", expand=True)
        preview_scroll.configure(command=preview_text.yview)

        extra_paths = [
            path
            for path in (self._last_source_for_report, self._last_output_for_report)
            if path is not None
        ]

        def _current_report() -> BugReport:
            base = self._active_error_report or report
            updated = base.with_user_note(note_text.get("1.0", "end-1c"), extra_paths=extra_paths)
            self._active_error_report = updated
            return updated

        def _refresh_preview(_event: Optional[tk.Event] = None) -> None:
            current = _current_report()
            preview_text.configure(state="normal")
            preview_text.delete("1.0", "end")
            preview_text.insert("1.0", current.to_markdown())
            preview_text.configure(state="disabled")

        _refresh_preview()

        has_staged_xml = report.staged_musicxml is not None and report.staged_musicxml.is_file()
        include_xml_var = tk.BooleanVar(popup, value=False)
        if has_staged_xml:
            ttk.Checkbutton(
                body,
                text="Include generated score.musicxml when saving Diagnostic ZIP",
                variable=include_xml_var,
                style="Studio.TCheckbutton",
            ).pack(anchor="w", pady=(6, 0))

        feedback_hint_msg = "Please describe your feedback."
        send_disabled_tip = "Description required\nPlease describe the issue or feedback before sending."
        status_var = tk.StringVar(popup, value="")
        status_row = ttk.Frame(body, style="Card.TFrame")
        status_row.pack(fill="x", pady=(8, 6))
        status_lbl = ttk.Label(status_row, textvariable=status_var, style="Muted.TLabel", wraplength=440)
        status_lbl.pack(side="left")

        issue_link_btn = tk.Button(
            status_row,
            text="",
            background=p.card,
            foreground=p.accent,
            activebackground=p.card,
            activeforeground=p.accent_hover,
            font=(self._ui_font, 8, "underline"),
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            cursor="hand2",
            padx=0,
            pady=0,
        )

        def _open_github_fallback() -> None:
            final_rep = _current_report()
            gh_url = build_github_issue_url(final_rep)
            self.open_url(gh_url)
            status_var.set("Opened pre-filled GitHub Issue in your browser.")
            if self._active_error_is_crash:
                self._acknowledge_crash()

        fallback_gh_btn = ttk.Button(
            status_row,
            text="Open on GitHub",
            style="Secondary.TButton",
            command=_open_github_fallback,
        )

        def _on_send() -> None:
            if is_feedback:
                note_len = len(note_text.get("1.0", "end-1c").strip())
                if note_len < MIN_FEEDBACK_NOTE_CHARS:
                    send_btn.configure(state="disabled")
                    send_btn_tip.text = send_disabled_tip
                    status_var.set(feedback_hint_msg)
                    return
            final_rep = _current_report()
            worker_url = (self.config_.bug_report_url or "").strip()
            if not worker_url:
                _open_github_fallback()
                return
            selected_attachment = (
                candidate_source
                if (include_source_var.get() and candidate_source is not None and candidate_source.is_file())
                else None
            )
            send_btn_tip.text = ""
            send_btn_tip.hide()
            send_btn.configure(state="disabled")
            if fallback_gh_btn.winfo_manager():
                fallback_gh_btn.pack_forget()
            if selected_attachment is not None:
                status_var.set(
                    "Sending feedback & private attachment..."
                    if is_feedback
                    else "Sending bug report & private attachment..."
                )
            else:
                status_var.set("Sending feedback..." if is_feedback else "Sending bug report...")

            def _submit_work() -> None:
                try:
                    if selected_attachment is not None:
                        res = self._report_submitter(
                            final_rep,
                            worker_url,
                            attachment_path=selected_attachment,
                        )
                    else:
                        res = self._report_submitter(final_rep, worker_url)
                    self.q.put(("bug_report_sent", res))
                except Exception as exc:
                    log.error("Failed to submit bug report: %s", exc)
                    self.q.put(("bug_report_error", str(exc)))

            self._report_thread = threading.Thread(target=_submit_work, daemon=True, name="bug-report")
            self._report_thread.start()

        def _on_save_xml() -> None:
            xml_src = report.staged_musicxml
            if xml_src is None or not xml_src.is_file():
                return
            stem = (
                self._last_output_for_report.stem
                if self._last_output_for_report is not None
                else (self._last_source_for_report.stem if self._last_source_for_report is not None else "score")
            )
            dst = self.ask_save(
                title="Save MusicXML",
                initialfile=f"{stem}.musicxml",
                defaultextension=".musicxml",
                filetypes=[XML_TYPE],
            )
            if not dst:
                return
            dst_path = Path(dst)
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(xml_src, dst_path)
            self._last_output = dst_path
            status_var.set(f"✓ Saved {dst_path.name}")
            log.info("Saved staged MusicXML after export failure: %s", dst_path)

        def _on_save_zip() -> None:
            final_rep = _current_report()
            dst = self.ask_save(
                title="Save Diagnostic ZIP",
                initialfile=f"pdf2musescore-diagnostics-{final_rep.fingerprint[:8]}.zip",
                defaultextension=".zip",
                filetypes=[("ZIP archive", "*.zip")],
            )
            if not dst:
                return
            try:
                out_zip = create_diagnostic_zip(
                    Path(dst),
                    final_rep,
                    log_dir=Path(self.config_.log_dir),
                    include_musicxml=bool(include_xml_var.get()),
                    extra_paths=extra_paths,
                )
                status_var.set(f"✓ Saved {out_zip.name}")
            except Exception as exc:
                status_var.set(f"Could not save ZIP: {exc}")

        def _on_copy() -> None:
            final_rep = _current_report()
            md = final_rep.to_markdown()
            try:
                popup.clipboard_clear()
                popup.clipboard_append(md)
                popup.update_idletasks()
            except Exception as exc:
                log.debug("Clipboard copy failed: %s", exc)
            status_var.set("✓ Copied report to clipboard")

        btn_row = ttk.Frame(body, style="Card.TFrame")
        btn_row.pack(fill="x")
        send_btn = ttk.Button(
            btn_row,
            text="Send Feedback" if is_feedback else "Send Bug Report",
            style="Primary.TButton",
            command=_on_send,
        )
        send_btn.pack(side="left", padx=(0, 8))
        send_btn_tip = ToolTip(send_btn, "", delay_ms=250, palette=p)

        save_xml_btn: Optional[ttk.Button] = None
        if has_staged_xml:
            save_xml_btn = ttk.Button(
                btn_row,
                text="Save MusicXML anyway",
                style="Success.TButton",
                command=_on_save_xml,
            )
            save_xml_btn.pack(side="left", padx=(0, 8))

        save_zip_btn = ttk.Button(
            btn_row,
            text="Save Diagnostic ZIP",
            style="Secondary.TButton",
            command=_on_save_zip,
        )
        save_zip_btn.pack(side="left", padx=(0, 8))

        copy_btn = ttk.Button(
            btn_row,
            text="Copy Report",
            style="Secondary.TButton",
            command=_on_copy,
        )
        copy_btn.pack(side="left", padx=(0, 8))

        close_btn = ttk.Button(
            btn_row,
            text="Close",
            style="Secondary.TButton",
            command=self._close_error_popup,
        )
        close_btn.pack(side="right")

        popup.note_text = note_text  # type: ignore[attr-defined]
        popup.preview_text = preview_text  # type: ignore[attr-defined]
        popup.send_btn = send_btn  # type: ignore[attr-defined]
        popup.send_btn_tip = send_btn_tip  # type: ignore[attr-defined]
        popup.save_xml_btn = save_xml_btn  # type: ignore[attr-defined]
        popup.save_zip_btn = save_zip_btn  # type: ignore[attr-defined]
        popup.copy_btn = copy_btn  # type: ignore[attr-defined]
        popup.close_btn = close_btn  # type: ignore[attr-defined]
        popup.fallback_gh_btn = fallback_gh_btn  # type: ignore[attr-defined]
        popup.issue_link_btn = issue_link_btn  # type: ignore[attr-defined]
        popup.status_var = status_var  # type: ignore[attr-defined]
        popup.include_xml_var = include_xml_var  # type: ignore[attr-defined]
        popup.include_source_var = include_source_var  # type: ignore[attr-defined]
        popup.include_source_card = include_source_card  # type: ignore[attr-defined]
        popup.include_source_box = include_source_box  # type: ignore[attr-defined]
        popup.include_source_title_lbl = include_source_title_lbl  # type: ignore[attr-defined]
        popup.include_source_detail_lbl = include_source_detail_lbl  # type: ignore[attr-defined]
        popup.include_source_badge_lbl = include_source_badge_lbl  # type: ignore[attr-defined]
        popup.include_source_enabled = include_source_enabled  # type: ignore[attr-defined]
        popup.toggle_source_attachment = _toggle_source_attachment  # type: ignore[attr-defined]
        popup.known_issues_banner = known_issues_banner  # type: ignore[attr-defined]
        popup.known_issues_btn = known_issues_btn  # type: ignore[attr-defined]

        def _sync_feedback_send_state() -> None:
            if not is_feedback:
                return
            if str(send_btn.cget("text")) == "✓ Sent" or (
                self._report_thread is not None and self._report_thread.is_alive()
            ):
                send_btn_tip.text = ""
                send_btn_tip.hide()
                return
            note_len = len(note_text.get("1.0", "end-1c").strip())
            current_status = status_var.get()
            if note_len < MIN_FEEDBACK_NOTE_CHARS:
                send_btn.configure(state="disabled")
                send_btn_tip.text = send_disabled_tip
                if not current_status or current_status == feedback_hint_msg:
                    status_var.set(feedback_hint_msg)
            else:
                send_btn.configure(state="normal")
                send_btn_tip.text = ""
                send_btn_tip.hide()
                if current_status == feedback_hint_msg:
                    status_var.set("")

        def _on_note_change(_event: Optional[tk.Event] = None) -> None:
            _refresh_preview()
            _sync_feedback_send_state()

        def _on_text_modified(_event: Optional[tk.Event] = None) -> None:
            if note_text.edit_modified():
                note_text.edit_modified(False)
                _on_note_change()

        note_text.edit_modified(False)
        note_text.bind("<<Modified>>", _on_text_modified, add="+")
        note_text.bind("<KeyRelease>", _on_note_change, add="+")
        note_text.bind("<<Paste>>", lambda _e: popup.after_idle(_on_note_change), add="+")
        note_text.bind("<<Cut>>", lambda _e: popup.after_idle(_on_note_change), add="+")
        _sync_feedback_send_state()

        popup.refresh_preview = _on_note_change  # type: ignore[attr-defined]
        popup.sync_feedback_state = _sync_feedback_send_state  # type: ignore[attr-defined]

        self._error_widgets = {
            "note_text": note_text,
            "preview_frame": preview_frame,
            "preview_text": preview_text,
            "send_btn": send_btn,
            "send_btn_tip": send_btn_tip,
            "save_xml_btn": save_xml_btn,
            "save_zip_btn": save_zip_btn,
            "copy_btn": copy_btn,
            "close_btn": close_btn,
            "fallback_gh_btn": fallback_gh_btn,
            "issue_link": issue_link_btn,
            "status_var": status_var,
            "refresh_attach_card": _refresh_attach_card_cb,
            "refresh_known_issues_banner": _refresh_known_issues_cb,
        }

        popup.protocol("WM_DELETE_WINDOW", self._close_error_popup)
        popup.bind("<Escape>", lambda _e: self._close_error_popup())

        popup.update_idletasks()
        w = max(560, popup.winfo_reqwidth())
        h = popup.winfo_reqheight()
        sw = max(w, popup.winfo_screenwidth())
        sh = max(h, popup.winfo_screenheight())
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        popup.geometry(f"{w}x{h}+{x}+{y}")

        if master_state != "withdrawn":
            apply_windows_titlebar_theme(popup, p.is_dark)
            popup.deiconify()
            popup.lift()
            popup.focus_force()
            if is_feedback:
                note_text.focus_set()

        self._error_popup = popup
        log.info(
            "Displayed diagnostic error dialog (fp=%s, is_crash=%s, is_feedback=%s)",
            report.fingerprint,
            is_crash,
            is_feedback,
        )
        return popup

    # ---------- Actions & Updates ----------
    def _start_update_check(self) -> None:
        def check() -> None:
            try:
                info = self.update_checker(__version__)
            except Exception as exc:
                log.warning("Update check failed (continuing offline): %s", exc)
                return
            if info is not None:
                self.q.put(("update_available", info))

        self.update_thread = threading.Thread(target=check, daemon=True, name="update-check")
        self.update_thread.start()

    def _start_model_prefetch(self) -> None:
        log.info("Starting background AI model download...")
        self._prefetch_cancel_event.clear()
        self._prefetch_active = True
        self._prefetch_error = None

        def prefetch() -> None:
            try:
                self.model_manager.ensure(
                    progress=lambda d, t: self.q.put(("models_progress", (d, t))),
                    is_cancelled=self._prefetch_cancel_event.is_set,
                )
                self.q.put(("models_ready", None))
            except CancelledError:
                log.info("Background AI model download cancelled")
                self.q.put(("models_cancelled", None))
            except Exception as exc:
                log.warning("Background AI model download failed: %s", exc, exc_info=True)
                self.q.put(("models_error", str(exc)))

        self.model_thread = threading.Thread(target=prefetch, daemon=True, name="model-prefetch")
        self.model_thread.start()

    def on_update_clicked(self) -> None:
        info = self._available_update
        if info is None or self._busy:
            return
        if self._store_mode:
            yes = bool(
                self.ask_yes_no(
                    "Update available in Microsoft Store",
                    f"A newer version of PDF to MuseScore (v{info.version}) is available "
                    f"(you are running Store v{__version__}).\n\n"
                    "Would you like to open the Microsoft Store page to get the latest update?",
                )
            )
            if not yes:
                log.info("Microsoft Store update prompt for v%s deferred by user.", info.version)
                return
            self.on_open_store_page()
            return
        yes = bool(
            self.ask_yes_no(
                "Update available",
                f"A newer version of PDF to MuseScore (v{info.version}) is available "
                f"(you have v{__version__}).\n\nWould you like to download and install it now?",
            )
        )
        if not yes:
            log.info("Update to v%s deferred by user.", info.version)
            return
        if not info.download_url.lower().endswith(".exe"):
            log.info("Opening release page: %s", info.release_url)
            self.open_url(info.release_url)
            return

        self._set_busy(True)
        self._set_progress_visible(True)
        self.progress["value"] = 0
        self.pct_var.set("0%")
        self.elapsed_var.set("")
        self.status_var.set(f"Downloading update v{info.version}...")
        dest_dir = Path(self.config_.work_dir).resolve().parent / "updates"

        def download_work() -> None:
            try:
                installer = self.installer_downloader(
                    info,
                    dest_dir,
                    progress=lambda p, m: self.q.put(("progress", (p, m))),
                )
                self.q.put(("update_ready", installer))
            except UpdateError as exc:
                log.error("Update download failed: %s", exc)
                self.q.put(("update_error", str(exc)))
            except Exception as exc:
                log.exception("Unexpected error during update download")
                self.q.put(("update_error", f"Unexpected error: {exc}"))

        self.worker = threading.Thread(target=download_work, daemon=True, name="update-download")
        self.worker.start()

    def _file_picker_kwargs(self, title: str = "Choose Sheet Music (PDF or Image)") -> dict[str, object]:
        kwargs: dict[str, object] = {
            "title": title,
            "filetypes": [
                ("Sheet Music (PDF & Images)", f"*.pdf {_SUPPORTED_IMAGE_GLOB}"),
                ("PDF files", "*.pdf"),
                ("Image files", _SUPPORTED_IMAGE_GLOB),
            ],
        }
        if self._last_dir and Path(self._last_dir).is_dir():
            kwargs["initialdir"] = self._last_dir
        return kwargs

    def _ask_open_files(self, title: str = "Choose Sheet Music (PDF or Image)") -> list[Path]:
        open_kwargs = self._file_picker_kwargs(title=title)
        if self.ask_open_many is not None:
            raw = self.ask_open_many(**open_kwargs)
        elif self.ask_open is filedialog.askopenfilename:
            raw = filedialog.askopenfilenames(**open_kwargs)
        else:
            single = self.ask_open(**open_kwargs)
            return [Path(single)] if single else []

        if not raw:
            return []
        if isinstance(raw, str):
            try:
                items = self.tk.splitlist(raw)
            except Exception:
                items = [raw]
            return [Path(item) for item in items if item]
        return [Path(item) for item in raw if item]

    def on_load(self) -> None:
        paths = self._ask_open_files(title="Choose Sheet Music (PDF or Image)")
        if not paths:
            log.debug("Load cancelled")
            return
        if len(paths) == 1 and self.score_mode_var.get() != "batch":
            self.load_source(paths[0])
            return
        self.set_score_mode("batch")
        self._add_to_batch_queue(paths, replace=True)

    def on_add_more_files(self) -> None:
        if self._busy:
            return
        paths = self._ask_open_files(title="Add More Parts or Pages")
        if not paths:
            return
        self.set_score_mode("batch")
        added = self._add_to_batch_queue(paths)
        if added:
            self.status_var.set(f"Added {added} file(s) to batch queue ({len(self.batch_files)} total).")

    def on_batch_add_files(self) -> None:
        if self._busy:
            return
        paths = self._ask_open_files(title="Add Sheet Music Files to Batch")
        if not paths:
            return
        added = self._add_to_batch_queue(paths)
        self.status_var.set(
            f"Added {added} file(s) ({len(self.batch_files)} in queue)."
            if added
            else "Selected file(s) are already in the queue."
        )

    def on_batch_add_folder(self) -> None:
        if self._busy:
            return
        dir_kwargs: dict[str, object] = {"title": "Choose Folder of Sheet Music Parts"}
        if self._last_dir and Path(self._last_dir).is_dir():
            dir_kwargs["initialdir"] = self._last_dir
        chosen = self.ask_dir(**dir_kwargs)
        if not chosen:
            return
        folder = Path(chosen)
        self._last_dir = str(folder)
        found, skipped = discover_supported_files(folder)
        if not found:
            self.show_error(
                "No sheet music found",
                f"No supported PDF or image files were found in:\n{folder}",
            )
            return
        added = self._add_to_batch_queue(found)
        note = f"Added {added} file(s) from {folder.name}"
        if skipped:
            note += f" (skipped {skipped} unsupported file(s))"
        self.status_var.set(note + ".")
        self.save_preferences()

    def _preview_batch_index(self, index: int) -> None:
        if not (0 <= index < len(self.batch_files)):
            self.pdf = None
            self.total_pages = 0
            self.preview_pane.set_pdf(None, 0)
            return
        target = self.batch_files[index]
        pages = self._batch_page_counts.get(target, 1)
        self.pdf = target
        self.total_pages = pages
        self.preview_pane.set_pdf(target, total_pages=pages)

    def _add_to_batch_queue(self, paths: Sequence[Path], *, replace: bool = False) -> int:
        if replace:
            self.batch_files.clear()
            self._batch_page_counts.clear()
            self._batch_statuses.clear()
            self._batch_errors.clear()

        existing_keys = {str(p.resolve()).lower() if p.exists() else str(p).lower() for p in self.batch_files}
        added = 0
        rejected: list[Path] = []
        first_new_idx: Optional[int] = None

        for raw in paths:
            p = Path(raw)
            if not is_supported_input(p):
                rejected.append(p)
                continue
            key = str(p.resolve()).lower() if p.exists() else str(p).lower()
            if key in existing_keys:
                continue
            existing_keys.add(key)
            idx = len(self.batch_files)
            try:
                n_pages = max(1, int(self.page_counter(p)))
            except Exception:
                n_pages = 1
            self.batch_files.append(p)
            self._batch_page_counts[p] = n_pages
            self._batch_statuses[idx] = "pending"
            self._batch_errors.pop(idx, None)
            self._last_dir = str(p.parent)
            if first_new_idx is None:
                first_new_idx = idx
            added += 1

        if rejected and added == 0:
            self.show_error(
                "Unsupported file",
                "Choose sheet music PDFs or images (.png, .jpg, .webp, .bmp, .tif).",
            )
            return 0

        self._hide_result_banner()
        if self.batch_files:
            sel_idx = first_new_idx if first_new_idx is not None else 0
            self._refresh_batch_listbox(select_index=sel_idx)
            self._preview_batch_index(sel_idx)
        else:
            self._refresh_batch_listbox()
            self._preview_batch_index(-1)
        self._sync_batch_ui()
        self._fit_window_to_content(shrink=False)
        log.info("Batch queue updated: +%d file(s), total=%d", added, len(self.batch_files))
        return added

    def move_batch_selected(self, delta: int) -> None:
        if self._busy or not self.batch_files:
            return
        sel = self.batch_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        new_idx = idx + delta
        if not (0 <= new_idx < len(self.batch_files)):
            return
        self.batch_files[idx], self.batch_files[new_idx] = self.batch_files[new_idx], self.batch_files[idx]
        # Reset statuses cleanly on reorder
        self._batch_statuses = {i: "pending" for i in range(len(self.batch_files))}
        self._batch_errors.clear()
        self._refresh_batch_listbox(select_index=new_idx)
        self._preview_batch_index(new_idx)
        self._sync_batch_action_states()
        log.debug("Moved batch item %d -> %d (%s)", idx, new_idx, self.batch_files[new_idx].name)

    def on_batch_remove(self) -> None:
        if self._busy or not self.batch_files:
            return
        sel = self.batch_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        removed = self.batch_files.pop(idx)
        self._batch_statuses = {i: "pending" for i in range(len(self.batch_files))}
        self._batch_errors.clear()
        next_idx = min(idx, len(self.batch_files) - 1)
        self._refresh_batch_listbox(select_index=next_idx if next_idx >= 0 else None)
        self._preview_batch_index(next_idx)
        self._sync_batch_ui()
        self.status_var.set(f"Removed {removed.name} from list ({len(self.batch_files)} remaining).")
        log.info("Removed %s from batch queue", removed)

    def on_batch_clear(self) -> None:
        if self._busy or not self.batch_files:
            return
        self.batch_files.clear()
        self._batch_page_counts.clear()
        self._batch_statuses.clear()
        self._batch_errors.clear()
        self._preview_batch_index(-1)
        self._sync_batch_ui()
        self.status_var.set("Cleared batch list.")
        log.info("Cleared batch queue")

    def _on_batch_select(self, _event: Optional[tk.Event] = None) -> None:
        if not self.batch_files:
            return
        sel = self.batch_listbox.curselection()
        if sel:
            self._preview_batch_index(sel[0])
        self._sync_batch_action_states()

    def load_source(self, path: Path, *, _keep_mode: bool = False) -> bool:
        """Load a PDF or sheet-music image into the studio workspace."""
        source = Path(path)
        if not is_supported_input(source):
            log.warning("Rejected unsupported source file: %s", source)
            self.show_error(
                "Unsupported file",
                f"Unsupported file '{source.suffix or source.name}'. Choose a PDF or image (.png, .jpg, .webp, .bmp, .tif).",
            )
            return False

        if not _keep_mode and self.score_mode_var.get() == "batch":
            self.score_mode_var.set("single")

        self.pdf = source
        self._last_dir = str(source.parent)
        self._hide_result_banner()
        parent_str = str(source.parent)
        if len(parent_str) > 46:
            parent_str = "..." + parent_str[-43:]
        try:
            n_pages = int(self.page_counter(source))
            self.total_pages = max(1, n_pages)
            self.file_var.set(f"{source.name} ({n_pages} page{'s' if n_pages != 1 else ''})")
            self.file_meta_var.set(parent_str)
        except Exception:
            log.warning("Could not count pages in %s", source, exc_info=True)
            self.total_pages = 1
            self.file_var.set(source.name)
            self.file_meta_var.set(parent_str)

        if self.total_pages == 1 and self.pages_var.get().strip():
            self.pages_var.set("")

        self.preview_pane.set_pdf(source, total_pages=self.total_pages)
        self._sync_source_ui()
        self._sync_pages_feedback()
        if self._prefetch_active:
            self.elapsed_var.set("")
        else:
            self._set_progress_visible(False)
            self.progress["value"] = 0
            self.pct_var.set("0%")
            self.elapsed_var.set("")
            if self._prefetch_error and not self.model_manager.status().ready:
                self.status_var.set(
                    "Loaded file — AI models still need to be downloaded on Convert. See Activity Log."
                )
            else:
                self.status_var.set("Ready. Pick a preset or click Convert & Save.")
        log.info("Selected source file: %s (%d page(s))", source, self.total_pages)
        self.save_preferences()
        self._set_busy(False)
        self._fit_window_to_content(shrink=self.total_pages <= 1)
        return True

    def on_drop_files(self, paths: Sequence[Path]) -> None:
        """Handle files or folders dropped onto the application window via Windows Explorer."""
        try:
            if self._busy:
                log.info("Ignoring dropped file(s) while conversion is running")
                self.status_var.set("Wait for the current conversion to finish before loading another file.")
                return
            candidates = [Path(p) for p in paths]
            supported: list[Path] = []
            skipped = 0
            for item in candidates:
                if item.is_dir():
                    found, dir_skipped = discover_supported_files(item)
                    supported.extend(found)
                    skipped += dir_skipped
                elif item.is_file() and is_supported_input(item):
                    supported.append(item)
                else:
                    skipped += 1

            if len(supported) >= 2 or (supported and self.score_mode_var.get() == "batch"):
                self.set_score_mode("batch")
                added = self._add_to_batch_queue(supported)
                msg = f"Added {added} file(s) to batch queue ({len(self.batch_files)} total)."
                if skipped:
                    msg += f" Skipped {skipped} unsupported item(s)."
                self.status_var.set(msg)
                self.save_preferences()
                log.info("Dropped %d supported file(s) into batch queue (skipped=%d)", len(supported), skipped)
                return

            if len(supported) == 1:
                log.info("Dropped file: %s", supported[0])
                self.load_source(supported[0])
                return

            if candidates:
                log.warning("Dropped unsupported file(s): %s", [str(p) for p in candidates])
                self.show_error(
                    "Unsupported file",
                    "Drop a sheet music PDF or image (.png, .jpg, .webp, .bmp, .tif).",
                )
        except Exception as exc:
            log.exception("Failed to open dropped file(s): %s", [str(p) for p in paths])
            src_candidate = Path(paths[0]) if paths else None
            self._last_source_for_report = src_candidate
            report = collect_bug_report(
                user_message="Could not open dropped file.",
                error_detail=f"{type(exc).__name__}: {exc}",
                error_type=type(exc).__name__,
                stage="Drag and Drop",
                mode="UI",
                traceback_text=traceback.format_exc(),
                log_dir=Path(self.config_.log_dir),
                source_path=src_candidate,
                musescore_status=self._musescore_status_label(),
            )
            self._show_error_dialog(report, is_crash=False)

    def on_convert(self) -> None:
        if self._busy:
            return
        mode = self.score_mode_var.get()
        if mode == "batch":
            if not self.batch_files:
                return
            try:
                options = self.collect_options()
            except OptionsError as exc:
                self.show_error("Invalid parameter", str(exc))
                return
            self.save_preferences()
            combine = self.batch_output_mode_var.get() == "combine"
            if combine:
                types = [MSCZ_TYPE, XML_TYPE] if self.musescore_available() else [XML_TYPE, MSCZ_TYPE]
                ext = types[0][1][1:]
                out = self.ask_save(
                    title="Save Combined Single Part As",
                    initialfile=f"{self.batch_files[0].stem}_combined{ext}",
                    defaultextension=ext,
                    filetypes=types,
                )
                if not out:
                    log.debug("Combined batch save cancelled")
                    return
                self.start_batch_conversion(
                    list(self.batch_files),
                    combine_into_one=True,
                    combined_output=Path(out),
                    options=options,
                )
            else:
                init_dir = self._batch_output_dir or self._last_dir or str(self.batch_files[0].parent)
                dir_kwargs: dict[str, object] = {"title": "Choose Output Folder for Converted Parts"}
                if init_dir and Path(init_dir).is_dir():
                    dir_kwargs["initialdir"] = init_dir
                chosen_dir = self.ask_dir(**dir_kwargs)
                if not chosen_dir:
                    log.debug("Batch output folder selection cancelled")
                    return
                self._batch_output_dir = str(chosen_dir)
                self.save_preferences()
                fmt = self.batch_format_var.get() if self._has_musescore else ".musicxml"
                self.start_batch_conversion(
                    list(self.batch_files),
                    output_dir=Path(chosen_dir),
                    output_format=fmt,
                    combine_into_one=False,
                    options=options,
                )
            return

        if not self.pdf:
            return
        try:
            options = self.collect_options()
        except OptionsError as exc:
            self.show_error("Invalid parameter", str(exc))
            return
        self.save_preferences()
        types = [MSCZ_TYPE, XML_TYPE] if self.musescore_available() else [XML_TYPE, MSCZ_TYPE]
        ext = types[0][1][1:]
        out = self.ask_save(
            title="Save as",
            initialfile=self.pdf.stem + ext,
            defaultextension=ext,
            filetypes=types,
        )
        if not out:
            log.debug("Save cancelled")
            return
        self.start_conversion(self.pdf, Path(out), self.pages_var.get().strip() or None, options=options)

    def on_abort(self) -> None:
        log.info("Abort requested by user...")
        self._cancel_event.set()
        if self._prefetch_active:
            self._prefetch_cancel_event.set()
        self.abort_btn.configure(state="disabled")
        self.status_var.set("Aborting conversion (stopping after current step)...")

    def _report_tk_exception(self, exc: type[BaseException], val: BaseException, tb: Any) -> None:
        log.error("Unhandled error in UI callback", exc_info=(exc, val, tb))
        try:
            self.status_var.set("An unexpected error occurred. See Activity Log.")
            self.log_section.set_expanded(True)
        except Exception:
            pass
        try:
            if self._error_popup is None or not self._error_popup.winfo_exists():
                tb_text = "".join(traceback.format_exception(exc, val, tb))
                err_name = getattr(exc, "__name__", "TkError")
                report = collect_bug_report(
                    user_message="An unexpected UI error occurred.",
                    error_detail=f"{err_name}: {val}",
                    error_type=err_name,
                    stage="UI Callback",
                    mode="UI",
                    traceback_text=tb_text,
                    log_dir=Path(self.config_.log_dir),
                    source_path=self.pdf or self._last_source_for_report,
                    output_path=self._last_output_for_report,
                    conversion_options=_format_conversion_options(
                        self._last_options_for_report,
                        self._last_pages_spec_for_report,
                    ),
                    musescore_status=self._musescore_status_label(),
                )
                self.after(0, lambda r=report: self._show_error_dialog(r, is_crash=False))
        except Exception:
            pass

    def start_conversion(
        self,
        pdf: Path,
        out: Path,
        pages_spec: Optional[str] = None,
        options: Optional[ConversionOptions] = None,
    ) -> None:
        self._cancel_event.clear()
        self._close_completion_popup()
        self._close_error_popup()
        self._hide_result_banner()
        self._last_source_for_report = Path(pdf)
        self._last_output_for_report = Path(out)
        self._last_options_for_report = options
        self._last_pages_spec_for_report = pages_spec
        self._reset_log_run_state()
        self._converting = True
        self._started_at = time.monotonic()
        self._set_busy(True)
        self._set_progress_visible(True)
        self.progress["value"] = 0
        self.pct_var.set("0%")
        self.elapsed_var.set("0:00")
        self._tick_elapsed()

        pipeline = self.pipeline_factory(
            config=self.config_,
            confirm=self._confirm_from_worker,
            progress=lambda p, m: self.q.put(("progress", (p, m))),
            is_cancelled=self._cancel_event.is_set,
            model_manager=self.model_manager,
        )
        is_full = options.full_score if options is not None else bool(self.full_score_var.get())
        mode_label = "Full Score" if is_full else "Single Part"

        def work() -> None:
            try:
                self.q.put(("done", pipeline.convert(pdf, out, pages_spec=pages_spec, options=options)))
            except CancelledError:
                self.q.put(("aborted", None))
            except ConversionError as exc:
                log.error(
                    "Conversion failed [stage=%s]: %s",
                    exc.stage,
                    exc,
                    exc_info=log.isEnabledFor(logging.DEBUG),
                )
                cause_type = type(exc.__cause__).__name__ if exc.__cause__ is not None else type(exc).__name__
                failure = _ConversionFailure(
                    error_type=cause_type,
                    user_message=exc.user_message,
                    detail=exc.detail,
                    stage=exc.stage,
                    mode=mode_label,
                    musescore_error=exc.musescore_error,
                    traceback_text=traceback.format_exc(),
                    staged_musicxml=exc.staged_musicxml,
                    source_path=pdf,
                    output_path=out,
                    is_user_error=exc.is_user_error,
                )
                self.q.put(("error", failure))
            except Exception as exc:  # unexpected - log full traceback
                log.exception("Unexpected error during conversion")
                failure = _ConversionFailure(
                    error_type=type(exc).__name__,
                    user_message="Unexpected error.",
                    detail=f"{type(exc).__name__}: {exc}",
                    stage="Conversion",
                    mode=mode_label,
                    traceback_text=traceback.format_exc(),
                    source_path=pdf,
                    output_path=out,
                )
                self.q.put(("error", failure))

        self.worker = threading.Thread(target=work, daemon=True, name="conversion")
        self.worker.start()

    def start_batch_conversion(
        self,
        sources: Sequence[Path],
        *,
        output_dir: Optional[Path] = None,
        output_format: str = ".mscz",
        combine_into_one: bool = False,
        combined_output: Optional[Path] = None,
        options: Optional[ConversionOptions] = None,
    ) -> None:
        source_list = [Path(s) for s in sources]
        self._cancel_event.clear()
        self._close_completion_popup()
        self._close_error_popup()
        self._hide_result_banner()
        self._last_batch_result = None
        self._last_source_for_report = source_list[0] if source_list else None
        self._last_output_for_report = Path(combined_output) if combined_output is not None else output_dir
        self._last_options_for_report = options
        self._last_pages_spec_for_report = None
        self._batch_statuses = {i: "pending" for i in range(len(source_list))}
        self._batch_errors.clear()
        self._refresh_batch_listbox()
        self._reset_log_run_state()
        self._converting = True
        self._started_at = time.monotonic()
        self._set_busy(True)
        self._set_progress_visible(True)
        self.progress["value"] = 0
        self.pct_var.set("0%")
        self.elapsed_var.set("0:00")
        self._tick_elapsed()

        pipeline = self.pipeline_factory(
            config=self.config_,
            confirm=self._confirm_from_worker,
            progress=lambda p, m: self.q.put(("progress", (p, m))),
            is_cancelled=self._cancel_event.is_set,
            model_manager=self.model_manager,
        )
        mode_label = "Single Part (Combined)" if combine_into_one else "Single Part (Batch)"

        def work() -> None:
            try:
                res = pipeline.convert_batch(
                    source_list,
                    output_dir=output_dir,
                    output_format=output_format,
                    combine_into_one=combine_into_one,
                    combined_output=combined_output,
                    options=options,
                    item_callback=lambda idx, src, status, out_p, err_msg: self.q.put(
                        ("batch_item", (idx, src, status, out_p, err_msg))
                    ),
                )
                self.q.put(("batch_done", res))
            except CancelledError:
                self.q.put(("aborted", None))
            except ConversionError as exc:
                log.error(
                    "Batch conversion failed [stage=%s]: %s",
                    exc.stage,
                    exc,
                    exc_info=log.isEnabledFor(logging.DEBUG),
                )
                cause_type = type(exc.__cause__).__name__ if exc.__cause__ is not None else type(exc).__name__
                failure = _ConversionFailure(
                    error_type=cause_type,
                    user_message=exc.user_message,
                    detail=exc.detail,
                    stage=exc.stage,
                    mode=mode_label,
                    musescore_error=exc.musescore_error,
                    traceback_text=traceback.format_exc(),
                    staged_musicxml=exc.staged_musicxml,
                    source_path=source_list[0] if source_list else None,
                    output_path=combined_output or output_dir,
                    is_user_error=exc.is_user_error,
                )
                self.q.put(("error", failure))
            except Exception as exc:
                log.exception("Unexpected error during batch conversion")
                failure = _ConversionFailure(
                    error_type=type(exc).__name__,
                    user_message="Unexpected error.",
                    detail=f"{type(exc).__name__}: {exc}",
                    stage="Batch Conversion",
                    mode=mode_label,
                    traceback_text=traceback.format_exc(),
                    source_path=source_list[0] if source_list else None,
                    output_path=combined_output or output_dir,
                )
                self.q.put(("error", failure))

        self.worker = threading.Thread(target=work, daemon=True, name="batch-conversion")
        self.worker.start()

    def _confirm_from_worker(self, message: str) -> bool:
        self._confirm_event.clear()
        self.q.put(("confirm", message))
        self._confirm_event.wait()
        return self._confirm_answer

    def _check_and_show_dual_install(self) -> None:
        try:
            notice = self._dual_install_checker()
        except Exception as exc:
            log.debug("Dual install check failed: %s", exc)
            return
        if notice is None:
            return
        if notice.dismiss_key and notice.dismiss_key == self._dismissed_dual_install:
            log.debug("Suppressing dismissed dual-install banner (%s)", notice.dismiss_key)
            return
        self._dual_install_notice = notice
        self.dual_install_lbl.configure(text=notice.message)
        if notice.show_store_update:
            if not self.dual_install_store_btn.winfo_manager():
                self.dual_install_store_btn.pack(
                    side="right", padx=(6, 0), before=self.dual_install_lbl
                )
        elif self.dual_install_store_btn.winfo_manager():
            self.dual_install_store_btn.pack_forget()
        if not self.dual_install_banner.winfo_manager():
            self.dual_install_banner.pack(fill="x", pady=(4, 4), before=self._workspace)
            self._fit_window_to_content()

    def on_dismiss_dual_install(self) -> None:
        if self.dual_install_banner.winfo_manager():
            self.dual_install_banner.pack_forget()
            self._fit_window_to_content(shrink=True)
        if self._dual_install_notice is not None:
            self._dismissed_dual_install = self._dual_install_notice.dismiss_key
            self.save_preferences()
            log.info("Dismissed dual-install notice (%s)", self._dismissed_dual_install)

    def _check_previous_crash(self) -> None:
        try:
            crash = detect_previous_crash(
                Path(self.config_.log_dir),
                dismissed_signature=self._dismissed_crash,
            )
        except Exception as exc:
            log.debug("Previous crash check failed: %s", exc)
            return
        if crash is None:
            return
        self._crash_notice = crash
        when = f" ({crash.timestamp.replace('T', ' ')})" if crash.timestamp else ""
        self.crash_banner_lbl.configure(
            text=f"PDF to MuseScore closed unexpectedly in a previous session{when}."
        )
        if not self.crash_banner.winfo_manager():
            self.crash_banner.pack(fill="x", pady=(4, 4), before=self._workspace)
            self._fit_window_to_content()

    def on_dismiss_crash_banner(self) -> None:
        self._acknowledge_crash()
        log.info("Dismissed previous crash notice (%s)", self._dismissed_crash)

    def on_report_previous_crash(self) -> None:
        crash = self._crash_notice
        if crash is None:
            return
        report = collect_bug_report(
            user_message="The application closed unexpectedly during a previous session.",
            error_detail=crash.excerpt,
            error_type="PreviousCrash",
            stage="Previous session",
            mode="Crash Recovery",
            traceback_text=crash.excerpt,
            log_dir=Path(self.config_.log_dir),
        )
        self._show_error_dialog(report, is_crash=True)

    def on_open_store_page(self) -> None:
        log.info("Opening Microsoft Store product page: %s", MSIX_STORE_URI)
        opened = False
        try:
            opened = bool(self.open_url(MSIX_STORE_URI))
        except Exception as exc:
            log.warning("Could not open Store app URI (%s); falling back to web Store URL", exc)
        if not opened:
            log.info("Opening Microsoft Store web URL: %s", MSIX_STORE_WEB_URL)
            self.open_url(MSIX_STORE_WEB_URL)

    def on_open_installed_apps(self) -> None:
        log.info("Opening Windows Installed Apps settings: %s", WINDOWS_INSTALLED_APPS_URI)
        self.open_url(WINDOWS_INSTALLED_APPS_URI)

    def on_dismiss_full_score_guide(self) -> None:
        self._dismissed_full_score_guide = True
        if self.full_score_guide_banner.winfo_manager():
            self.full_score_guide_banner.pack_forget()
            self._fit_window_to_content(shrink=True)
        self.save_preferences()
        log.info("Dismissed Full Score tips banner")

    def _on_guide_closed(self) -> None:
        self._guide_dialog = None

    def _close_guide_dialog(self) -> None:
        dlg = self._guide_dialog
        self._guide_dialog = None
        if dlg is not None:
            dlg.close()

    def on_open_guide(self) -> GuideDialog:
        if self._guide_dialog is not None and self._guide_dialog.is_open():
            self._guide_dialog.lift_and_focus()
            return self._guide_dialog
        self._guide_dialog = GuideDialog(
            self.master,
            self.palette,
            self._ui_font,
            engine_version=self.engine_version,
            on_close=self._on_guide_closed,
            on_feedback=self.on_open_feedback,
            on_open_docs=self.open_url,
        )
        return self._guide_dialog

    def on_open_logs(self) -> None:
        path = Path(self.config_.log_dir).resolve()
        path.mkdir(parents=True, exist_ok=True)
        self.open_folder(str(path))

    def on_open_github(self) -> None:
        log.info("Opening GitHub repository: %s", GITHUB_REPO_URL)
        self.open_url(GITHUB_REPO_URL)

    def on_open_feedback(self) -> None:
        if (
            self._error_popup is not None
            and self._error_popup.winfo_exists()
            and self._active_error_is_feedback
        ):
            log.debug("Feedback dialog already open; focusing existing window")
            try:
                if self._master_window_state() != "withdrawn":
                    self._error_popup.deiconify()
                    self._error_popup.lift()
                    self._error_popup.focus_force()
                    note_w = self._error_widgets.get("note_text")
                    if note_w is not None and note_w.winfo_exists():
                        note_w.focus_set()
            except Exception:
                pass
            return
        log.info("Opening built-in feedback / bug report dialog")
        try:
            current_opts: Optional[ConversionOptions] = self.collect_options()
        except Exception:
            current_opts = self._last_options_for_report
        is_full = bool(self.full_score_var.get())
        report = collect_bug_report(
            report_kind="feedback",
            user_message="User-submitted feedback or issue report.",
            error_type="UserFeedback",
            stage="Feedback",
            mode="Full Score" if is_full else "Single Part",
            log_dir=Path(self.config_.log_dir),
            source_path=self.pdf or self._last_source_for_report,
            output_path=self._last_output_for_report,
            conversion_options=_format_conversion_options(
                current_opts,
                self.pages_var.get().strip() or self._last_pages_spec_for_report,
            ),
            musescore_status=self._musescore_status_label(),
        )
        self._show_error_dialog(report, is_crash=False, is_feedback=True)

    def on_open_result(self) -> None:
        if self._last_result_is_batch_folder and self._last_batch_dir is not None:
            self.open_folder(str(self._last_batch_dir))
            return
        if self._last_output is None:
            return
        self.open_file(str(self._last_output))

    def on_reveal_result(self) -> None:
        if self._last_output is None:
            return
        self.reveal_file(self._last_output)

    # ---------- Queue Processing (GUI Thread) ----------
    def _is_log_at_bottom(self) -> bool:
        """Return True when the Activity Log viewport is scrolled to the tail (or empty/unmapped)."""
        if self.log_text.index("end-1c") == "1.0":
            return True
        first, last = self.log_text.yview()
        return last >= 0.999 or (first == 0.0 and last == 0.0)

    def _append_log(self, payload: object) -> None:
        if isinstance(payload, tuple) and len(payload) == 2:
            levelno, text = int(payload[0]), str(payload[1])
        else:
            levelno, text = logging.INFO, str(payload)

        if levelno >= logging.ERROR:
            tag = "CRITICAL" if levelno >= logging.CRITICAL else "ERROR"
            self._log_error_count += 1
        elif levelno >= logging.WARNING:
            tag = "WARNING"
            self._log_warning_count += 1
        elif levelno <= logging.DEBUG:
            tag = "DEBUG"
        else:
            tag = "INFO"

        self._log_entries.append((tag, text))
        if len(self._log_entries) > self.MAX_LOG_ENTRIES:
            excess = len(self._log_entries) - self.MAX_LOG_ENTRIES
            del self._log_entries[:excess]
            self._log_run_start = max(0, self._log_run_start - excess)

        if self._matches_log_filter(tag):
            follow = self._is_log_at_bottom()
            self.log_text.configure(state="normal")
            self.log_text.insert("end", text + "\n", (tag,))
            if follow:
                self.log_text.yview_moveto(1.0)
            self.log_text.configure(state="disabled")

        self._sync_log_filter_pills()

    def process_queue(self) -> None:
        while True:
            try:
                kind, payload = self.q.get_nowait()
            except queue.Empty:
                return
            if kind == "log":
                self._append_log(payload)
            elif kind == "progress":
                pct, msg = payload
                self.progress["value"] = pct
                self.pct_var.set(f"{int(pct)}%")
                self.status_var.set(msg)
            elif kind == "confirm":
                self._confirm_answer = bool(
                    self.ask_yes_no(
                        "Install required program",
                        payload + "\n\nWindows may ask for permission to make changes. Internet is required.",
                    )
                )
                self._confirm_event.set()
            elif kind == "batch_item":
                idx, _src, status, _out_p, err_msg = payload
                self._batch_statuses[int(idx)] = str(status)
                if err_msg:
                    self._batch_errors[int(idx)] = str(err_msg)
                self._refresh_batch_listbox()
            elif kind == "batch_done":
                res: BatchResult = payload
                self._last_batch_result = res
                for i, item in enumerate(res.items):
                    self._batch_statuses[i] = item.status
                    if item.error is not None:
                        self._batch_errors[i] = item.error.user_message
                self._refresh_batch_listbox()
                elapsed_text = (
                    format_elapsed(time.monotonic() - self._started_at)
                    if self._started_at > 0
                    else ""
                )
                self._set_busy(False)
                if res.combine_into_one and res.combined_output is not None:
                    self.progress["value"] = 100
                    self.pct_var.set("100%")
                    self.status_var.set(f"Done! Saved {res.combined_output.name}")
                    self._show_result_banner(res.combined_output)
                    self._notify_taskbar()
                    self._show_completion_popup(res.combined_output, elapsed_text)
                else:
                    if res.cancelled:
                        self._set_progress_visible(False)
                        self.progress["value"] = 0
                        self.pct_var.set("0%")
                        self.status_var.set(
                            f"Batch cancelled — saved {len(res.succeeded)} of {res.total} part(s)."
                        )
                    else:
                        self.progress["value"] = 100
                        self.pct_var.set("100%")
                        if res.failed:
                            self.status_var.set(
                                f"Batch finished: {len(res.succeeded)} of {res.total} converted ({len(res.failed)} failed)."
                            )
                            self.log_section.set_expanded(True)
                        else:
                            self.status_var.set(f"Done! Converted all {len(res.succeeded)} parts.")
                    self._show_batch_result_banner(res)
                    self._notify_taskbar()
                    self._show_batch_completion_popup(res, elapsed_text)
            elif kind == "done":
                out_path = Path(payload)
                elapsed_text = (
                    format_elapsed(time.monotonic() - self._started_at)
                    if self._started_at > 0
                    else ""
                )
                self._set_busy(False)
                self.progress["value"] = 100
                self.pct_var.set("100%")
                self.status_var.set(f"Done! Saved {out_path.name}")
                self._show_result_banner(out_path)
                self._notify_taskbar()
                self._show_completion_popup(out_path, elapsed_text)
            elif kind == "aborted":
                self._set_busy(False)
                self._set_progress_visible(False)
                self.progress["value"] = 0
                self.pct_var.set("0%")
                self.status_var.set("Conversion aborted by user.")
            elif kind == "error":
                self._set_busy(False)
                self._set_progress_visible(False)
                self.progress["value"] = 0
                self.pct_var.set("0%")
                if isinstance(payload, _ConversionFailure) and payload.is_user_error:
                    self.status_var.set("Could not convert file. See message for tips.")
                    self._notify_taskbar()
                    self.show_error("Could not convert file", payload.user_message)
                else:
                    self.status_var.set("Conversion failed. See Activity Log for details.")
                    self.log_section.set_expanded(True)
                    self._notify_taskbar()
                    if isinstance(payload, _ConversionFailure):
                        report = self._build_report_from_failure(payload)
                    else:
                        report = collect_bug_report(
                            user_message=str(payload),
                            error_type="ConversionError",
                            stage="Conversion",
                            log_dir=Path(self.config_.log_dir),
                            source_path=self._last_source_for_report,
                            output_path=self._last_output_for_report,
                            conversion_options=_format_conversion_options(
                                self._last_options_for_report,
                                self._last_pages_spec_for_report,
                            ),
                            musescore_status=self._musescore_status_label(),
                        )
                    self._show_error_dialog(report, is_crash=False)
            elif kind == "bug_report_sent":
                res: BugReportResult = payload
                if self._error_popup is not None and self._error_popup.winfo_exists():
                    status_v = self._error_widgets.get("status_var")
                    send_b = self._error_widgets.get("send_btn")
                    link_w = self._error_widgets.get("issue_link")
                    if status_v is not None:
                        label_num = f" #{res.issue_number}" if res.issue_number else ""
                        attach_suffix = " (with private attachment)" if res.attachment_uploaded else ""
                        status_v.set(
                            f"✓ Added +1 to Issue{label_num}{attach_suffix}:"
                            if res.duplicate
                            else f"✓ Opened Issue{label_num}{attach_suffix}:"
                        )
                    if send_b is not None:
                        send_b.configure(text="✓ Sent", state="disabled")
                    if link_w is not None:
                        link_w.configure(
                            text=res.issue_url,
                            command=lambda u=res.issue_url: self.open_url(u),
                        )
                        if not link_w.winfo_manager():
                            link_w.pack(side="left", padx=(6, 0))
                if self._active_error_is_crash:
                    self._acknowledge_crash()
            elif kind == "bug_report_error":
                if self._error_popup is not None and self._error_popup.winfo_exists():
                    status_v = self._error_widgets.get("status_var")
                    send_b = self._error_widgets.get("send_btn")
                    fb_b = self._error_widgets.get("fallback_gh_btn")
                    if status_v is not None:
                        status_v.set(f"Could not send automatically ({payload}).")
                    if send_b is not None:
                        sync_fn = getattr(self._error_popup, "sync_feedback_state", None)
                        if self._active_error_is_feedback and callable(sync_fn):
                            sync_fn()
                        else:
                            send_b.configure(state="normal")
                    if fb_b is not None and not fb_b.winfo_manager():
                        fb_b.pack(side="right")
            elif kind == "update_available":
                self._available_update = payload
                self.update_btn.configure(
                    text=f"↑ Update v{payload.version}",
                    state="disabled" if self._busy else "normal",
                )
                tip_text = (
                    f"Open Microsoft Store to update to v{payload.version} (running Store v{__version__})"
                    if self._store_mode
                    else f"Download and install v{payload.version} (running v{__version__})"
                )
                if "update_btn" in self.tooltips or "update_btn" in self._tooltip_groups:
                    self._set_tip_text("update_btn", tip_text)
                else:
                    self._attach_tip("update_btn", self.update_btn, custom_text=tip_text)
                if not self.update_btn.winfo_manager():
                    self.update_btn.pack(side="right", padx=(0, 8))
                if not self._busy:
                    self.on_update_clicked()
            elif kind == "update_ready":
                ver = self._available_update.version if self._available_update else ""
                self.progress["value"] = 100
                self.pct_var.set("100%")
                self.status_var.set(f"Launching installer for v{ver}...")
                log.info("Launching downloaded installer: %s", payload)
                self.launch_installer(str(payload))
                self._on_exit()
            elif kind == "update_error":
                self._set_busy(False)
                self._set_progress_visible(False)
                self.progress["value"] = 0
                self.pct_var.set("0%")
                self.status_var.set("Update failed. See Activity Log for details.")
                self.log_section.set_expanded(True)
                report = collect_bug_report(
                    user_message="Could not download the update.",
                    error_detail=str(payload),
                    error_type="UpdateError",
                    stage="Update Download",
                    mode="Updater",
                    log_dir=Path(self.config_.log_dir),
                    musescore_status=self._musescore_status_label(),
                )
                self._show_error_dialog(report, is_crash=False)
            elif kind == "models_progress":
                done_b, total_b = payload
                if not self._busy:
                    self._set_progress_visible(True)
                    denom = max(int(total_b), 1)
                    pct = min(99, max(0, int(100 * int(done_b) / denom)))
                    self.progress["value"] = pct
                    self.pct_var.set(f"{pct}%")
                    self.status_var.set(
                        f"Downloading AI models (one time): {done_b / 1e6:.0f} of ~{denom / 1e6:.0f} MB..."
                    )
            elif kind == "models_ready":
                self._prefetch_active = False
                self._prefetch_error = None
                if not self._busy:
                    self._set_progress_visible(False)
                    self.progress["value"] = 0
                    self.pct_var.set("0%")
                    if self.pdf is not None:
                        self.status_var.set("Ready. Pick a preset or click Convert & Save.")
                    else:
                        self.status_var.set("AI models ready. Select or drop a file to start.")
            elif kind == "models_cancelled":
                self._prefetch_active = False
                if not self._busy:
                    self._set_progress_visible(False)
                    self.progress["value"] = 0
                    self.pct_var.set("0%")
            elif kind == "models_error":
                self._prefetch_active = False
                self._prefetch_error = str(payload)
                if not self._busy:
                    self._set_progress_visible(False)
                    self.progress["value"] = 0
                    self.pct_var.set("0%")
                    self.status_var.set(
                        "AI models could not be downloaded — they will download when you convert. See Activity Log."
                    )

    def _poll(self) -> None:
        self.process_queue()
        self._after_id = self.after(self.POLL_MS, self._poll)

    def destroy(self) -> None:
        self._prefetch_cancel_event.set()
        self._close_guide_dialog()
        self._close_completion_popup()
        self._close_error_popup()
        try:
            self.save_preferences()
        except Exception:
            pass
        for tip in self._iter_all_tooltips():
            tip.hide()
        for aid_name in ("_after_id", "_elapsed_after_id"):
            aid = getattr(self, aid_name, None)
            if aid:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, aid_name, None)
        if self._drop_handle is not None:
            self._drop_handle.uninstall()
            self._drop_handle = None
        for seq, fid in self._shortcut_bindings:
            try:
                self.master.unbind(seq, fid)
            except Exception:
                pass
        self._shortcut_bindings.clear()
        if getattr(self, "_orig_tk_exception_handler", None) is not None:
            try:
                self.master.report_callback_exception = self._orig_tk_exception_handler
            except Exception:
                pass
            self._orig_tk_exception_handler = None
        logging.getLogger(APP_NAME).removeHandler(self.log_handler)
        super().destroy()


def run_gui(config: AppConfig) -> None:  # pragma: no cover - interactive main loop
    enable_high_dpi()
    root = tk.Tk()
    assets = get_assets_dir()
    ico_path = assets / "icon.ico"
    png_path = assets / "icon.png"
    try:
        if ico_path.is_file():
            root.iconbitmap(str(ico_path))
        if png_path.is_file():
            icon_photo = ImageTk.PhotoImage(Image.open(png_path), master=root)
            root.iconphoto(True, icon_photo)
            root._app_icon_ref = icon_photo  # keep alive on root
    except Exception as exc:  # pragma: no cover
        log.debug("Window icon setup skipped: %s", exc)

    app = App(root, config)

    def on_window_close() -> None:
        app.save_preferences()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_window_close)
    root.update_idletasks()
    scr_w = root.winfo_screenwidth()
    scr_h = root.winfo_screenheight()
    req_w = root.winfo_reqwidth()
    req_h = root.winfo_reqheight()
    width = min(max(860, req_w + 12), max(820, scr_w - 60))
    height = min(max(420, req_h + 8), max(420, scr_h - 80))
    root.minsize(min(width, max(780, req_w)), min(height, max(400, req_h)))
    x = max(0, (scr_w - width) // 2)
    y = max(0, (scr_h - height) // 2 - 20)
    root.geometry(f"{width}x{height}+{x}+{y}")

    root.mainloop()
