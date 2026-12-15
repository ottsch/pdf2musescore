#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""pdf2mscz — linux cli wrapper around pdf2musescore's conversion pipeline.

Upstream (tomermayost/pdf2musescore) ships a windows gui and no conversion
cli. The pipeline itself is cross-platform python, so this wrapper drives
``options.ConversionOptions`` + ``pipeline.Pipeline`` directly. Stdlib only;
all heavy dependencies are upstream's own.

Examples:
    pdf2mscz score.pdf
    pdf2mscz score.pdf -o out.musicxml --pages 2-3,5 --transpose 2
    pdf2mscz part1.pdf part2.pdf -o converted/
    pdf2mscz part1.pdf part2.pdf --combine -o whole.musicxml
    pdf2mscz conductor.pdf --full-score --format mscz --musescore-path /usr/bin/mscore
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

WRAPPER_VERSION = "1.0.2"
SUPPORTED_INPUT_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
FORMATS = ("musicxml", "mscz")
# linux musescore binary names upstream's auto-detection doesn't know about
MUSESCORE_CANDIDATES = ("mscore", "musescore", "musescore4", "MuseScore4", "mscore4")
_PAGE_SPEC_RE = re.compile(r"^\s*(all|\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*)\s*$", re.IGNORECASE)


def disable_onnx_telemetry() -> None:
    """onnxruntime (microsoft) ships usage telemetry to
    mobile.events.data.microsoft.com in some builds. conversion is local;
    opt out before anything imports the pipeline. best-effort: older
    onnxruntime without the toggle just proceeds."""
    # env var first: it propagates to any subprocess the pipeline spawns,
    # which a disable_telemetry_events() call in this process would not.
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
    try:
        import onnxruntime

        onnxruntime.disable_telemetry_events()
    except Exception:
        pass


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


class CliError(Exception):
    """User-facing error; message is printed verbatim, exit code 2."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pdf2mscz",
        description=(
            "Convert sheet-music PDFs/images to MusicXML or MuseScore (.mscz) "
            "locally, via pdf2musescore's pipeline (homr OMR). No upload, no gui."
        ),
        epilog=(
            "First run downloads AI models (~180 MB) into ~/.cache/pdf2musescore/models. "
            "Environment: PDF2MSCZ_MUSESCORE_PATH, PDF2MSCZ_MODELS_DIR, PDF2MSCZ_WORK_DIR, "
            "PDF2MSCZ_LOG_DIR override the defaults."
        ),
    )
    p.add_argument("inputs", nargs="*", type=Path, metavar="INPUT",
                   help="sheet-music PDF or image (.png/.jpg/.webp/.bmp/.tif); several = batch")
    p.add_argument("-o", "--output", type=Path, metavar="PATH",
                   help="output file (single input / --combine) or directory (batch). "
                        "Default: next to the input, or the current directory for batch")
    p.add_argument("--format", choices=FORMATS, default=None,
                   help="output format (default: inferred from -o suffix, else musicxml). "
                        "mscz needs a musescore binary; musicxml doesn't")
    p.add_argument("--pages", metavar="SPEC",
                   help='pages to convert, e.g. "2-3,5" or "all" (default: all). '
                        "Not supported with --combine (upstream limitation)")
    p.add_argument("--preset", choices=("clean", "faded", "photo"), default="clean",
                   help="scan preset: clean PDF (default), faded photocopy, phone photo")
    p.add_argument("--dpi", type=int, default=None, metavar="N",
                   help="render dpi, 100-600 (default: 400, or 500 with --full-score; "
                        "200 is much faster for drafts)")
    p.add_argument("--transpose", type=int, default=0, metavar="SEMITONES",
                   help="transpose notes and key signature, -24..+24 (e.g. +2 for B-flat instruments)")
    p.add_argument("--clef", choices=("auto", "treble", "bass", "alto", "tenor"), default="auto",
                   help="force a clef instead of the printed one (default: auto)")
    p.add_argument("--instrument", default="auto", metavar="NAME",
                   help='instrument name/playback sound, e.g. Piano, Cello, "Tenor Sax" (default: auto)')
    p.add_argument("--full-score", action="store_true",
                   help="conductor/full-score mode for multi-staff orchestral scores (single input only)")
    p.add_argument("--combine", action="store_true",
                   help="batch: chain all inputs into one combined part instead of separate files")
    p.add_argument("--keep-line-breaks", action="store_true",
                   help="keep the PDF's system/page breaks instead of letting musescore reflow")
    p.add_argument("--musescore-path", type=Path, default=None, metavar="PATH",
                   help="musescore binary for --format mscz "
                        "(default: $PDF2MSCZ_MUSESCORE_PATH, then mscore/musescore on PATH)")
    p.add_argument("--download-models", action="store_true",
                   help="download/verify the AI models (~180 MB) and exit")
    p.add_argument("-q", "--quiet", action="store_true", help="suppress progress on stderr")
    p.add_argument("--version", action="store_true", help="print wrapper and upstream versions and exit")
    return p


def upstream_version() -> str:
    try:
        from pdf2musescore import __version__

        return str(__version__)
    except Exception:
        return "not installed"


def validate_inputs(inputs: list[Path]) -> None:
    if not inputs:
        raise CliError("no input files given (see --help)")
    for path in inputs:
        if not path.is_file():
            raise CliError(f"input not found: {path}")
        if path.suffix.lower() not in SUPPORTED_INPUT_EXTS:
            raise CliError(
                f"unsupported input type '{path.suffix}' for {path.name}; "
                f"expected one of {', '.join(sorted(SUPPORTED_INPUT_EXTS))}"
            )


def validate_pages_spec(spec: str | None) -> None:
    if spec is None:
        return
    if not _PAGE_SPEC_RE.match(spec):
        raise CliError(f'invalid --pages spec {spec!r}; use e.g. "2-3,5" or "all"')
    for token in spec.split(","):
        token = token.strip()
        if "-" in token:
            start, _, end = token.partition("-")
            if int(end) < int(start) or int(start) < 1:
                raise CliError(f"invalid --pages range {token!r}; pages start at 1 and run forwards")


def resolve_format(args: argparse.Namespace) -> str:
    """--format wins; else infer from -o suffix (file outputs only); else musicxml."""
    if args.format:
        fmt = args.format
    elif args.output and args.output.suffix.lower() in (".musicxml", ".mscz"):
        fmt = args.output.suffix.lower().lstrip(".")
    else:
        fmt = "musicxml"
    if (
        args.output
        and args.output.suffix.lower() in (".musicxml", ".mscz")
        and args.output.suffix.lower() != f".{fmt}"
        and (len(args.inputs) == 1 or args.combine)
    ):
        raise CliError(
            f"--format {fmt} conflicts with output suffix '{args.output.suffix}'; "
            "drop one of them"
        )
    return fmt


def resolve_musescore(args: argparse.Namespace) -> Path | None:
    """--musescore-path > $PDF2MSCZ_MUSESCORE_PATH > linux binary names on PATH."""
    explicit = args.musescore_path or (
        Path(os.environ["PDF2MSCZ_MUSESCORE_PATH"])
        if os.environ.get("PDF2MSCZ_MUSESCORE_PATH")
        else None
    )
    if explicit is not None:
        found = explicit if explicit.is_file() else shutil.which(str(explicit))
        if not found:
            raise CliError(f"musescore binary not found: {explicit}")
        return Path(found)
    for name in MUSESCORE_CANDIDATES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def load_linux_config(musescore: Path | None):
    """Upstream config, with windows-shaped defaults replaced by xdg cache dirs.

    Only fields still at their upstream default (relative ./tmp/...) are
    replaced, so config.toml and PDF2MSCZ_* env vars keep winning.
    """
    from dataclasses import replace

    from pdf2musescore.config import load_config

    config = load_config()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pdf2musescore"
    updates = {}
    for field_name in ("models_dir", "work_dir", "log_dir"):
        current = Path(getattr(config, field_name))
        if not current.is_absolute():  # upstream dev default: tmp/<name> under cwd
            updates[field_name] = cache / field_name.removesuffix("_dir")
    if musescore is not None:
        updates["musescore_path"] = musescore
    if updates:
        config = replace(config, **updates)
    for field_name in ("models_dir", "work_dir", "log_dir"):
        Path(getattr(config, field_name)).mkdir(parents=True, exist_ok=True)
    return config


def make_options(args: argparse.Namespace):
    from pdf2musescore.options import ConversionOptions, get_scan_preset

    preset = get_scan_preset(args.preset)
    dpi = args.dpi if args.dpi is not None else (500 if args.full_score else preset.render_dpi)
    return ConversionOptions(
        render_dpi=dpi,
        preprocess_mode=preset.preprocess_mode,
        deskew=preset.deskew,
        segnet_step_size=preset.segnet_step_size,
        min_notehead_size=preset.min_notehead_size,
        transpose_semitones=args.transpose,
        clef_override=args.clef,
        instrument_name=args.instrument,
        keep_line_breaks=args.keep_line_breaks,
        full_score=args.full_score,
    )


class Progress:
    def __init__(self, quiet: bool) -> None:
        self.quiet = quiet
        self._last: tuple[int, str] | None = None

    def __call__(self, pct: int, msg: str) -> None:
        if self.quiet or (pct, msg) == self._last:
            return
        self._last = (pct, msg)
        eprint(f"[{pct:3d}%] {msg}")


def note_model_download(config, quiet: bool) -> None:
    """Warn before the pipeline silently pulls ~180 MB on first run."""
    if quiet:
        return
    try:
        from pdf2musescore.model_store import ModelManager

        if not ModelManager(Path(config.models_dir)).status().ready:
            eprint(
                f"note: first run — downloading AI models (~180 MB) to {config.models_dir}"
            )
    except Exception:
        pass  # the pipeline will surface any real model problem itself


def download_models(config, quiet: bool) -> int:
    from pdf2musescore.model_store import ModelManager

    manager = ModelManager(Path(config.models_dir))
    if manager.status().ready:
        eprint(f"models already present and verified in {config.models_dir}")
        return 0
    eprint(f"downloading AI models (~180 MB) to {config.models_dir} ...")
    last_bucket = [-1]

    def report(done: int, total: int) -> None:
        if quiet:
            return
        bucket = min(100, int(100 * done / max(total, 1))) // 10
        if bucket != last_bucket[0]:
            last_bucket[0] = bucket
            eprint(f"  {done / 1e6:.0f} / ~{max(total, 1) / 1e6:.0f} MB")

    manager.ensure(progress=report)
    eprint("models ready")
    return 0


def single_output(args: argparse.Namespace, fmt: str) -> Path:
    source = args.inputs[0]
    if args.output is None:
        return source.with_suffix(f".{fmt}")
    if args.output.is_dir() or str(args.output).endswith("/"):
        return args.output / f"{source.stem}.{fmt}"
    return args.output


def run(args: argparse.Namespace) -> int:
    fmt = resolve_format(args)
    validate_pages_spec(args.pages)
    if args.full_score and len(args.inputs) > 1:
        raise CliError("--full-score is single-input only (upstream batch is single-part mode)")
    if args.combine and args.pages:
        raise CliError(
            "--pages cannot be combined with --combine (upstream batch has no page spec); "
            "convert separately, or drop --pages"
        )
    validate_inputs(args.inputs)

    musescore = resolve_musescore(args) if fmt == "mscz" else None
    if fmt == "mscz" and musescore is None:
        raise CliError(
            "no musescore binary found, which --format mscz needs. "
            "Install musescore, point --musescore-path at it, or use --format musicxml "
            "(opens in musescore just fine)."
        )

    try:
        config = load_linux_config(musescore)
        options = make_options(args)
    except ValueError as exc:  # ConfigError / OptionsError
        raise CliError(str(exc)) from exc

    if args.download_models:
        return download_models(config, args.quiet)

    from pdf2musescore.pipeline import Pipeline

    note_model_download(config, args.quiet)
    pipe = Pipeline(config, progress=Progress(args.quiet))

    if len(args.inputs) == 1 and not args.combine:
        out = single_output(args, fmt)
        out.parent.mkdir(parents=True, exist_ok=True)
        result = pipe.convert(args.inputs[0], out, pages_spec=args.pages, options=options)
        print(result)
        return 0

    if args.combine:
        combined = args.output or Path(f"combined.{fmt}")
        if combined.is_dir():
            combined = combined / f"combined.{fmt}"
        combined.parent.mkdir(parents=True, exist_ok=True)
        result = pipe.convert_batch(
            args.inputs,
            combine_into_one=True,
            combined_output=combined,
            options=options,
            item_callback=_item_callback(args.quiet),
        )
    elif args.pages:
        # convert_batch has no pages_spec; loop convert() so --pages works per file
        return _batch_with_pages(pipe, args, fmt, options)
    else:
        out_dir = args.output or Path.cwd()
        out_dir.mkdir(parents=True, exist_ok=True)
        result = pipe.convert_batch(
            args.inputs,
            output_dir=out_dir,
            output_format=f".{fmt}",
            combine_into_one=False,
            options=options,
            item_callback=_item_callback(args.quiet),
        )

    for item in result.items:
        if item.status == "done" and item.output is not None:
            print(item.output)
        else:
            detail = item.error.user_message if item.error else item.status
            eprint(f"failed: {item.source}: {detail}")
    if result.combined_output is not None and not result.failed:
        print(result.combined_output)
    done, total = len(result.succeeded), result.total
    if not args.quiet:
        eprint(f"batch: {done}/{total} converted")
    return 0 if done == total else 1


def _item_callback(quiet: bool):
    def callback(index: int, source: Path, status: str, output, error) -> None:
        if quiet:
            return
        if status == "converting":
            eprint(f"--- {source.name}")
        elif status == "failed":
            eprint(f"failed: {source.name}: {error}")

    return callback


def _batch_with_pages(pipe, args: argparse.Namespace, fmt: str, options) -> int:
    from pdf2musescore.pipeline import ConversionError

    out_dir = args.output or Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    for source in args.inputs:
        out = out_dir / f"{source.stem}.{fmt}"
        try:
            print(pipe.convert(source, out, pages_spec=args.pages, options=options))
        except ConversionError as exc:
            failures += 1
            eprint(f"failed: {source}: {exc.user_message}")
    if not args.quiet:
        eprint(f"batch: {len(args.inputs) - failures}/{len(args.inputs)} converted")
    return 0 if failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    disable_onnx_telemetry()
    args = build_parser().parse_args(argv)
    if args.version:
        print(f"pdf2mscz {WRAPPER_VERSION} (pdf2musescore {upstream_version()})")
        return 0
    if args.download_models and not args.inputs:
        try:
            config = load_linux_config(None)
            return download_models(config, args.quiet)
        except Exception as exc:
            eprint(f"error: model download failed: {exc}")
            return 1
    try:
        return run(args)
    except CliError as exc:
        eprint(f"error: {exc}")
        return exc.code
    except KeyboardInterrupt:
        eprint("interrupted")
        return 130
    except Exception as exc:  # ConversionError, ToolNotFoundError, OmrError, ...
        user_message = getattr(exc, "user_message", None)
        if user_message:
            stage = getattr(exc, "stage", "")
            eprint(f"error: {user_message}" + (f" (stage: {stage})" if stage else ""))
            detail = getattr(exc, "detail", "")
            if detail and detail != user_message:
                eprint(f"  {detail}")
            staged = getattr(exc, "staged_musicxml", None)
            if staged:
                eprint(f"  musicxml was still produced: {staged}")
        elif exc.__class__.__name__ == "ToolNotFoundError":
            eprint(f"error: {exc}")
            eprint("  hint: use --format musicxml, or --musescore-path /path/to/mscore")
        else:
            eprint(f"error: {exc.__class__.__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
