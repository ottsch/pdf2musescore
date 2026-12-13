# PDF to MuseScore — Free AI PDF to MusicXML Converter

<p>
  <a href="https://apps.microsoft.com/detail/9N6NCBWM3BHT"><img src="https://img.shields.io/badge/Microsoft%20Store-Free%20Download-0078D4?logo=microsoft&logoColor=white" alt="Microsoft Store" height="20"></a>
  <a href="https://github.com/tomermayost/pdf2musescore/releases/latest"><img src="https://img.shields.io/github/v/release/tomermayost/pdf2musescore?label=Download&color=2563EB" alt="Latest Release" height="20"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0--or--later-blue.svg" alt="License: AGPL-3.0-or-later" height="20"></a>
  <a href="#download--installation-no-python-or-java-required"><img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6" alt="Platform: Windows 10/11" height="20"></a>
  <a href="https://github.com/tomermayost/pdf2musescore/actions/workflows/release.yml"><img src="https://github.com/tomermayost/pdf2musescore/actions/workflows/release.yml/badge.svg" alt="CI Build" height="20"></a>
  <a href="https://github.com/liebharc/homr"><img src="https://img.shields.io/badge/OMR%20Engine-homr%200.7%2B-4338CA" alt="OMR Engine: homr 0.7+" height="20"></a>
</p>

**By Tomer Mayost**

Convert sheet music PDFs and photos (`.png`, `.jpg`, `.webp`, `.bmp`, `.tif`) into editable **MuseScore 4 (`.mscz`)** and **MusicXML (`.musicxml`)** files — **100% free, runs locally on your PC, no account, no page limits, and no Python or Java setup**. AI-based optical music recognition (OMR) runs offline once the models are downloaded.

> 👉 **[Get it from Microsoft Store (Recommended — Signed, Zero SmartScreen)](https://apps.microsoft.com/detail/9N6NCBWM3BHT)** · **[Standalone `.exe` Installer (Latest Release)](https://github.com/tomermayost/pdf2musescore/releases/latest)** · 🌐 **[Website](https://tomermayost.github.io/pdf2musescore/)** · **[Changelog](CHANGELOG.md)** · **[Architecture](ARCHITECTURE.md)** · **[Discussions](https://github.com/tomermayost/pdf2musescore/discussions)**

**Quick Navigation:** [Examples](#real-conversion-examples-before--after) · [Comparison](#why-pdf-to-musescore) · [Key Features](#key-features) · [Honest Expectations](#what-works-best-honest-expectations) · [Download & Quick Start](#download--installation-no-python-or-java-required) · [Parameters](#engine--score-parameters) · [Configuration](#configuration) · [Development](#development-architecture--testing) · [Trust & Privacy](#code-signing-trust--privacy-policy)

![PDF to MuseScore Dark Studio Interface](docs/assets/ui-dark.png)

<details>
<summary>Preview Light Studio Theme &amp; Optional Instrument / Clef / Transpose Drawer</summary>

![PDF to MuseScore Light Studio Interface with Instrument, Clef and Transpose options](docs/assets/ui-light.png)

</details>

---

## Real Conversion Examples (Before → After)

### Full Score (Conductor) — Beethoven Violin Concerto in D Major, Op. 61 (Opening)

Converted directly on local CPU using **Full Score (Conductor)** mode from the public-domain [Mutopia Project](https://www.mutopiaproject.org/) score into an editable 13-staff `.mscz` conductor score opened in MuseScore 4:

![Before and After: Original Beethoven Violin Concerto Op. 61 Full Score PDF compared with Editable MuseScore 4 output](docs/assets/before-after-fullscore.png)

Notice how `pdf2musescore` aligns all **13 orchestral staves**, distinguishes **keyed Winds/Strings (D major), transposing `Clarinetti in A` (1♭), and keyless `Corni`/`Trombe`/`Timpani`**, and preserves **multi-voice woodwind writing, slurs, ties, `Allegro, ma non troppo` tempo, and dynamics** cleanly on one synchronized system.

### Single Part — Bach Cello Suite No. 2 (Prélude)

Converted directly on local CPU from the public-domain **Bach Cello Suite No. 2 (Prélude)** scan into an editable `.mscz` score opened in MuseScore 4:

![Before and After: Original Bach Cello Suite No. 2 PDF compared with Editable MuseScore 4 output](docs/assets/before-after-bach.png)

Notice how `pdf2musescore` preserves the **bass clef, D minor key signature (B♭), 3/4 time signature, slurs, ties, stems, beams, and flowing measure layout** (stripping forced PDF line breaks while preserving multi-piece section boundaries and sanitizing slurs/tuplets/tremolos so MuseScore 4 imports cleanly).

---

## Why PDF to MuseScore?

| Feature | **PDF to MuseScore** | MuseScore Online Import | Audiveris | Paid Scanners *(PlayScore 2 / ScanScore / PhotoScore)* |
|---|---|---|---|---|
| **Price** | **100% Free & Open Source** | Free tier capped / Pro needed | Free & Open Source | Paid / Subscription |
| **Account Required?** | **No** | Yes (MuseScore.com) | No | Usually / License key |
| **Privacy / Offline** | **100% Local on CPU** | Uploads PDF to cloud | Local | Local or cloud |
| **Page / Score Limits** | **Unlimited** | Limited on free tier | Unlimited | Page limits on trials |
| **Windows Setup** | **Microsoft Store (1-Click) or `.exe` Installer** | Built into MuseScore | Requires Java runtime | Standard installer |
| **Direct `.mscz` Output** | **Yes** *(plus `.musicxml`)* | Yes | Exports MusicXML first | Exports MusicXML first |
| **Batch Queue & Multi-Piece** | **Built-in** *(Separate files or Combined)* | One file at a time | Manual batch CLI | Varies / Pro tier |
| **Transpose & Clef Fix** | **Built-in before export** | Edit after import | Edit after import | Varies |
| **Full Score & Auto Instruments** | **Conductor mode + `musicxml-instruments`** | Basic / `Voice` default | Manual setup | Varies |

---

## Key Features

- **Three Simple Score Modes:**
  - **Single Part:** Scans solo parts, piano pieces, and multi-song books at crisp **400 DPI** — automatically picking up mid-page song/movement titles, keeping separate pieces on fresh lines, and resetting tempo between songs.
  - **Multiple Parts (Batch):** Drop a whole folder of part PDFs or photos at once and save them as **Separate Files** (one `.mscz` per instrument) or click **Combine into One Part** to join pages/movements together.
  - **Full Score (Conductor):** Reads crowded 20–35+ staff band and orchestra conductor scores at **500 DPI**, keeping detected repeat bars, 1st/2nd endings, and double barlines lined up across every player, picking the right MuseScore playback sounds (Strings, Brass, Woodwinds, Timpani, and Drums — never defaulting to a vocal *"Voice"* sound), and respecting printed or keyless Timpani parts.
- **Drop a PDF or Phone Photo & Pick Pages Visually:** Drag and drop PDFs or photos (`.png`, `.jpg`, `.webp`, `.bmp`, `.tif`) straight onto the window. Multi-page PDFs show a live page preview (`◀` / `▶` or `←` / `→`) so you can click **Pick / Include page** or type ranges like `2-3, 5`.
- **One-Click Scan Presets for Real Paper:** Choose **Clean PDF** (`400` DPI; `500` DPI in Full Score), **Faded Scan** (darkens light photocopies and straightens crooked pages), or **Phone Photo** (removes camera shadows and straightens tilted shots).
- **Built-In Transpose, Clef & Instrument Fixes:** Expand **Instrument, Clef & Transpose** to step notes and key signatures up or down (`−` / `+` half-steps with musical hints like `+2 (Up M2 · B♭)`), while **Advanced AI & Layout Settings** and the **Activity Log** (with **All / Warnings / Errors** filter buttons) stay tucked away unless you want them.
- **Clean Import into MuseScore 4:** Automatically fixes unclosed slurs, chorded/incomplete triplets, orphan grace notes, overlapping dynamics, multi-voice timing, and extra PDF line breaks so MuseScore 4 opens your score cleanly without error popups — even in folders with Hebrew or accented names.
- **Helpful In-App Guide & Easy Feedback:** Press `F1` (or click **✦ Tips & Limits**) anytime for a plain-English guide, or click **Feedback** in the bottom corner to report a tricky page without needing a GitHub account. *(Under the hood, powered locally by `homr` 0.7+, `RapidOCR`, and `musicxml-instruments`.)*

---

## What Works Best (Honest Expectations)

Music-reading AI saves hours of typing notes by hand. Here is a plain-English look at what works great right now, what is skipped, and what is already solved for an upcoming update:

- **Works best on:** **5-line printed staves** (clean PDFs, solo & piano parts, songbooks, **Multiple Parts (Batch)** folders, and band or orchestra scores in **Full Score (Conductor)** mode), notes, rhythms, beams, ties, slurs, dynamics (`p`, `mf`, `f`), clefs, key/time signatures, automatic instrument sounds & transpositions, song/section titles, printed tempo markings, expressions (`rit.`, `espr.`), string `pizz.`/`arco`, and rehearsal letters (`[A]`, `[B]`) — plus light photocopies (**Faded Scan**) and clear camera shots (**Phone Photo**).
- **Skipped for now (easy to add in MuseScore afterward)** — *if your sheet music has any of the markings below, don't worry: the rest of your score still converts normally, and only those specific symbols are left out for now:*
  - **Single-line percussion staves** — 1-line drum parts (like Bass Drum, Cymbals, or Tam-tam) are skipped; standard 5-line drum & mallet staves still convert
  - **`D.C.` / `Coda` jumps & `%` bar-repeat signs** — road-map jump markings (`D.C.`, `D.S.`, Segno `𝄋`, Coda `𝄌`) and `%` *"repeat previous bar"* signs are skipped during scanning
  - **Hairpins** — crescendo (`<`) and decrescendo (`>`) wedges are safely ignored during scanning and take seconds to add in MuseScore
  - **Barline fermatas & ornaments** — fermatas/pauses over barlines and ornaments (trills, turns) are skipped without changing your notes or rhythm
  - **Handwritten sheet music** — handwritten manuscripts and blurry, dark photos cannot be read reliably yet
- **✨ Coming soon (already fixed for an upcoming update)** — *good news: these known quirks are already solved in the next version of our music-reading engine and will arrive automatically in a future update (no need to report them):*
  - **Missed repeat signs (`||:` / `:||`) & extra blank bar at endings** — repeat bars (especially opening `||:` repeats at the start of a line) are often ignored today, or occasionally add an extra blank bar at repeats / 1st & 2nd endings; both are already retrained and fixed for the next update
  - **`8va` / `8vb` octave lines** — dashed *"play an octave higher or lower"* lines and octave clefs
  - **Unusual meters & multi-bar rest counts** — time signatures like `4/2` (currently sometimes read as `4/4`) and exact bar numbers on long multi-measure rests
  - **Courtesy accidentals, full chord ties & cover pages** — reminder accidentals, ties across all notes of a chord, and automatic skipping of title/text pages in songbooks
- **Quick expectations:** Dense full scores may still need minor touch-ups in MuseScore 4 after import (such as two instruments sharing one staff, trills/ornaments, or very high ledger-line chords). Small-print cue notes in solo parts are read as normal notes — pick your part's main **Clef** under **Instrument, Clef & Transpose** to clear mid-part cue clef changes! Open this guide anytime inside the app via **✦ Tips & Limits** (`F1`).

---

## Download & Installation (No Python or Java Required)

### Option 1 — Microsoft Store *(Recommended)*
- Install **[PDF2MuseScore from the Microsoft Store](https://apps.microsoft.com/detail/9N6NCBWM3BHT)** (supports **Windows 10 Home and upwards & Windows 11**, 64-bit).
- **Microsoft-signed:** Installs with **zero Windows SmartScreen warnings** and updates automatically through the Microsoft Store.
- `RapidOCR` text-recognition weights are **bundled offline** inside the app (zero external `RapidOCR`/`modelscope.cn` downloads); on first launch, **only** the open-source `homr` ONNX AI weights (`~150 MB`) are downloaded once from SHA-256-verified GitHub Releases and cached locally in `%LOCALAPPDATA%\pdf2musescore\models`.

### Option 2 — Standalone GitHub Installer (`.exe`)
- Download **`pdf2musescore-<version>-setup-x64.exe`** from the **[Latest GitHub Release](https://github.com/tomermayost/pdf2musescore/releases/latest)** (or browse [All Releases](https://github.com/tomermayost/pdf2musescore/releases)).
- `RapidOCR` weights are **bundled offline** inside the compact `~97 MB` standalone installer (zero external `RapidOCR`/`modelscope.cn` downloads); during setup (with automatic startup fallback for offline installs), **only** the `homr` ONNX AI weights (`~150 MB`) are downloaded once from SHA-256-verified GitHub Releases into `%LOCALAPPDATA%\pdf2musescore\models`. Built-in update checks verify installer downloads against `SHA256SUMS.txt`.
- **Windows SmartScreen note:** Standalone GitHub `.exe` releases are currently **unsigned** (see [Code Signing, Trust & Privacy Policy](#code-signing-trust--privacy-policy)), so Windows SmartScreen may show *"Windows protected your PC"*. For zero SmartScreen warnings, install via **Option 1 (Microsoft Store)**, or click **More info** → **Run anyway** after verifying the checksum/provenance below.

### Quick Start
1. Launch **PDF to MuseScore** from the Start Menu (or Desktop shortcut).
2. **Load & Preview:** Drag and drop one or more PDFs or photos onto the window, or click **Load File...** (`Ctrl+O`). For multi-page PDFs, flip through pages (`←` / `→`) and optionally click **Pick / Include page** or type a range (`2-3, 5`), then pick **Clean PDF**, **Faded Scan**, or **Phone Photo**.
3. **Score Setup & Convert:** Select **Single Part**, **Multiple Parts (Batch)** (*Separate Files* or *Combine into One Part*), or **Full Score (Conductor)**. Optionally expand **Instrument, Clef & Transpose** or **Advanced AI & Layout Settings**, then click **Convert & Save** (`Ctrl+Enter`). Click **Open in MuseScore** or **Show Folder** when finished, press `F1` for **✦ Tips & Limits**, or toggle **🌙 Dark / ☀ Light** anytime.

### System Requirements

- **OS:** Windows 10 (Home and upwards) or Windows 11 (64-bit)
- **CPU:** x86-64 processor with **SSE4.2 & AVX2** support (Intel 4th-gen Core 2013+ / AMD 2015+)
- **RAM:** **8 GB recommended** (4 GB minimum — on 4 GB machines, close other apps or lower **Scan Quality (DPI)** to `200`)
- **Disk Space:** ~500 MB free (~220 MB app + ~190 MB cached AI models + temporary work files)

### Verifying Your Download (`SHA256SUMS.txt` & Build Provenance)

Every public CI release is built automatically on GitHub-hosted Windows runners and publishes both `SHA256SUMS.txt` and a cryptographic [GitHub Build Provenance Attestation](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations):

```powershell
# Verify SHA-256 hash matches the value in SHA256SUMS.txt from the release page
Get-FileHash .\pdf2musescore-<version>-setup-x64.exe -Algorithm SHA256

# Optional (if GitHub CLI is installed): verify CI provenance against this repository
gh attestation verify .\pdf2musescore-<version>-setup-x64.exe --repo tomermayost/pdf2musescore
```

---

## Engine & Score Parameters

All parameters are accessible in **Score Setup** (hover over any label or control for mode-aware tooltips with defaults and examples, or click **Reset**):

### PDF Rendering, Image Preprocessing & AI Engine
| Parameter | Default | Examples | Description & When to Adjust |
|---|---|---|---|
| **Scan Quality (DPI)** (`render_dpi`) | `400` | `200` (faster / low RAM), `300` (lighter), `400` (recommended default), `500` (Full Score / tiny print) | Controls PDF rendering resolution (`100`–`600`; automatically switches to `500` in **Full Score (Conductor)** mode). Keep at `400` for crisp accuracy on standard and dense parts, lower to `300` or `200` for lower RAM/faster scans, or try `500`–`600` for miniature print. |
| **Page Cleanup** (`preprocess_mode`) | `auto` | `auto`, `faded`, `binarize`, `none` | Prepares challenging scans before OMR:<br>• **`auto`** *(default)*: Best for clean digital PDFs.<br>• **`faded`**: Boosts light or washed-out photocopy ink.<br>• **`binarize`**: Adaptive black & white cleanup for phone camera shadows.<br>• **`none`**: Uses the rendered image unmodified. |
| **Straighten Tilted Page** (`deskew`) | `False` | `Off` (normal), `On` (crooked scans) | Automatically straightens rotated or crooked staff lines before recognition. |
| **Reading Thoroughness (px)** (`segnet_step_size`) | `320` | `320` (normal), `240` (more careful), `160` (most careful, slower) | Controls segmentation tile overlap (`80`–`320`). Lower values overlap tiles more closely on crowded pages. |
| **Smallest Note Size (px)** (`min_notehead_size`) | `4` | `3` (keep tiny grace notes), `4` (normal), `6` (ignore paper dust) | Minimum black blob size (`2`–`12`) treated as a notehead. |
| **Full Score Width (px)** (`full_score_target_width`) | `3840` | `3840` (20–35 staves), `2880` (faster), `4400` (very dense) | Shown in **Full Score (Conductor)** mode (`1920`–`4800` px). Controls horizontal resolution fed into full-score staff detection and chunking. |

### Score Modes & Post-Processing (MusicXML / MuseScore)
| Parameter | Default | Examples | Description & When to Adjust |
|---|---|---|---|
| **Score Mode** | `Single Part` | `Single Part`, `Multiple Parts (Batch)`, `Full Score (Conductor)` | Choose **Single Part** for one score/part, **Multiple Parts (Batch)** to queue multiple files (*Separate Files* or *Combine into One Part*), or **Full Score (Conductor)** for multi-staff band/orchestral conductor scores. |
| **Transpose (Half-Steps)** (`transpose_semitones`) | `0` | `0` (original), `+2` (B♭ Trumpet/Clarinet/Tenor Sax), `-12` / `+12` (±1 octave) | Available in **Single Part** / **Batch** modes inside **Instrument, Clef & Transpose**. Transposes notes and key signatures by `-24` to `+24` semitones. |
| **Clef** (`clef_override`) | `auto` | `auto`, `treble`, `bass`, `alto`, `tenor` | Available in **Single Part** / **Batch** modes inside **Instrument, Clef & Transpose**. Overrides misread clefs and clears mid-part cue clef flips across the score. |
| **Instrument** (`instrument_name`) | `auto` | `auto`, `Piano`, `Trombone`, `Violin`, `Flute`, `Trumpet`, `Cello` | Available in **Single Part** / **Batch** modes inside **Instrument, Clef & Transpose**. Sets part name and MIDI playback sound in MuseScore. |
| **Keep Original Line Breaks** (`keep_line_breaks`) | `False` | `Off` (auto-flow), `On` (lock to PDF) | When off *(recommended)*, removes forced PDF line/page breaks so MuseScore flows measures naturally (while still keeping detected multi-piece section breaks). |

---

## Configuration

Optional `%APPDATA%\pdf2musescore\config.toml`, overridable via `PDF2MSCZ_<KEY>` environment variables:

| Key | Default | Description |
|---|---|---|
| `log_level` | `INFO` | Application log verbosity (`DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL`) |
| `third_party_log_level` | `INFO` | Verbosity for third-party libraries (`homr`, `RapidOCR`, Python warnings) |
| `log_dir` | `%LOCALAPPDATA%\pdf2musescore\logs` (or `tmp/logs` in dev) | Rotating diagnostic & crash log directory |
| `work_dir` | `%LOCALAPPDATA%\pdf2musescore\work` (or `tmp/work` in dev) | Temporary conversion working directory |
| `models_dir` | `%LOCALAPPDATA%\pdf2musescore\models` (or `tmp/models` in dev) | Version-scoped cache for `homr` & `RapidOCR` ONNX weights |
| `musescore_path` | auto-detect | Explicit path to `MuseScore4.exe` |
| `render_dpi` | `400` | Default PDF rendering DPI for Single/Batch modes |
| `check_updates` | `true` | Check GitHub Releases on startup (`false` to disable; Store MSIX builds link to Microsoft Store) |
| `bug_report_url` | `https://pdf2musescore-bug-report.tomermayost.workers.dev` | Opt-in privacy-sanitized bug-report & **Feedback** proxy endpoint (`""` opens pre-filled GitHub Issues in browser instead) |

---

## Development, Architecture & Testing

See **[ARCHITECTURE.md](ARCHITECTURE.md)** for full pipeline diagrams, module responsibilities, test environment variables, and release engineering details, and **[workers/README.md](workers/README.md)** for Cloudflare Worker & private triage vault setup.

Requires Python 3.11+ (3.12 recommended):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Run unit tests (enforces >= 85% branch coverage gate; writes to tmp/coverage_html/)
pytest tests/unit

# Run Cloudflare Worker tests
node --test workers/bug_report_worker.test.mjs

# Launch GUI from source
.\.venv\Scripts\python.exe -m pdf2musescore
```

### Building the Windows Installer & Microsoft Store MSIX

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
# Optional (requires Windows 10/11 SDK makeappx.exe; built automatically in GitHub Actions):
powershell -ExecutionPolicy Bypass -File .\packaging\build_msix.ps1
```

Outputs in `tmp/dist/`:
- `tmp/dist/pdf2musescore/pdf2musescore.exe` — standalone portable bundle
- `tmp/dist/pdf2musescore-<version>-setup-x64.exe` — Inno Setup Windows installer
- `tmp/dist/pdf2musescore-<version>-x64.msix` — Microsoft Store MSIX package

---

## Code Signing, Trust & Privacy Policy

- **Signing & Update Integrity:** The official **[Microsoft Store](https://apps.microsoft.com/detail/9N6NCBWM3BHT)** edition is **Microsoft-signed** (zero SmartScreen warnings). Standalone `.exe` GitHub installers are currently **unsigned** while the project builds community traction to qualify for free open-source code signing via [SignPath Foundation](https://signpath.org/) (already wired in `.github/workflows/release.yml`). Every CI release publishes `SHA256SUMS.txt` and GitHub build provenance attestations, and the standalone auto-updater enforces HTTPS allowlisting plus mandatory `SHA256SUMS.txt` hash verification before launching any update.
- **Security Policy:** See **[SECURITY.md](SECURITY.md)** for supported versions and private vulnerability reporting.
- **Committers and Reviewers:** [Tomer Mayost](https://github.com/tomermayost)
- **Privacy Policy:** PDF rendering, `homr` AI recognition, RapidOCR, and MuseScore export run 100% locally on your PC — your sheet music is never uploaded automatically. Network access is strictly limited to:
  1. **Startup Update Check:** A read-only HTTPS check against GitHub Releases to notify if a newer version exists (sends zero user data, fails quietly offline, disableable via `check_updates = false` or `PDF2MSCZ_CHECK_UPDATES=false`).
  2. **Explicit Update Action:** Downloading the SHA-256-verified GitHub installer in standalone builds (or opening the official Microsoft Store page in Store MSIX builds) only when you click **Yes**.
  3. **One-Time AI Model Download:** `RapidOCR` weights are **bundled offline** inside the app (`~97 MB` standalone installer, zero external `RapidOCR`/`modelscope.cn` downloads); **only** the open-source `homr` ONNX weights (`~150 MB`) are downloaded once on first launch from SHA-256-verified GitHub Releases into `%LOCALAPPDATA%\pdf2musescore\models`.
  4. **Opt-In Diagnostic Bug Reports & Feedback:** Sent via our Cloudflare Worker proxy (`bug_report_url`) **only** when you review the locally redacted preview (with usernames, folders, and filenames scrubbed) and click **Send Bug Report** / **Send Feedback**. Source-file attachment is never offered on model-download or tool-installation errors; if — and only if — you explicitly tick the optional debug-file attachment box to help reproduce a conversion issue, that file is routed to a private maintainer triage vault and automatically deleted after 14 days. Set `bug_report_url = ""` to disable Worker submissions completely.

---

## License & Credits

- Released under the **[GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later)](LICENSE)**. Copyright (c) 2026 Tomer Mayost.
- Powered by **[homr](https://github.com/liebharc/homr)** (`AGPL-3.0`) for deep-learning optical music recognition, **[musicxml-instruments](https://github.com/tomermayost/musicxml-instruments)** (`MIT`) for instrument/transposition resolution, **[RapidOCR](https://github.com/RapidAI/RapidOCR)** (`Apache-2.0`), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2), [OpenCV](https://opencv.org/), [ONNX Runtime](https://onnxruntime.ai/), and [MuseScore](https://musescore.org/) for `.mscz` export.
