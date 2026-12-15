# Linux CLI

Upstream pdf2musescore ships a Windows GUI and no conversion CLI, but its
pipeline (homr OMR → MusicXML → optional MuseScore export) is
cross-platform Python. `scripts/pdf2mscz.py` is a single-file, stdlib-only
CLI wrapper around that pipeline: all dependencies are the project's own,
nothing extra to install for the wrapper itself.

## Install (Ubuntu)

```sh
git clone https://github.com/ottsch/pdf2musescore
cd pdf2musescore
python3 -m venv .venv
.venv/bin/pip install -e .
```

Needs Python 3.11+. `python3-tk` is **not** needed — that's only for the
GUI. The venv is ~420 MB (onnxruntime/opencv/homr/rapidocr wheels); the
first conversion downloads ~180 MB of models into
`~/.cache/pdf2musescore/models` (work/logs live next to it; override with
`PDF2MSCZ_MODELS_DIR` / `PDF2MSCZ_WORK_DIR` / `PDF2MSCZ_LOG_DIR`).

Optional alias:

```sh
alias pdf2mscz="$PWD/.venv/bin/python $PWD/scripts/pdf2mscz.py"
```

## Use

```sh
pdf2mscz score.pdf                              # -> score.musicxml next to it
pdf2mscz score.pdf -o out.musicxml --pages 2-3,5
pdf2mscz score.pdf --transpose 2 --clef bass    # e.g. for a B-flat instrument part
pdf2mscz scan.pdf --preset faded                # or --preset photo for camera shots
pdf2mscz part1.pdf part2.pdf -o converted/      # batch, separate outputs
pdf2mscz part1.pdf part2.pdf --combine -o whole.musicxml
pdf2mscz conductor.pdf --full-score             # multi-staff conductor scores
pdf2mscz hymn.pdf --grand-staff                 # satb / grand-staff page (see below)
pdf2mscz score.pdf --dpi 200                    # faster draft (default 400)
pdf2mscz --download-models                      # fetch models ahead of time
pdf2mscz --help                                 # everything else
```

Progress goes to stderr, output paths to stdout, so it pipes cleanly.
Exit codes: 0 ok, 1 conversion failure, 2 usage/input error, 130 interrupted.

## Grand-staff / SATB pages (`--grand-staff`)

Upstream's default mode reads a grand-staff page staff by staff and
concatenates the result: treble system 1, then bass system 1, then treble
system 2, ... as one part with clef flips. Played back, that sounds the
staves sequentially instead of together. `--full-score` doesn't fix this
either — it stacks every staff on the page as a simultaneous part.

`--grand-staff` post-processes the MusicXML after conversion: it detects
the alternating treble/bass clef blocks, pairs them into systems, and
rewrites the part as a proper two-staff part (treble voices on staff 1,
bass voices renumbered onto staff 2), preserving durations, ties, slurs,
fermatas and repeats. A trailing unpaired block — e.g. a single-staff
piece sharing the page — is appended as continuation measures of the same
part, so it still plays after the grand staff.

Caveats:

- Opt-in and MusicXML-only (not with `--full-score` or `--format mscz`;
  open the MusicXML in MuseScore and save `.mscz` from there).
- On a clean page upstream sometimes aligns the grand staff itself; then
  `--grand-staff` detects the two-staff part and does nothing (exit 0).
- It only merges when the structure matches exactly: one part, clef blocks
  alternating treble/bass, paired blocks with equal measure counts, paired
  measures with equal durations. Otherwise it warns, leaves the converted
  file untouched, and exits 1 — e.g. a single-staff part with a mid-piece
  clef change is refused, not mangled.
- Note-level OMR errors are unchanged; this only fixes staff alignment.
  Lyrics OCR'd as text directions are preserved as-is.

## MuseScore / .mscz

Default output is MusicXML, which MuseScore opens directly — usually the
better workflow. `--format mscz` additionally needs a MuseScore binary.
Upstream auto-detection only knows `MuseScore4.exe`; the wrapper also
checks `mscore`, `musescore`, `musescore4` on PATH. Otherwise:

```sh
pdf2mscz score.pdf --format mscz --musescore-path /usr/bin/mscore
# or: export PDF2MSCZ_MUSESCORE_PATH=/usr/bin/mscore
```

Flatpak MuseScore won't be found automatically (no plain binary path);
use MusicXML, or point `--musescore-path` at a small wrapper script that
execs the flatpak.

## Notes / limits

- `--pages` works for single files and separate batch outputs, not with
  `--combine` (upstream batch API has no page spec).
- `--full-score` is single-input only.
- `--grand-staff` needs the alternating-block structure described above;
  anything else is left unmerged with a warning and exit code 1.
- Conversion is CPU-bound: ~90 s/page at 200 dpi on a shared 4-CPU VM,
  slower at the 400 dpi default. Expect better on a real machine.
- Tested against v0.7.3 (commit 4f1ab24): Bach cello suite fixture,
  page 1, 200 dpi, transpose +2, bass clef → valid MusicXML.

## Privacy note

ONNX Runtime (Microsoft), which homr runs on, ships usage telemetry to
`mobile.events.data.microsoft.com` in some builds. The wrapper calls
`ORT_DISABLE_TELEMETRY=1` (propagates to pipeline subprocesses) and calls
`onnxruntime.disable_telemetry_events()` before importing the pipeline, so
conversion stays local. The only network traffic is the first-run model
download.
