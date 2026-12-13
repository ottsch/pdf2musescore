# Architecture & Developer Guide

This document describes the internal architecture, conversion pipelines, module boundaries, privacy/security model, and build/release automation of **PDF to MuseScore** (`pdf2musescore`).

---

## 1. Design Principles

1. **100% Local AI Inference:** All PDF rendering (`pypdfium2`), image preprocessing (`OpenCV` / `Pillow`), optical music recognition (`homr` ONNX Runtime), text recognition (`RapidOCR`), MusicXML post-processing, and `.mscz` export (`MuseScore 4` CLI) run strictly offline on the user's CPU.
2. **Deterministic Musical Post-Processing:** Raw OMR output is systematically sanitized and reconciled (slurs, chorded 3:2 tuplets, orphan grace notes, dynamics collisions, multi-voice durations, repeat/volta synchronization, key-signature consensus, keyless Timpani/percussion rules, bowed-string `pizz.`/`arco` playback, and tempo state tracking) so MuseScore 4 opens every generated file without corruption warnings.
3. **Zero Silent Telemetry:** Crash/error reports and user feedback are strictly opt-in, locally redacted of user paths and filenames before preview, and routed through a stateless Cloudflare Worker with zero embedded client secrets.
4. **Dual-Channel Windows Distribution:** One codebase produces both a **Microsoft Store MSIX** package (sandbox-aware, Store-updated, Microsoft-signed) and a **Standalone Inno Setup `.exe`** installer (with SHA-256-verified GitHub Release update checks).

---

## 2. Conversion Pipelines

```text
PDF / Image (.pdf, .png, .jpg, .webp, .bmp, .tif)
  │
  ├─► Page Rendering & Preprocessing (pipeline.py, homr_engine.py)
  │     • pypdfium2 @ 400 DPI (Single/Batch) or 500 DPI / 3840px (Full Score)
  │     • EXIF orientation fix, alpha compositing, Deskew, Faded/Binarize cleanup
  │
  ├───► [Mode A: Single Part] & [Mode B: Multiple Parts (Batch)]
  │       1. homr staff detection + repair_systems + TrOMR staff recognition
  │       2. Post-repair margin instrument OCR, mid-page section title OCR (sections.py),
  │          boxed/unboxed rehearsal marks (rehearsal.py), & TempoTracker (tempo.py)
  │       3. MusicXML 4.0 sanitization, clef/instrument/transpose overrides (musicxml.py)
  │       4. Batch orchestrator (pipeline.py): Separate outputs OR chained multi-section part
  │
  └───► [Mode C: Full Score (Conductor)] (fullscore/*)
          1. High-res staff flattening, grand-staff splitting, & skew-aware barline detection
          2. Native-scale barline-chunked OMR with dynamic [Clef + Key] header synthesis
          3. Coordinate-free sequence overlap stitching + cross-chunk tie/accidental carry
          4. Left-margin RapidOCR label consolidation + musicxml-instruments resolution
          5. Ensemble alignment (align.py): meter consensus, cutaway rest synthesis,
             structural barline/repeat/volta sync, transposed- vs C-score detection,
             and key-signature outlier repair (preserving keyless Timpani & percussion)
  │
  └─► Export (exporters/musescore.py)
        • Direct .mscz conversion via MuseScore 4 CLI (or standalone .musicxml)
```

### 2.1 Upstream `homr` Engine Status (`0.7.1` vs `main`)

`pdf2musescore` currently pins `homr[cpu]>=0.7.1` from PyPI. Several upstream improvements are already merged on `liebharc/homr` `main` awaiting the next PyPI release (tracked via `liebharc/homr#249`) — **do not introduce temporary workarounds in `pdf2musescore` for issues already fixed upstream**:

- **Missed Line-Start Repeats & Repeat/Ending Empty Measures (`homr` PR #166, model `0d47667`, PR #220):** `homr 0.7.1`'s checkpoint was trained before PR #166 fixed line-start `repeatStart` ground-truth pairing (`homr#165`), causing opening `||:` repeats to be frequently missed; the retrained model on `main` (`0d47667`) plus PR #220 resolves both missed repeats and spurious empty bars at repeat/`voltaStop` boundaries. *(Full Score mode already synchronizes detected structural repeat/volta barlines deterministically in `fullscore/chunking.py` and `fullscore/align.py`; `D.C.`/`D.S.`/`Segno`/`Coda` and `%` measure-repeat signs remain outside `homr`'s vocabulary.)*
- **Octave Clefs & `8va`/`8vb` Shifts (`homr` Unreleased):** Transformer vocabulary + MusicXML support for octave clefs and octave-shift spanners.
- **Digit CNN for Meters & Multi-Rest Counts (`homr` PR #240, #219, #223, #224):** Reads unusual time signature numerators/denominators (e.g. `4/2` vs `4/4`), exact multi-measure rest counts, and cross-page meter continuation.
- **Printed Accidentals, Chord Ties & Whole Rests (`homr` PR #222, `1b966f6`, `1db4567`):** Preserves printed courtesy accidentals, ties all notes of a tied chord, and fills whole-measure rests in any meter.
- **System Grouping & Non-Music Page Skipping (`homr` PR #234, #243, #248, `684dfba`):** Improved flat grand-staff / broken-row grouping and automatic skipping of empty/title pages.

---

## 3. Repository & Module Layout

```text
pdf2musescore/
├── src/pdf2musescore/
│   ├── __init__.py            # Package metadata and single-source __version__
│   ├── __main__.py            # CLI / GUI entrypoint, --version, --self-test, startup hooks
│   ├── config.py              # AppConfig, TOML + PDF2MSCZ_* env loading, MSIX detection
│   ├── options.py             # ConversionOptions, ScanPresets, mode-aware parameter docs
│   ├── preferences.py         # Persistent GUI user settings (prefs.json)
│   ├── logging_setup.py       # Configurable rotating logs, GUI queue handler, RapidOCR bridge
│   ├── diagnostics.py         # RAM checks, ANSI-stripping LoggerWriter, faulthandler crash hooks
│   ├── model_store.py         # Version-scoped homr & RapidOCR ONNX weight downloader/verifier
│   ├── net_ssl.py             # Native Windows CryptoAPI truststore + merged OS/certifi TLS helper
│   ├── deps.py                # External tool discovery (MuseScore 4 CLI)
│   ├── install_detect.py      # Store MSIX vs Standalone .exe dual-install detector
│   ├── updater.py             # HTTPS GitHub Release checker + SHA-256 verified downloader
│   ├── bug_report.py          # Local PII sanitizer, crash/error payload builder, Worker client
│   ├── pipeline.py            # Single-part, multi-page, and Batch (separate/combined) orchestrator
│   ├── musicxml.py            # MusicXML 4.0 sanitizer, transpose/clef/instrument post-processor
│   ├── tempo.py               # RapidOCR tempo/expression span tokenizer & TempoTracker state machine
│   ├── rehearsal.py           # Boxed & unboxed rehearsal mark detector + OCR disambiguation
│   ├── sections.py            # Mid-page piece/movement title OCR & section line-break preservation
│   ├── gui.py                 # Studio Tkinter/ttk desktop application (Dark/Light, Preview, Batch)
│   ├── ui_theme.py            # Color palettes, high-DPI scaling, Windows DWM dark titlebar
│   ├── ui_widgets.py          # Reusable collapsible sections, tooltips, and custom controls
│   ├── ui_guide.py            # In-app 'Best Results & Known Limitations' (F1) dialog
│   ├── ui_download.py         # First-launch AI model download progress dialog
│   ├── win_dnd.py             # Native Win32 WM_DROPFILES drag-and-drop integration
│   ├── engines/
│   │   ├── base.py            # Abstract OmrEngine interface & OmrError
│   │   └── homr_engine.py     # homr + RapidOCR integration, preprocessing, post-repair hooks
│   ├── fullscore/
│   │   ├── runner.py          # Full Score page pipeline & progress orchestration
│   │   ├── staves.py          # Multi-staff flattening, grand-staff splitting, height filtering
│   │   ├── chunking.py        # Skew-aware barline detection & native-scale chunk stitching
│   │   ├── homr_patch.py      # Scoped context patches for high-resolution homr inference
│   │   ├── instruments.py     # Left-margin OCR extraction & musicxml-instruments delegation
│   │   └── align.py           # Multi-staff/multi-page alignment, repeats/voltas, key harmony
│   └── exporters/
│       └── musescore.py       # Unicode-safe MuseScore 4 CLI .musicxml -> .mscz exporter
├── workers/
│   ├── bug_report_worker.js   # Cloudflare Worker proxy (GitHub App JWT, dedup, triage vault)
│   ├── bug_report_worker.test.mjs # Node.js E2E/unit test suite for the Worker
│   ├── wrangler.toml          # Cloudflare Worker config & native edge rate-limit binding
│   └── README.md              # Worker deployment, GitHub App, & Triage Vault setup guide
├── packaging/
│   ├── pdf2musescore.spec     # PyInstaller bundle specification
│   ├── installer.iss          # Inno Setup Windows installer script
│   ├── version_info.txt       # Win32 PE version resource metadata
│   ├── AppxManifest.xml.template # Microsoft Store MSIX manifest template
│   └── build_msix.ps1         # MSIX staging and makeappx.exe packaging script
├── scripts/
│   ├── stage_bundled_models.py # Stages & SHA-256-verifies RapidOCR 3.10.0 ONNX weights for bundling
│   ├── generate_icons.py      # App icon (.ico/.png) & MSIX tile generator
│   └── generate_media.py      # Automated UI screenshots, Before/After, & Store slide composer
├── docs/                      # Static GitHub Pages website (index.html, styles.css, app.js)
└── tests/
    ├── unit/                  # Fast deterministic unit & GUI tests (>= 85% branch coverage gate)
    └── integration/           # Real homr, RapidOCR, MuseScore 4, Worker, & PyInstaller E2E tests
```

---

## 4. Logging, Diagnostics & Privacy Architecture

- **Configurable Logging (`logging_setup.py`):**
  - Supports `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL` via `%APPDATA%\pdf2musescore\config.toml` (`log_level`, `third_party_log_level`) or `PDF2MSCZ_*` environment variables.
  - Bridges `RapidOCR`'s private `colorlog` logger into `pdf2musescore.rapidocr` via `RapidOCRBridgeHandler`, stripping ANSI escape codes in `LoggerWriter` and downgrading routine empty-crop OCR notices to `DEBUG` so the GUI Activity Log **Warnings** and **Errors** filter pills reflect genuine issues only.
- **AI Model Provisioning & Trust Boundary (`model_store.py` + `scripts/stage_bundled_models.py`):**
  - RapidOCR `3.10.0` ONNX weights (Apache-2.0) are staged at build time and bundled read-only under `_internal/bundled_models/rapidocr/3.10.0/` (Tier 1 offline detection, zero `modelscope.cn` traffic).
  - `homr` ONNX weights (and fallback RapidOCR weights in dev/source runs) are downloaded over HTTPS from allowlisted GitHub Releases hosts (`models-v1` mirror) with per-hop redirect host validation and exact byte-size + SHA-256 verification before atomic promotion into `%LOCALAPPDATA%\pdf2musescore\models\`.
- **Privacy-Preserving Crash & Feedback Pipeline (`bug_report.py` + `workers/`):**
  - Unhandled exceptions and native faults (`faulthandler`) are recorded locally in `crash.log`.
  - Reports are **never** sent automatically. When a user opens the **Feedback** / diagnostic dialog, paths (`C:\Users\<name>\...`, UNC/drive score paths), usernames, score filenames, URL credentials/sensitive query parameters, and `Bearer`/`Basic` tokens are scrubbed locally and shown in a full transparent preview before submission. Source-file attachment is automatically disabled for `ModelDownloadError`, `InstallError`, and `ToolNotFoundError` reports.
  - Optional source-file debug attachments require explicit user opt-in and are uploaded via a separate minimal-scope GitHub App to a **private** triage repository (`pdf2musescore-triage`) as daily draft release assets that auto-delete after 14 days.

---

## 5. Testing, Media & Release Workflow

### Running Tests
```powershell
# Unit test suite with mandatory >= 85% branch coverage gate (writes to tmp/)
.\.venv\Scripts\pytest.exe tests/unit

# Cloudflare Worker test suite (Node.js 18+, zero npm dependencies)
node --test workers/bug_report_worker.test.mjs

# Integration E2E tests (requires local models / MuseScore 4)
.\.venv\Scripts\pytest.exe tests/integration -o addopts="-ra"
```

Optional local score paths for extended integration tests are resolved via environment variables (`PDF2MUSESCORE_MODELS_DIR`, `PDF2MUSESCORE_TEST_SCORES_DIR`) — never hardcoded paths.

### Release Checklist (`vX.Y.Z`)
1. Bump version across `src/pdf2musescore/__init__.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/version_info.txt`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `docs/index.html`, `docs/sitemap.xml`, `SECURITY.md`, `CHANGELOG.md`, and `scripts/generate_media.py`.
2. Refresh UI screenshots, social preview, and Microsoft Store 1920×1080 slides:
   ```powershell
   .\.venv\Scripts\python.exe scripts/generate_media.py --ui-screenshots --social-preview --store-screenshots
   ```
3. Build and smoke-test packaged artifacts in `tmp/dist/`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\build.ps1
   powershell -ExecutionPolicy Bypass -File .\packaging\build_msix.ps1
   .\.venv\Scripts\pytest.exe tests/integration/test_packaging.py -o addopts=""
   ```
4. Push `master` and tag `vX.Y.Z` to trigger `.github/workflows/release.yml` (unit + Worker + packaging tests, SignPath signing when configured, `SHA256SUMS.txt`, GitHub Build Provenance attestation, GitHub Release, and Microsoft Store MSIX submission).
