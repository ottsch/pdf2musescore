"""Conversion pipeline: PDF -> homr AI -> combined MusicXML -> (optional) MuseScore .mscz."""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

from .config import AppConfig, ascii_safe_base_dir
from .deps import MUSESCORE, InstallError, ToolNotFoundError, ensure_tool
from .diagnostics import check_low_memory_warning, memory_snapshot
from .engines.base import OmrEngine, OmrError
from .engines.homr_engine import CancelledError, HomrEngine, is_image_file, is_supported_input
from .exporters.musescore import ExportError, MuseScoreExporter
from .fullscore.align import merge_fullscore_files
from .model_store import ModelDownloadError, ModelManager
from .net_ssl import is_ssl_cert_error
from .musicxml import MergeError, merge_files
from .options import ConversionOptions, OptionsError

log = logging.getLogger(__name__)

SUPPORTED_OUTPUTS = (".mscz", ".musicxml")
ProgressFn = Callable[[int, str], None]
ConfirmFn = Callable[[str], bool]
CancelFn = Callable[[], bool]
BatchItemCallback = Callable[[int, Path, str, Optional[Path], Optional[str]], None]

_NATURAL_CHUNK_RE = re.compile(r"(\d+)")


def natural_sort_key(path: Path) -> list[int | str]:
    """Return a case-insensitive natural sort key (e.g. ``part2`` before ``part10``)."""
    return [int(part) if part.isdigit() else part for part in _NATURAL_CHUNK_RE.split(Path(path).name.lower())]


def discover_supported_files(folder: Path) -> tuple[list[Path], int]:
    """Return ``(supported_files, skipped_count)`` for direct children of ``folder``."""
    target = Path(folder)
    if not target.is_dir():
        return [], 0
    supported: list[Path] = []
    skipped = 0
    for entry in target.iterdir():
        if not entry.is_file():
            continue
        if is_supported_input(entry):
            supported.append(entry)
        else:
            skipped += 1
    supported.sort(key=natural_sort_key)
    log.info("Discovered %d supported file(s) in %s (skipped=%d)", len(supported), target, skipped)
    return supported, skipped


def resolve_unique_output_path(
    output_dir: Path,
    stem: str,
    suffix: str,
    reserved: Optional[set[str]] = None,
) -> Path:
    """Resolve a collision-free output file path inside ``output_dir``."""
    out_dir = Path(output_dir)
    clean_stem = (stem or "").strip() or "score"
    clean_suffix = (suffix or ".mscz").strip().lower()
    if not clean_suffix.startswith("."):
        clean_suffix = f".{clean_suffix}"

    seen = reserved if reserved is not None else set()
    attempt = 1
    while True:
        name = f"{clean_stem}{clean_suffix}" if attempt == 1 else f"{clean_stem} ({attempt}){clean_suffix}"
        candidate = out_dir / name
        key = str(candidate.resolve()).lower()
        if not candidate.exists() and key not in seen:
            seen.add(key)
            if attempt > 1:
                log.info("Output filename collision for %s%s -> using %s", clean_stem, clean_suffix, candidate.name)
            return candidate
        attempt += 1


@dataclass(frozen=True)
class BatchItemResult:
    """Outcome for a single queued file within a batch conversion."""

    source: Path
    output: Optional[Path] = None
    status: str = "done"  # "done" | "failed" | "cancelled"
    error: Optional[ConversionError] = None
    elapsed_sec: float = 0.0


@dataclass(frozen=True)
class BatchResult:
    """Aggregated outcome of a single-part batch or chained conversion."""

    items: tuple[BatchItemResult, ...]
    combine_into_one: bool = False
    output_dir: Optional[Path] = None
    combined_output: Optional[Path] = None
    cancelled: bool = False
    elapsed_sec: float = 0.0

    @property
    def succeeded(self) -> tuple[BatchItemResult, ...]:
        return tuple(item for item in self.items if item.status == "done")

    @property
    def failed(self) -> tuple[BatchItemResult, ...]:
        return tuple(item for item in self.items if item.status == "failed")

    @property
    def cancelled_items(self) -> tuple[BatchItemResult, ...]:
        return tuple(item for item in self.items if item.status == "cancelled")

    @property
    def total(self) -> int:
        return len(self.items)


class ConversionError(RuntimeError):
    """Error with a plain-language message suitable for end users."""

    def __init__(
        self,
        user_message: str,
        detail: str = "",
        stage: str = "",
        staged_musicxml: Optional[Path] = None,
        musescore_error: str = "",
        is_user_error: bool = False,
    ) -> None:
        super().__init__(f"{user_message} {detail}".strip())
        self.user_message = user_message
        self.detail = detail
        self.stage = stage
        self.staged_musicxml = Path(staged_musicxml) if staged_musicxml is not None else None
        self.musescore_error = musescore_error
        self.is_user_error = bool(is_user_error)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _prune_old_jobs(safe_root: Path, keep: int = 3) -> list[Path]:
    """Delete oldest ``job-*`` folders under ``safe_root`` beyond the newest ``keep``."""
    if not safe_root.is_dir() or keep < 0:
        return []
    jobs: list[tuple[float, str, Path]] = []
    for entry in safe_root.iterdir():
        if entry.is_dir() and entry.name.startswith("job-"):
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                mtime = 0.0
            jobs.append((mtime, entry.name, entry))
    if len(jobs) <= keep:
        return []
    jobs.sort(key=lambda item: (item[0], item[1]))
    to_remove = [item[2] for item in jobs[:-keep]] if keep > 0 else [item[2] for item in jobs]
    removed: list[Path] = []
    for old_dir in to_remove:
        try:
            shutil.rmtree(old_dir)
            removed.append(old_dir)
            log.info("Removed old work folder: %s", old_dir)
        except OSError as exc:
            log.warning("Could not remove old work folder %s: %s", old_dir, exc)
    return removed


_NO_MUSIC_TOKENS = (
    "no staffs found",
    "no staves found",
    "no music staves found",
    "no noteheads or clefs found",
    "produced no musicxml",
)


def _is_no_music_error(msg: str) -> bool:
    """Return True when an OMR failure message indicates no sheet music was present."""
    lowered = msg.lower()
    return any(token in lowered for token in _NO_MUSIC_TOKENS)


def _input_noun(source_path: Optional[Path]) -> str:
    """Return a user-facing noun ('PDF', 'image', or 'file') for an input path."""
    if source_path is None:
        return "file"
    path = Path(source_path)
    if path.suffix.lower() == ".pdf":
        return "PDF"
    if is_image_file(path):
        return "image"
    return "file"


def _map_conversion_error(
    exc: Exception,
    detail: str,
    stage: str,
    *,
    staged_musicxml: Optional[Path] = None,
    source_path: Optional[Path] = None,
) -> ConversionError:
    if isinstance(exc, OptionsError):
        return ConversionError(
            str(exc),
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
            is_user_error=True,
        )
    if isinstance(exc, ToolNotFoundError):
        return ConversionError(
            "MuseScore is not installed. Save as MusicXML (.musicxml) or install MuseScore 4 from musescore.org.",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
            is_user_error=True,
        )
    if isinstance(exc, InstallError):
        if getattr(exc, "cancelled", False):
            return ConversionError(
                "Installing MuseScore was cancelled. Click Convert again and approve the Windows installer prompt, install MuseScore 4 from musescore.org, or save as MusicXML (.musicxml).",
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
                is_user_error=True,
            )
        return ConversionError(
            "Installing MuseScore failed. Check your internet connection, install MuseScore 4 directly from musescore.org, or save as MusicXML (.musicxml).",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
        )
    if isinstance(exc, ModelDownloadError):
        code = getattr(exc, "errno_code", None)
        cause = exc.__cause__
        cause_errno = getattr(cause, "errno", None)
        cause_winerr = getattr(cause, "winerror", None)
        if code == errno.ENOSPC or cause_errno == errno.ENOSPC or cause_winerr == 112:
            return ConversionError(
                "Not enough free disk space to store the AI models (~200 MB required). Free up disk space and try again.",
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
                is_user_error=True,
            )
        if (
            code in (errno.EACCES, errno.EPERM)
            or isinstance(cause, PermissionError)
            or cause_errno in (errno.EACCES, errno.EPERM)
        ):
            return ConversionError(
                "Could not write AI models to the local cache folder. Check folder permissions and try again.",
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
            )
        if getattr(exc, "is_ssl_error", False) or is_ssl_cert_error(exc):
            return ConversionError(
                "A secure HTTPS connection to GitHub could not be verified (SSL certificate error). "
                "Check your Windows system clock, antivirus HTTPS scanning, or network firewall/proxy, then try again.",
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
            )
        return ConversionError(
            "The AI models could not be downloaded. Check your internet connection, firewall, or DNS settings and try again.",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
        )
    if isinstance(exc, OmrError):
        msg = str(exc)
        noun = _input_noun(source_path)
        if "page" in msg.lower() and ("range" in msg.lower() or "no pages" in msg.lower()):
            return ConversionError(
                msg,
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
                is_user_error=True,
            )
        if _is_no_music_error(msg):
            return ConversionError(
                f"No sheet music was found in this {noun}. Make sure it contains printed musical staves, or try the Faded Scan / Phone Photo preset.",
                detail,
                stage=stage,
                staged_musicxml=staged_musicxml,
                is_user_error=True,
            )
        return ConversionError(
            f"The music could not be read from this {noun}. Clear, printed scores work best.",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
        )
    if isinstance(exc, MergeError):
        return ConversionError(
            "The recognized music could not be combined into one score.",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
        )
    if isinstance(exc, ExportError):
        ms_err = getattr(exc, "musescore_detail", "") or ""
        return ConversionError(
            "MuseScore could not save the file. Try saving as MusicXML instead.",
            detail,
            stage=stage,
            staged_musicxml=staged_musicxml,
            musescore_error=ms_err,
        )
    return ConversionError(
        "Something unexpected went wrong while converting.",
        detail,
        stage=stage,
        staged_musicxml=staged_musicxml,
    )


def _default_engine_factory(
    dpi: int,
    cb: Optional[Callable[[int, int], None]],
    pages_spec: Optional[str] = None,
    is_cancelled: CancelFn = lambda: False,
    options: Optional[ConversionOptions] = None,
    staff_cb: Optional[Callable[[int, int, int, int], None]] = None,
) -> OmrEngine:
    opts = options or ConversionOptions(render_dpi=dpi)
    return HomrEngine(
        dpi=opts.render_dpi,
        pages_spec=pages_spec,
        is_cancelled=is_cancelled,
        preprocess_mode=opts.preprocess_mode,
        deskew=opts.deskew,
        segnet_step_size=opts.segnet_step_size,
        min_notehead_size=opts.min_notehead_size,
        page_callback=cb,
        full_score=opts.full_score,
        full_score_target_width=opts.full_score_target_width,
        staff_callback=staff_cb,
    )


@dataclass
class Pipeline:
    config: AppConfig
    confirm: ConfirmFn = lambda msg: False
    progress: ProgressFn = lambda pct, msg: None
    is_cancelled: CancelFn = lambda: False
    ensure: Callable[..., Path] = ensure_tool
    engine_factory: Callable[..., OmrEngine] = field(default=_default_engine_factory)
    exporter_factory: Callable[[Path], MuseScoreExporter] = MuseScoreExporter
    model_manager: Optional[ModelManager] = None
    _current_stage: str = field(default="Starting", init=False, repr=False)

    def _step(self, pct: int, msg: str) -> None:
        if self.is_cancelled():
            raise CancelledError("Conversion aborted by user.")
        self._current_stage = msg
        log.info("[%3d%%] %s", pct, msg)
        self.progress(pct, msg)

    def _ensure_preflight(self, *, need_musescore: bool) -> Optional[Path]:
        """Verify MuseScore (when needed) and ensure AI models are ready once per job/batch."""
        self._step(5, "Checking required programs...")
        musescore = (
            self.ensure(MUSESCORE, self.config.musescore_path, self.confirm)
            if need_musescore
            else None
        )
        manager = self.model_manager
        if manager is None and self.engine_factory is _default_engine_factory:
            manager = ModelManager(Path(self.config.models_dir))
        if manager is not None and not manager.status().ready:
            self._step(10, "Downloading AI models (one time, ~180 MB)...")
            if manager.is_downloading():
                self.progress(10, "Waiting for AI model download to finish...")
            manager.ensure(
                progress=lambda d, t: self.progress(
                    10 + int(5 * min(d, max(t, 1)) / max(t, 1)),
                    f"Downloading AI models (one time): {d / 1e6:.0f} of ~{max(t, 1) / 1e6:.0f} MB...",
                ),
                is_cancelled=self.is_cancelled,
            )
        return musescore

    def _build_engine(
        self,
        opts: ConversionOptions,
        page_cb: Callable[[int, int], None],
        pages_spec: Optional[str] = None,
        staff_cb: Optional[Callable[[int, int, int, int], None]] = None,
    ) -> OmrEngine:
        """Instantiate the configured OMR engine and attach local ``models_dir`` when supported."""
        if self.engine_factory is _default_engine_factory:
            if opts.full_score:
                engine = self.engine_factory(
                    opts.render_dpi, page_cb, pages_spec, self.is_cancelled, opts, staff_cb=staff_cb
                )
            else:
                engine = self.engine_factory(
                    opts.render_dpi, page_cb, pages_spec, self.is_cancelled, opts
                )
        else:
            engine = self.engine_factory(
                opts.render_dpi, page_cb, pages_spec, self.is_cancelled
            )
        if getattr(engine, "models_dir", None) is None and hasattr(engine, "models_dir"):
            engine.models_dir = Path(self.config.models_dir)
        return engine

    def _cleanup_work_dir(self, work: Path, *, failed: bool) -> None:
        if failed:
            log.warning("Kept work folder for diagnosis: %s", work)
        elif self.config.log_level == "DEBUG":
            log.debug("Keeping work dir for debugging: %s", work)
        else:
            shutil.rmtree(work, ignore_errors=True)

    def convert(self, pdf: Path, output: Path, pages_spec: Optional[str] = None,
                options: Optional[ConversionOptions] = None) -> Path:
        self._current_stage = "Validating input"
        pdf, output = Path(pdf), Path(output)
        suffix = output.suffix.lower()
        if suffix not in SUPPORTED_OUTPUTS:
            raise ConversionError(
                f"Unsupported output type '{suffix}'. Choose .mscz or .musicxml.",
                stage=self._current_stage,
                is_user_error=True,
            )
        if not pdf.is_file():
            raise ConversionError(
                "The selected file could not be found.",
                str(pdf),
                stage=self._current_stage,
                is_user_error=True,
            )
        if not is_supported_input(pdf):
            raise ConversionError(
                f"Unsupported input file '{pdf.suffix}'. Choose a PDF or sheet-music image (.png, .jpg, .webp, .bmp, .tif).",
                stage=self._current_stage,
                is_user_error=True,
            )

        opts = options or ConversionOptions(render_dpi=self.config.render_dpi)
        safe_root = ascii_safe_base_dir(Path(self.config.work_dir).resolve())
        _prune_old_jobs(safe_root, keep=3)
        work = safe_root / f"job-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
        try:
            file_size = pdf.stat().st_size
            file_hash = _sha256_file(pdf)
        except OSError:
            file_size = -1
            file_hash = "unavailable"
        log.info(
            "Converting %s (size=%d bytes, sha256=%s, pages=%r, options=%s, %s) -> %s (work dir %s)",
            pdf, file_size, file_hash, pages_spec or "all", opts, memory_snapshot(), output, work,
        )
        check_low_memory_warning(log, render_dpi=opts.render_dpi, full_score=opts.full_score)
        failed = False
        completed_xml: Optional[Path] = None
        try:
            work.mkdir(parents=True, exist_ok=True)
            output.parent.mkdir(parents=True, exist_ok=True)

            musescore = self._ensure_preflight(need_musescore=(suffix == ".mscz"))

            staged_input = work / f"input{pdf.suffix.lower()}"
            shutil.copy2(pdf, staged_input)

            self._step(15, "Reading the music with AI...")
            page_cb = lambda idx, total: self._step(
                15 + int(55 * (idx - 1) / max(total, 1)),
                f"Reading page {idx} of {total} with AI...",
            )
            staff_cb = lambda p_idx, p_tot, s_idx, s_tot: self._step(
                15 + int(55 * ((p_idx - 1) + (s_idx - 1) / max(s_tot, 1)) / max(p_tot, 1)),
                f"Reading page {p_idx} of {p_tot} (staff {s_idx}/{s_tot})...",
            )
            engine = self._build_engine(opts, page_cb, pages_spec, staff_cb=staff_cb)
            pages_xml = engine.recognize(staged_input, work / "omr")

            staged_xml = work / "score.musicxml"
            if opts.full_score:
                self._step(75, f"Aligning & combining {len(pages_xml)} full-score page(s)...")
                xml = merge_fullscore_files(pages_xml, staged_xml, title=output.stem, options=opts)
            else:
                self._step(75, f"Combining {len(pages_xml)} page(s) into one score...")
                xml = merge_files(pages_xml, staged_xml, title=output.stem, options=opts)
            completed_xml = Path(xml)

            if musescore is not None:
                self._step(85, "Saving MuseScore file...")
                staged_mscz = work / "score.mscz"
                self.exporter_factory(musescore).export(xml, staged_mscz)
                shutil.copy2(staged_mscz, output)
            else:
                shutil.copy2(xml, output)

            self._step(100, f"Done! Saved {output.name}")
            return output
        except CancelledError:
            log.info("Conversion aborted by user at stage %r", self._current_stage)
            raise
        except Exception as exc:
            failed = True
            detail = f"{type(exc).__name__}: {exc}"
            available_xml = completed_xml if (completed_xml is not None and completed_xml.is_file()) else None
            log.error("Conversion failed during stage %r: %s", self._current_stage, detail, exc_info=True)
            raise _map_conversion_error(
                exc,
                detail,
                self._current_stage,
                staged_musicxml=available_xml,
                source_path=pdf,
            ) from exc
        finally:
            self._cleanup_work_dir(work, failed=failed)

    def convert_batch(
        self,
        sources: Sequence[Path],
        *,
        output_dir: Optional[Path] = None,
        output_format: str = ".mscz",
        combine_into_one: bool = False,
        combined_output: Optional[Path] = None,
        options: Optional[ConversionOptions] = None,
        item_callback: Optional[BatchItemCallback] = None,
    ) -> BatchResult:
        """Convert multiple Single Part files either into separate files or one chained part."""
        batch_started = time.monotonic()
        self._current_stage = "Validating batch"
        source_list = [Path(s) for s in sources]
        if not source_list:
            raise ConversionError(
                "No files selected for batch conversion.",
                stage=self._current_stage,
                is_user_error=True,
            )

        opts = options or ConversionOptions(render_dpi=self.config.render_dpi)
        if opts.full_score:
            raise ConversionError(
                "Batch conversion is only available in Single Part mode.",
                stage=self._current_stage,
                is_user_error=True,
            )

        if combine_into_one:
            if combined_output is None:
                raise ConversionError(
                    "No output file was chosen for the combined part.",
                    stage=self._current_stage,
                    is_user_error=True,
                )
            out_path = Path(combined_output)
            target_suffix = out_path.suffix.lower()
            if target_suffix not in SUPPORTED_OUTPUTS:
                raise ConversionError(
                    f"Unsupported output type '{target_suffix}'. Choose .mscz or .musicxml.",
                    stage=self._current_stage,
                    is_user_error=True,
                )
            for src in source_list:
                if not src.is_file():
                    raise ConversionError(
                        f"Could not find queued file '{src.name}'.",
                        str(src),
                        stage=self._current_stage,
                        is_user_error=True,
                    )
                if not is_supported_input(src):
                    raise ConversionError(
                        f"Unsupported input file '{src.name}'. Choose a PDF or sheet-music image.",
                        str(src),
                        stage=self._current_stage,
                        is_user_error=True,
                    )
            dest_label = str(out_path)
        else:
            if output_dir is None:
                raise ConversionError(
                    "No output folder was chosen for batch conversion.",
                    stage=self._current_stage,
                    is_user_error=True,
                )
            out_dir = Path(output_dir)
            target_suffix = (output_format or ".mscz").strip().lower()
            if not target_suffix.startswith("."):
                target_suffix = f".{target_suffix}"
            if target_suffix not in SUPPORTED_OUTPUTS:
                raise ConversionError(
                    f"Unsupported output type '{target_suffix}'. Choose .mscz or .musicxml.",
                    stage=self._current_stage,
                    is_user_error=True,
                )
            dest_label = str(out_dir)

        safe_root = ascii_safe_base_dir(Path(self.config.work_dir).resolve())
        _prune_old_jobs(safe_root, keep=3)
        batch_ts = time.strftime("%Y%m%d-%H%M%S")
        log.info(
            "Starting batch conversion (%d file(s), mode=%s, format=%s, dest=%s, order=%s, options=%s, %s)",
            len(source_list),
            "combine" if combine_into_one else "separate",
            target_suffix,
            dest_label,
            [p.name for p in source_list],
            opts,
            memory_snapshot(),
        )
        check_low_memory_warning(log, render_dpi=opts.render_dpi, full_score=False)

        musescore = self._ensure_preflight(need_musescore=(target_suffix == ".mscz"))

        if combine_into_one:
            return self._convert_batch_chained(
                source_list,
                out_path=Path(combined_output),  # type: ignore[arg-type]
                musescore=musescore,
                opts=opts,
                safe_root=safe_root,
                batch_ts=batch_ts,
                batch_started=batch_started,
                item_callback=item_callback,
            )
        return self._convert_batch_separate(
            source_list,
            out_dir=Path(output_dir),  # type: ignore[arg-type]
            target_suffix=target_suffix,
            musescore=musescore,
            opts=opts,
            safe_root=safe_root,
            batch_ts=batch_ts,
            batch_started=batch_started,
            item_callback=item_callback,
        )

    def _convert_batch_separate(
        self,
        source_list: list[Path],
        *,
        out_dir: Path,
        target_suffix: str,
        musescore: Optional[Path],
        opts: ConversionOptions,
        safe_root: Path,
        batch_ts: str,
        batch_started: float,
        item_callback: Optional[BatchItemCallback],
    ) -> BatchResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        total = len(source_list)
        reserved: set[str] = set()
        results: list[BatchItemResult] = []
        cancelled = False

        for idx, src in enumerate(source_list):
            if self.is_cancelled():
                cancelled = True
                for rem_idx in range(idx, total):
                    rem_src = source_list[rem_idx]
                    results.append(BatchItemResult(source=rem_src, status="cancelled"))
                    if item_callback is not None:
                        item_callback(rem_idx, rem_src, "cancelled", None, None)
                break

            item_started = time.monotonic()
            if item_callback is not None:
                item_callback(idx, src, "converting", None, None)

            if not src.is_file() or not is_supported_input(src):
                msg = (
                    f"Could not find file '{src.name}'."
                    if not src.is_file()
                    else f"Unsupported input file '{src.name}'."
                )
                err = ConversionError(
                    msg,
                    str(src),
                    stage="Validating batch item",
                    is_user_error=True,
                )
                log.error("Batch item %d/%d (%s) invalid: %s", idx + 1, total, src, msg)
                results.append(
                    BatchItemResult(
                        source=src,
                        status="failed",
                        error=err,
                        elapsed_sec=time.monotonic() - item_started,
                    )
                )
                if item_callback is not None:
                    item_callback(idx, src, "failed", None, err.user_message)
                continue

            dst = resolve_unique_output_path(out_dir, src.stem, target_suffix, reserved=reserved)
            work = safe_root / f"job-{batch_ts}-{os.getpid()}-item{idx + 1:03d}"
            span_start = 15 + int(83 * idx / total)
            span_end = 15 + int(83 * (idx + 1) / total)
            span_len = max(1, span_end - span_start)
            prefix = f"File {idx + 1} of {total} ({src.name})"
            log.info("Batch item %d/%d: %s -> %s (work=%s)", idx + 1, total, src, dst, work)

            failed = False
            completed_xml: Optional[Path] = None
            try:
                work.mkdir(parents=True, exist_ok=True)
                self._step(span_start, f"{prefix} — Reading the music with AI...")
                staged_input = work / f"input{src.suffix.lower()}"
                shutil.copy2(src, staged_input)

                page_cb = lambda p_idx, p_tot: self._step(
                    span_start + int(span_len * 0.7 * (p_idx - 1) / max(p_tot, 1)),
                    f"{prefix} — Reading page {p_idx} of {p_tot} with AI...",
                )
                engine = self._build_engine(opts, page_cb, None)
                pages_xml = engine.recognize(staged_input, work / "omr")

                self._step(
                    span_start + int(span_len * 0.75),
                    f"{prefix} — Combining {len(pages_xml)} page(s)...",
                )
                xml = merge_files(pages_xml, work / "score.musicxml", title=dst.stem, options=opts)
                completed_xml = Path(xml)

                if musescore is not None:
                    self._step(span_start + int(span_len * 0.88), f"{prefix} — Saving MuseScore file...")
                    staged_mscz = work / "score.mscz"
                    self.exporter_factory(musescore).export(xml, staged_mscz)
                    shutil.copy2(staged_mscz, dst)
                else:
                    shutil.copy2(xml, dst)

                elapsed_item = time.monotonic() - item_started
                log.info("Batch item %d/%d succeeded in %.2fs: %s", idx + 1, total, elapsed_item, dst)
                results.append(BatchItemResult(source=src, output=dst, status="done", elapsed_sec=elapsed_item))
                if item_callback is not None:
                    item_callback(idx, src, "done", dst, None)
            except CancelledError:
                log.info("Batch conversion aborted by user during item %d/%d (%s)", idx + 1, total, src.name)
                shutil.rmtree(work, ignore_errors=True)
                cancelled = True
                for rem_idx in range(idx, total):
                    rem_src = source_list[rem_idx]
                    results.append(BatchItemResult(source=rem_src, status="cancelled"))
                    if item_callback is not None:
                        item_callback(rem_idx, rem_src, "cancelled", None, None)
                break
            except Exception as exc:
                failed = True
                detail = f"{type(exc).__name__}: {exc}"
                available_xml = completed_xml if (completed_xml is not None and completed_xml.is_file()) else None
                conv_err = _map_conversion_error(
                    exc,
                    detail,
                    self._current_stage,
                    staged_musicxml=available_xml,
                    source_path=src,
                )
                log.error("Batch item %d/%d (%s) failed: %s", idx + 1, total, src.name, detail, exc_info=True)
                results.append(
                    BatchItemResult(
                        source=src,
                        status="failed",
                        error=conv_err,
                        elapsed_sec=time.monotonic() - item_started,
                    )
                )
                if item_callback is not None:
                    item_callback(idx, src, "failed", None, conv_err.user_message)
            finally:
                if not cancelled:
                    self._cleanup_work_dir(work, failed=failed)

        total_elapsed = time.monotonic() - batch_started
        batch_result = BatchResult(
            items=tuple(results),
            combine_into_one=False,
            output_dir=out_dir,
            cancelled=cancelled,
            elapsed_sec=total_elapsed,
        )
        if not cancelled:
            self._step(100, f"Done! Converted {len(batch_result.succeeded)} of {total} part(s)")
        log.info(
            "Batch finished in %.2fs: %d succeeded, %d failed, %d cancelled (output_dir=%s)",
            total_elapsed,
            len(batch_result.succeeded),
            len(batch_result.failed),
            len(batch_result.cancelled_items),
            out_dir,
        )
        return batch_result

    def _convert_batch_chained(
        self,
        source_list: list[Path],
        *,
        out_path: Path,
        musescore: Optional[Path],
        opts: ConversionOptions,
        safe_root: Path,
        batch_ts: str,
        batch_started: float,
        item_callback: Optional[BatchItemCallback],
    ) -> BatchResult:
        total = len(source_list)
        work = safe_root / f"job-{batch_ts}-{os.getpid()}-combined"
        failed = False
        cancelled = False
        completed_xml: Optional[Path] = None
        ordered_pages_xml: list[Path] = []
        current_src: Optional[Path] = None

        try:
            work.mkdir(parents=True, exist_ok=True)
            out_path.parent.mkdir(parents=True, exist_ok=True)

            for idx, src in enumerate(source_list):
                current_src = src
                span_start = 15 + int(60 * idx / total)
                span_len = max(1, 15 + int(60 * (idx + 1) / total) - span_start)
                prefix = f"File {idx + 1} of {total} ({src.name})"
                self._step(span_start, f"{prefix} — Reading the music with AI...")
                if item_callback is not None:
                    item_callback(idx, src, "converting", None, None)

                staged_input = work / f"input_{idx + 1:03d}{src.suffix.lower()}"
                shutil.copy2(src, staged_input)

                page_cb = lambda p_idx, p_tot, s_base=span_start, s_span=span_len, pfx=prefix: self._step(
                    s_base + int(s_span * (p_idx - 1) / max(p_tot, 1)),
                    f"{pfx} — Reading page {p_idx} of {p_tot} with AI...",
                )
                engine = self._build_engine(opts, page_cb, None)
                pages_xml = sorted(Path(p) for p in engine.recognize(staged_input, work / "omr" / f"part_{idx + 1:03d}"))
                ordered_pages_xml.extend(pages_xml)
                log.info("Chained item %d/%d (%s) produced %d page(s)", idx + 1, total, src.name, len(pages_xml))
                if item_callback is not None:
                    item_callback(idx, src, "done", out_path, None)

            current_src = None
            self._step(78, f"Combining {len(ordered_pages_xml)} page(s) from {total} file(s) into one part...")
            staged_xml = work / "score.musicxml"
            xml = merge_files(
                ordered_pages_xml,
                staged_xml,
                title=out_path.stem,
                options=opts,
                sort_files=False,
            )
            completed_xml = Path(xml)

            if musescore is not None:
                self._step(88, "Saving MuseScore file...")
                staged_mscz = work / "score.mscz"
                self.exporter_factory(musescore).export(xml, staged_mscz)
                shutil.copy2(staged_mscz, out_path)
            else:
                shutil.copy2(xml, out_path)

            self._step(100, f"Done! Saved {out_path.name}")
            total_elapsed = time.monotonic() - batch_started
            log.info(
                "Chained batch succeeded in %.2fs (%d file(s), %d page(s) -> %s)",
                total_elapsed,
                total,
                len(ordered_pages_xml),
                out_path,
            )
            return BatchResult(
                items=tuple(BatchItemResult(source=s, output=out_path, status="done") for s in source_list),
                combine_into_one=True,
                output_dir=out_path.parent,
                combined_output=out_path,
                cancelled=False,
                elapsed_sec=total_elapsed,
            )
        except CancelledError:
            cancelled = True
            log.info("Chained batch aborted by user at stage %r", self._current_stage)
            raise
        except Exception as exc:
            failed = True
            detail = f"{type(exc).__name__}: {exc}"
            available_xml = completed_xml if (completed_xml is not None and completed_xml.is_file()) else None
            log.error("Chained batch failed during stage %r: %s", self._current_stage, detail, exc_info=True)
            raise _map_conversion_error(
                exc,
                detail,
                self._current_stage,
                staged_musicxml=available_xml,
                source_path=current_src,
            ) from exc
        finally:
            self._cleanup_work_dir(work, failed=failed and not cancelled)
