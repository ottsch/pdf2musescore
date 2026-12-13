"""Tests for Phase 1 release readiness, licensing alignment, CI provenance, and media generation."""

from __future__ import annotations

import importlib.util
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = ROOT / "scripts" / "generate_media.py"


def _load_generate_media():
    spec = importlib.util.spec_from_file_location("generate_media", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_compose_before_after_creates_valid_image(tmp_path: Path) -> None:
    gm = _load_generate_media()

    before = Image.new("RGB", (600, 800), (255, 255, 255))
    draw = ImageDraw.Draw(before)
    for y in range(120, 420, 20):
        draw.line([(80, y), (520, y)], fill=(15, 23, 42), width=3)

    # Blank white image also exercises the no-ink bounding-box branch cleanly
    after = Image.new("RGB", (600, 800), (255, 255, 255))

    out_path = tmp_path / "before-after.png"
    res = gm.compose_before_after(before, after, out_path, width=1400)
    assert res == out_path
    assert out_path.is_file()

    with Image.open(out_path) as rendered:
        assert rendered.mode == "RGB"
        assert rendered.width == 1400
        assert rendered.height >= 400


def test_generate_social_preview_dimensions_and_missing_inputs(tmp_path: Path) -> None:
    gm = _load_generate_media()

    icon_path = tmp_path / "icon.png"
    shot_path = tmp_path / "shot.png"
    out_path = tmp_path / "social.png"

    with pytest.raises(FileNotFoundError):
        gm.generate_social_preview(icon_path, shot_path, out_path)

    Image.new("RGBA", (128, 128), (37, 99, 235, 255)).save(icon_path, format="PNG")
    with pytest.raises(FileNotFoundError):
        gm.generate_social_preview(icon_path, shot_path, out_path)

    Image.new("RGB", (846, 913), (31, 43, 62)).save(shot_path, format="PNG")
    res = gm.generate_social_preview(icon_path, shot_path, out_path)
    assert res == out_path
    assert out_path.is_file()

    with Image.open(out_path) as banner:
        assert banner.size == (1280, 640)
        assert banner.mode == "RGB"


def test_render_pdf_first_page_and_cli_social_preview(tmp_path: Path) -> None:
    gm = _load_generate_media()

    with pytest.raises(FileNotFoundError):
        gm.render_pdf_first_page(tmp_path / "missing.pdf", tmp_path / "out.png")

    fixture_pdf = ROOT / "tests" / "fixtures" / "bach_cello_suite_2.pdf"
    rendered_pdf = gm.render_pdf_first_page(fixture_pdf, tmp_path / "bach_p1.png", dpi=100)
    assert rendered_pdf.is_file()
    with Image.open(rendered_pdf) as img:
        assert img.width > 100 and img.height > 100

    social_out = tmp_path / "cli_social.png"
    rc = gm.main([
        "--social-preview",
        "--log-level", "DEBUG",
        "--social-out", str(social_out),
    ])
    assert rc == 0
    assert social_out.is_file()
    with Image.open(social_out) as banner:
        assert banner.size == (1280, 640)


def _spy_deiconify(monkeypatch) -> list[str]:
    import tkinter as tk

    calls: list[str] = []
    orig = tk.Wm.deiconify

    def _wrapped(self):
        calls.append(self.title())
        return orig(self)

    monkeypatch.setattr(tk.Wm, "deiconify", _wrapped)
    monkeypatch.setattr(tk.Wm, "wm_deiconify", _wrapped)
    return calls


def test_capture_ui_screenshots_helper_and_cli_with_stub(root, tmp_path: Path, monkeypatch) -> None:
    gm = _load_generate_media()
    dark_out = tmp_path / "ui-dark.png"
    light_out = tmp_path / "ui-light.png"
    social_out = tmp_path / "social.png"

    captured_titles: list[str] = []
    deiconify_calls = _spy_deiconify(monkeypatch)

    def fake_grab(win):
        captured_titles.append(win.title())
        return Image.new("RGB", (860, 520), (22, 32, 50))

    with pytest.raises(FileNotFoundError):
        gm.capture_ui_screenshots(tmp_path / "missing.pdf", dark_out, light_out, capture_fn=fake_grab)

    fixture_pdf = ROOT / "tests" / "fixtures" / "bach_cello_suite_2.pdf"
    res_dark, res_light = gm.capture_ui_screenshots(
        fixture_pdf,
        dark_out,
        light_out,
        capture_fn=fake_grab,
    )
    assert res_dark == dark_out and res_light == light_out
    assert dark_out.is_file() and light_out.is_file()
    assert len(captured_titles) == 2

    monkeypatch.setattr(gm, "_capture_window_image", fake_grab)
    rc = gm.main([
        "--ui-screenshots",
        "--social-preview",
        "--ui-dark-out", str(dark_out),
        "--ui-light-out", str(light_out),
        "--social-out", str(social_out),
    ])
    assert rc == 0
    assert social_out.is_file()
    assert deiconify_calls == []


def test_generate_store_screenshots_and_cli_with_stub(root, tmp_path: Path, monkeypatch) -> None:
    gm = _load_generate_media()
    store_dir = tmp_path / "store_out"

    deiconify_calls = _spy_deiconify(monkeypatch)

    def fake_grab(_win):
        return Image.new("RGB", (860, 500), (22, 32, 50))

    with pytest.raises(FileNotFoundError):
        gm.generate_store_screenshots(
            store_dir,
            dark_ui_path=tmp_path / "missing.png",
            capture_fn=fake_grab,
        )

    slides = gm.generate_store_screenshots(store_dir, capture_fn=fake_grab)
    assert len(slides) == 5
    for slide in slides:
        assert slide.is_file()
        with Image.open(slide) as im:
            assert im.size == (1920, 1080)
            assert im.mode == "RGB"

    split_direct = tmp_path / "split_direct.png"
    gm.compose_store_slide(
        Image.new("RGB", (900, 760), (20, 30, 48)),
        "Direct Split\nHeadline",
        "Subtitle copy",
        split_direct,
        badge="TEST",
        bullets=("Point one", "Point two"),
        layout="split",
        dark_canvas=True,
    )
    with Image.open(split_direct) as im:
        assert im.size == (1920, 1080)

    copy_file = store_dir / "store_listing_copy.txt"
    assert copy_file.is_file()
    copy_text = copy_file.read_text(encoding="utf-8")
    assert "RapidOCR" in copy_text and "Full Score (Conductor)" in copy_text
    assert "Multiple Parts (Batch —" in copy_text
    assert "v0.7.3" in copy_text

    monkeypatch.setattr(gm, "_capture_window_image", fake_grab)
    cli_dir = tmp_path / "store_cli"
    rc = gm.main(["--store-screenshots", "--store-out-dir", str(cli_dir)])
    assert rc == 0
    assert (cli_dir / "01-dark-studio.png").is_file()
    assert (cli_dir / "04-clean-first-launch.png").is_file()
    assert (cli_dir / "05-before-after-fullscore.png").is_file()
    assert (cli_dir / "store_listing_copy.txt").is_file()

    fs_b = tmp_path / "fs_before.png"
    fs_a = tmp_path / "fs_after.png"
    fs_out = tmp_path / "fs_ba.png"
    Image.new("RGB", (600, 800), (255, 255, 255)).save(fs_b)
    Image.new("RGB", (600, 800), (255, 255, 255)).save(fs_a)
    rc_fs = gm.main([
        "--before-after-fullscore",
        "--fullscore-before-png", str(fs_b),
        "--fullscore-after-png", str(fs_a),
        "--before-after-fullscore-out", str(fs_out),
    ])
    assert rc_fs == 0
    assert fs_out.is_file()
    assert deiconify_calls == []


def test_render_mscz_first_page_validation_and_mocked_cli(tmp_path: Path, monkeypatch) -> None:
    gm = _load_generate_media()
    fake_mscz = tmp_path / "score.mscz"
    fake_exe = tmp_path / "MuseScore4.exe"

    with pytest.raises(FileNotFoundError):
        gm.render_mscz_first_page(fake_mscz, tmp_path / "out", fake_exe)

    fake_mscz.write_bytes(b"zip")
    with pytest.raises(FileNotFoundError):
        gm.render_mscz_first_page(fake_mscz, tmp_path / "out", fake_exe)

    fake_exe.write_bytes(b"exe")
    out_dir = tmp_path / "mscz_pages"

    def fake_run_ok(cmd, capture_output, text, timeout):
        (out_dir / "after-1.png").write_bytes(b"png1")
        (out_dir / "after-2.png").write_bytes(b"png2")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(gm.subprocess, "run", fake_run_ok)
    first = gm.render_mscz_first_page(fake_mscz, out_dir, fake_exe)
    assert first.name == "after-1.png"

    monkeypatch.setattr(
        gm.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    with pytest.raises(RuntimeError, match="MuseScore CLI failed"):
        gm.render_mscz_first_page(fake_mscz, out_dir, fake_exe)


def test_license_and_pyproject_metadata_aligned_agplv3() -> None:
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in license_text
    assert "Version 3, 19 November 2007" in license_text
    assert not license_text.lstrip().startswith("MIT License")
    assert len(license_text) >= 30_000

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    proj = data["project"]
    assert proj["license"]["text"] == "AGPL-3.0-or-later"
    assert proj["authors"] == [{"name": "Tomer Mayost"}]
    assert "musescore" in proj["keywords"]
    assert any("AGPLv3+" in c for c in proj["classifiers"])
    assert proj["urls"]["Homepage"] == "https://tomermayost.github.io/pdf2musescore/"
    assert proj["urls"]["Microsoft Store"] == "https://apps.microsoft.com/detail/9N6NCBWM3BHT"
    for key in ("Repository", "Issues", "Releases"):
        assert proj["urls"][key].startswith("https://github.com/tomermayost/pdf2musescore")


def test_readme_assets_and_trust_statements() -> None:
    gm = _load_generate_media()
    assert gm.DEFAULT_MSCZ == ROOT / "tests" / "fixtures" / "bach_cello_suite_2.mscz"
    assert gm.DEFAULT_MSCZ.is_file()

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Free code signing is provided by [SignPath.io]" not in readme
    assert "https://apps.microsoft.com/detail/9N6NCBWM3BHT" in readme
    assert "planned next" not in readme
    assert "submitted for Store review" not in readme
    assert "AGPL-3.0-or-later" in readme
    assert "SHA256SUMS.txt" in readme
    assert "gh attestation verify" in readme
    assert "models_dir" in readme
    assert "build_msix.ps1" in readme
    assert "RapidOCR" in readme
    assert "System Requirements" in readme
    assert "AVX2" in readme
    assert "Full Score (Conductor)" in readme
    assert "Instrument, Clef & Transpose" in readme
    assert not re.search(r"\]\([^)]+\.pdf\)", readme, re.IGNORECASE)

    asset_refs = re.findall(r"docs/assets/[A-Za-z0-9_.-]+\.png", readme)
    assert {
        "docs/assets/ui-light.png",
        "docs/assets/ui-dark.png",
        "docs/assets/before-after-fullscore.png",
        "docs/assets/before-after-bach.png",
    }.issubset(set(asset_refs))
    for rel in asset_refs:
        img_path = ROOT / rel
        assert img_path.is_file(), f"Missing README asset: {rel}"
        with Image.open(img_path) as img:
            assert img.width > 200 and img.height > 200

    social_path = ROOT / "docs" / "assets" / "social-preview.png"
    assert social_path.is_file()
    with Image.open(social_path) as social:
        assert social.size == (1280, 640)


def test_release_workflow_and_issue_templates() -> None:
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "id-token: write" in workflow
    assert "attestations: write" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert "pull_request:" in workflow
    assert "node --test workers/bug_report_worker.test.mjs" in workflow
    assert "pytest.exe tests/unit -o addopts=" not in workflow
    for expected_action in (
        "actions/checkout@v7",
        "actions/setup-python@v7",
        "actions/upload-artifact@v7",
        "actions/attest-build-provenance@v4",
        "softprops/action-gh-release@v3",
        "signpath/github-action-submit-signing-request@v2",
    ):
        assert expected_action in workflow
    for deprecated_action in (
        "actions/checkout@v4",
        "actions/setup-python@v5",
        "actions/upload-artifact@v4",
        "actions/attest-build-provenance@v2",
        "softprops/action-gh-release@v2",
        "signpath/github-action-submit-signing-request@v1",
    ):
        assert deprecated_action not in workflow

    tpl_dir = ROOT / ".github" / "ISSUE_TEMPLATE"
    bug = (tpl_dir / "bug_report.yml").read_text(encoding="utf-8")
    for token in ("name:", "description:", "title:", "labels:", "body:", "Open log folder"):
        assert token in bug

    feat = (tpl_dir / "feature_request.yml").read_text(encoding="utf-8")
    for token in ("name:", "description:", "title:", "labels:", "body:"):
        assert token in feat

    cfg = (tpl_dir / "config.yml").read_text(encoding="utf-8")
    assert "blank_issues_enabled: true" in cfg
    assert "https://github.com/tomermayost/pdf2musescore/discussions" in cfg


def test_version_and_documentation_suite_consistency() -> None:
    from pdf2musescore import __version__

    assert __version__ == "0.7.3"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__

    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{__version__}"' in iss

    ver_info = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    major, minor, patch = (int(p) for p in __version__.split("."))
    assert f"filevers=({major}, {minor}, {patch}, 0)" in ver_info
    assert f"prodvers=({major}, {minor}, {patch}, 0)" in ver_info
    assert f"StringStruct('FileVersion', '{__version__}.0')" in ver_info
    assert f"StringStruct('ProductVersion', '{__version__}.0')" in ver_info

    bug_yml = (ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").read_text(encoding="utf-8")
    assert f'placeholder: "{__version__}"' in bug_yml
    assert "Multiple Parts (Batch)" in bug_yml

    security_md = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert f"{major}.{minor}.x" in security_md

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{__version__}]" in changelog
    for token in ("Multiple Parts (Batch)", "Timpani", "RapidOCR", "SHA256SUMS.txt"):
        assert token in changelog

    arch_md = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    for token in ("Conversion Pipelines", "fullscore/", "workers/", "RapidOCRBridgeHandler", "85%"):
        assert token in arch_md

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for doc_link in ("CHANGELOG.md", "ARCHITECTURE.md", "SECURITY.md", "workers/README.md"):
        assert doc_link in readme
    for feature_token in ("Multiple Parts (Batch)", "musicxml-instruments", "Tips & Limits"):
        assert feature_token in readme

