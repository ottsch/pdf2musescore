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
    pdf2mscz hymn.pdf --grand-staff       # satb/grand-staff page, see --help
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

WRAPPER_VERSION = "1.1.0"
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
            "PDF2MSCZ_LOG_DIR override the defaults. "
            "--grand-staff post-processes satb/grand-staff pages, whose staves "
            "upstream concatenates sequentially, into one two-staff part."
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
    p.add_argument("--grand-staff", action="store_true",
                   help="satb/grand-staff pages: upstream concatenates the staves "
                        "sequentially (treble system, then bass system, ...); merge the "
                        "alternating clef blocks back into one two-staff part. "
                        "MusicXML only, not with --full-score. If the output doesn't "
                        "match the alternating pattern it is left untouched and the "
                        "exit code is 1")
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



class GrandStaffError(ValueError):
    """--grand-staff structure mismatch; output is left untouched."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(elem, name: str) -> list:
    return [c for c in elem if _local(c.tag) == name]


def _child(elem, name: str):
    for c in elem:
        if _local(c.tag) == name:
            return c
    return None


def _text(elem, name: str) -> str | None:
    c = _child(elem, name)
    return c.text.strip() if c is not None and c.text else None


def _voice_durations(measure) -> dict[str, int]:
    """Duration sum per voice; chord/grace notes don't advance time."""
    sums: dict[str, int] = {}
    for note in _children(measure, "note"):
        if _child(note, "chord") is not None or _child(note, "grace") is not None:
            continue
        dur = _text(note, "duration")
        if dur is None:
            raise GrandStaffError("note without duration; cannot verify measure timing")
        voice = _text(note, "voice") or "1"
        sums[voice] = sums.get(voice, 0) + int(dur)
    return sums


def _cursor_end(measure) -> int:
    """Where the musicxml cursor ends up after this measure's content."""
    pos = 0
    for elem in measure:
        name = _local(elem.tag)
        if name == "note":
            if _child(elem, "chord") is None and _child(elem, "grace") is None:
                pos += int(_text(elem, "duration") or 0)
        elif name == "backup":
            pos -= int(_text(elem, "duration") or 0)
        elif name == "forward":
            pos += int(_text(elem, "duration") or 0)
    return pos


def merge_grand_staff_file(path: Path) -> dict:
    """Merge sequentially-concatenated grand-staff blocks in a musicxml file.

    Upstream default mode reads a grand-staff page staff by staff, producing
    one part whose measures alternate treble block / bass block with clef
    flips. This pairs consecutive blocks into systems and rewrites the part
    as two staves (treble voices on staff 1, bass voices renumbered onto
    staff 2). A trailing unpaired block (e.g. a single-staff piece sharing
    the page) is appended as continuation measures of the same part, so it
    still plays after the grand staff instead of simultaneously with it,
    which a second part would do.

    Raises GrandStaffError, leaving the file untouched, if the structure
    doesn't match: not a single part, blocks not alternating G/F clefs,
    paired blocks with different measure counts, paired measures with
    different durations, inconsistent divisions, or already multi-staff.
    The merged result is validated (note count, per-voice duration sums)
    before the file is replaced atomically.
    """
    import copy
    import xml.etree.ElementTree as ET

    tree = ET.parse(path)
    root = tree.getroot()
    ns = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
    if ns:
        ET.register_namespace("", ns)

    def qn(name: str) -> str:
        return f"{{{ns}}}{name}" if ns else name

    def make(name: str, text: str | None = None, **attrib):
        elem = ET.Element(qn(name), attrib)
        if text is not None:
            elem.text = text
        return elem

    if _local(root.tag) != "score-partwise":
        raise GrandStaffError(f"expected score-partwise musicxml, got {_local(root.tag)}")
    parts = _children(root, "part")
    if len(parts) != 1:
        raise GrandStaffError(f"expected a single part, found {len(parts)}")
    part = parts[0]
    measures = _children(part, "measure")
    if not measures:
        raise GrandStaffError("part has no measures")
    notes_before = len([n for m in measures for n in _children(m, "note")])

    # upstream sometimes aligns a clean grand-staff page itself; that's the
    # desired end state, so it's a successful no-op, not a mismatch
    first_staves = None
    for attrs in _children(measures[0], "attributes"):
        first_staves = _text(attrs, "staves") or first_staves
    staffs_used = {_text(n, "staff") for m in measures for n in _children(m, "note")}
    if first_staves is not None and int(first_staves) >= 2 and {"1", "2"} <= staffs_used:
        return {"already": True, "systems": 0, "measures": len(measures),
                "trailing_measures": 0, "notes": notes_before}

    # split into clef blocks; a block starts where the clef sign changes
    blocks: list[tuple[str, list]] = []
    divisions: str | None = None
    for measure in measures:
        for attrs in _children(measure, "attributes"):
            div = _text(attrs, "divisions")
            if div is not None:
                if divisions is None:
                    divisions = div
                elif div != divisions:
                    raise GrandStaffError("divisions change mid-score; refusing to merge")
            staves = _text(attrs, "staves")
            if staves is not None and staves != "1":
                raise GrandStaffError("already multi-staff; nothing to merge")
        for note in _children(measure, "note"):
            staff = _text(note, "staff")
            if staff is not None and staff != "1":
                raise GrandStaffError("notes already on multiple staves; nothing to merge")
        clefs = [c for a in _children(measure, "attributes") for c in _children(a, "clef")]
        sign = _text(clefs[0], "sign") if clefs else None
        if sign is not None and (not blocks or sign != blocks[-1][0]):
            blocks.append((sign, [measure]))
        elif blocks:
            blocks[-1][1].append(measure)
        else:
            raise GrandStaffError("first measure has no clef; cannot identify staff blocks")
    signs = [sign for sign, _ in blocks]
    if len(blocks) < 2 or signs != ["G" if i % 2 == 0 else "F" for i in range(len(blocks))]:
        raise GrandStaffError(
            f"clef blocks don't alternate treble/bass (found {'/'.join(signs) or 'none'}); "
            "not a concatenated grand staff"
        )
    pairs = [(blocks[i][1], blocks[i + 1][1]) for i in range(0, len(blocks) - 1, 2)]
    trailing = blocks[-1][1] if len(blocks) % 2 else []
    for treble, bass in pairs:
        if len(treble) != len(bass):
            raise GrandStaffError(
                f"paired treble/bass blocks have {len(treble)} vs {len(bass)} measures; "
                "cannot align systems"
            )

    treble_voices = {
        int(_text(n, "voice") or 1)
        for treble, _ in pairs for m in treble for n in _children(m, "note")
    }
    voice_offset = max(treble_voices, default=1)

    note_order = ["chord", "pitch", "rest", "duration", "tie", "voice", "type",
                  "dot", "accidental", "time-modification", "stem", "notehead",
                  "staff", "beam", "notations", "lyric"]

    def retarget(content, staff_no: int, offset: int) -> list:
        """Deep-copy measure content onto a staff, renumbering voices."""
        out = []
        for elem in content:
            elem = copy.deepcopy(elem)
            name = _local(elem.tag)
            if name == "note":
                voice = _child(elem, "voice")
                if voice is None:
                    voice = make("voice")
                    elem.insert(min(4, len(elem)), voice)
                voice.text = str(int(voice.text or 1) + offset)
                staff = _child(elem, "staff")
                if staff is None:
                    staff = make("staff")
                    idx = next(
                        (i for i, c in enumerate(elem)
                         if note_order.index(_local(c.tag)) > note_order.index("staff")
                         ) if _local(c.tag) in note_order else len(elem),
                        len(elem),
                    )
                    elem.insert(idx, staff)
                staff.text = str(staff_no)
            elif name == "direction":
                staff = _child(elem, "staff")
                if staff is None:
                    staff = make("staff")
                    sound = _child(elem, "sound")
                    elem.insert(list(elem).index(sound) if sound is not None else len(elem), staff)
                staff.text = str(staff_no)
            out.append(elem)
        return out

    def content_of(measure) -> list:
        return [c for c in measure
                if _local(c.tag) not in ("attributes", "print", "barline")]

    def key_time(measure) -> dict[str, object]:
        found = {}
        for attrs in _children(measure, "attributes"):
            for name in ("key", "time"):
                elem = _child(attrs, name)
                if elem is not None:
                    found[name] = elem
        return found

    def clef_of(block) -> object:
        for attrs in _children(block[0], "attributes"):
            clef = _child(attrs, "clef")
            if clef is not None:
                return copy.deepcopy(clef)
        raise GrandStaffError("staff block without a clef")  # unreachable: blocks start with one

    merged: list = []
    expected: list[dict[str, int]] = []  # per-measure voice sums after merging
    for pair_index, (treble, bass) in enumerate(pairs):
        for sys_index, (t_meas, b_meas) in enumerate(zip(treble, bass)):
            t_sums, b_sums = _voice_durations(t_meas), _voice_durations(b_meas)
            t_dur = max(t_sums.values(), default=0)
            b_dur = max(b_sums.values(), default=0)
            if t_dur != b_dur:
                raise GrandStaffError(
                    f"paired measures differ in duration ({t_dur} vs {b_dur} divisions); "
                    "cannot align staves"
                )
            measure = make("measure", number=str(len(merged) + 1))
            if t_meas.get("implicit") or b_meas.get("implicit"):
                measure.set("implicit", "yes")
            # system break marker sits on the bass block in concatenated output
            print_elem = _child(b_meas, "print")
            if print_elem is None:
                print_elem = _child(t_meas, "print")
            if print_elem is not None and merged:
                measure.append(copy.deepcopy(print_elem))
            t_kt, b_kt = key_time(t_meas), key_time(b_meas)
            for name in ("key", "time"):
                if name in t_kt and name in b_kt and (
                    ET.tostring(t_kt[name]) != ET.tostring(b_kt[name])
                ):
                    raise GrandStaffError(f"paired measures disagree on {name} signature")
            attrs = make("attributes")
            if not merged:
                if divisions is not None:
                    attrs.append(make("divisions", divisions))
                for name in ("key", "time"):
                    src = t_kt.get(name)
                    if src is None:
                        src = b_kt.get(name)
                    if src is not None:
                        attrs.append(copy.deepcopy(src))
                attrs.append(make("staves", "2"))
                for number, block in ((1, treble), (2, bass)):
                    clef = clef_of(block)
                    clef.set("number", str(number))
                    attrs.append(clef)
            else:
                for name in ("key", "time"):
                    src = t_kt.get(name)
                    if src is None:
                        src = b_kt.get(name)
                    if src is not None:
                        attrs.append(copy.deepcopy(src))
            if len(attrs):
                measure.append(attrs)
            for src in (t_meas, b_meas):
                for barline in _children(src, "barline"):
                    if barline.get("location") == "left":
                        measure.append(copy.deepcopy(barline))
                        break
            measure.extend(retarget(content_of(t_meas), 1, 0))
            cursor = _cursor_end(t_meas)
            if cursor > 0:
                backup = make("backup")
                backup.append(make("duration", str(cursor)))
                measure.append(backup)
            measure.extend(retarget(content_of(b_meas), 2, voice_offset))
            right = [bl for src in (t_meas, b_meas) for bl in _children(src, "barline")
                     if bl.get("location") != "left"]
            if right:
                chosen = next((bl for bl in right if _child(bl, "repeat") is not None),
                              right[-1])
                measure.append(copy.deepcopy(chosen))
            merged.append(measure)
            sums = dict(t_sums)
            sums.update({str(int(v) + voice_offset): d for v, d in b_sums.items()})
            expected.append(sums)

    for src in trailing:
        measure = make("measure", number=str(len(merged) + 1))
        if src.get("implicit"):
            measure.set("implicit", "yes")
        print_elem = _child(src, "print")
        if print_elem is not None:
            measure.append(copy.deepcopy(print_elem))
        kt = key_time(src)
        if kt:
            attrs = make("attributes")
            for name in ("key", "time"):
                if name in kt:
                    attrs.append(copy.deepcopy(kt[name]))
            measure.append(attrs)
        measure.extend(retarget(content_of(src), 1, 0))
        for barline in _children(src, "barline"):
            measure.append(copy.deepcopy(barline))
        merged.append(measure)
        expected.append(_voice_durations(src))

    # validate before touching the file
    notes_after = len([n for m in merged for n in _children(m, "note")])
    if notes_after != notes_before:
        raise GrandStaffError(f"note count changed ({notes_before} -> {notes_after}); aborting")
    for measure, sums in zip(merged, expected):
        if _voice_durations(measure) != sums:
            raise GrandStaffError("voice durations changed during merge; aborting")

    for old in measures:
        part.remove(old)
    part.extend(merged)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tree.write(tmp, encoding="utf-8", xml_declaration=True)
    tmp.replace(path)
    return {
        "systems": len(pairs),
        "measures": len(merged),
        "trailing_measures": len(trailing),
        "notes": notes_after,
    }


def apply_grand_staff(path: Path, quiet: bool) -> bool:
    """Post-process one output file; warn and keep the original on mismatch."""
    try:
        stats = merge_grand_staff_file(path)
    except Exception as exc:  # GrandStaffError, xml parse errors, ...
        eprint(f"warning: --grand-staff not applied to {path.name}: {exc}")
        eprint("  original (unmerged) file left untouched")
        return False
    if stats.get("already"):
        if not quiet:
            eprint("grand-staff: output is already a two-staff part; nothing to merge")
        return True
    if not quiet:
        extra = (f", {stats['trailing_measures']} trailing measure(s) appended"
                 if stats["trailing_measures"] else "")
        eprint(f"grand-staff: merged {stats['systems']} system(s) into "
               f"{stats['measures']} two-staff measures{extra}")
    return True


def run(args: argparse.Namespace) -> int:
    fmt = resolve_format(args)
    validate_pages_spec(args.pages)
    if args.grand_staff and args.full_score:
        raise CliError("--grand-staff and --full-score are alternative multi-staff modes; pick one")
    if args.full_score and len(args.inputs) > 1:
        raise CliError("--full-score is single-input only (upstream batch is single-part mode)")
    if args.combine and args.pages:
        raise CliError(
            "--pages cannot be combined with --combine (upstream batch has no page spec); "
            "convert separately, or drop --pages"
        )
    validate_inputs(args.inputs)

    if args.grand_staff and fmt == "mscz":
        raise CliError(
            "--grand-staff post-processes musicxml; use --format musicxml "
            "(musescore opens it and can save .mscz from there)"
        )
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
        if args.grand_staff and not apply_grand_staff(Path(result), args.quiet):
            return 1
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

    merge_failures = 0
    for item in result.items:
        if item.status == "done" and item.output is not None:
            print(item.output)
            if args.grand_staff and not args.combine and not apply_grand_staff(
                Path(item.output), args.quiet
            ):
                merge_failures += 1
        else:
            detail = item.error.user_message if item.error else item.status
            eprint(f"failed: {item.source}: {detail}")
    if result.combined_output is not None and not result.failed:
        print(result.combined_output)
        if args.grand_staff and not apply_grand_staff(
            Path(result.combined_output), args.quiet
        ):
            merge_failures += 1
    done, total = len(result.succeeded), result.total
    if not args.quiet:
        eprint(f"batch: {done}/{total} converted")
    return 0 if done == total and not merge_failures else 1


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
            result = pipe.convert(source, out, pages_spec=args.pages, options=options)
            print(result)
            if args.grand_staff and not apply_grand_staff(Path(result), args.quiet):
                failures += 1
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
