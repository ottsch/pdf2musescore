# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 0.7.x   | Yes       |
| < 0.7   | No        |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub Issues or Discussions.

Instead, report them privately via [GitHub Security Advisories](https://github.com/tomermayost/pdf2musescore/security/advisories/new).

When reporting, include:
- A clear description of the vulnerability and potential impact
- Steps to reproduce or a minimal proof of concept
- Affected component (Windows desktop app, installer/auto-updater, or Cloudflare Worker bug-report proxy) and version

## Scope & Privacy Model

- **Local Processing:** PDF rendering, `homr` AI optical music recognition, RapidOCR, and MuseScore 4 export run 100% locally on the user's machine. No sheet music or PDFs are uploaded automatically.
- **AI Model Provisioning & Trust Boundary:**
  - **Bundled RapidOCR Weights (Offline Tier 1):** Apache-2.0 RapidOCR `3.10.0` ONNX weights (`PP-OCRv6_det_small.onnx`, `PP-OCRv6_rec_small.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`) are verified by exact byte size and SHA-256 at build time and bundled read-only inside `_internal/bundled_models/rapidocr/3.10.0/` (zero runtime traffic to `modelscope.cn`).
  - **Verified `homr` Model Downloads:** `homr` ONNX weights are downloaded over TLS 1.2+ HTTPS (verified via native Windows CryptoAPI `truststore` with automatic fallback to a merged Windows OS + `certifi` CA store) from allowlisted GitHub Releases hosts (`github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`) with every HTTP redirect hop validated against the allowlist, verified by exact byte size and SHA-256 digest before atomic promotion into the user cache (`%LOCALAPPDATA%\pdf2musescore\models\`).
- **Auto-Updater:** Checks GitHub Releases over verified TLS 1.2+ HTTPS (`truststore` + merged OS/`certifi` fallback) with an HTTPS `/releases/latest` redirect fallback when the GitHub API returns `403`/`429` rate limits, restricts installer and checksum downloads (including every `301`/`302`/`303`/`307`/`308` redirect hop) to trusted GitHub hosts (`github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`), and fails closed if `SHA256SUMS.txt` is missing or the installer SHA-256 digest does not match.
- **Opt-In Bug Reports & Feedback:** Diagnostic reports locally scrub user directories, UNC/drive score paths, URL userinfo credentials, sensitive query parameter values, and `Bearer`/`Basic` tokens before preview or submission. When reporting `ModelDownloadError`, `InstallError`, or `ToolNotFoundError`, source-PDF attachment is disabled for data minimization. Optional user-attached files are routed to a private triage vault and auto-deleted after 14 days.
