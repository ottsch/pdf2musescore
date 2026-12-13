"""Unit tests for the in-app Best Results & Known Limitations guide dialog and copy."""

from __future__ import annotations

import tkinter as tk

from pdf2musescore.ui_guide import (
    FULL_SCORE_BANNER_TEXT,
    GUIDE_BUTTON_TOOLTIP,
    GUIDE_DOCS_URL,
    GuideDialog,
    get_guide_content,
)
from pdf2musescore.ui_theme import get_theme


def test_guide_content_covers_all_required_points_and_reassurance() -> None:
    content = get_guide_content()
    assert content.title == "Best Results & Known Limitations"
    assert len(content.sections) == 3

    works_best, limits, coming_soon = content.sections
    assert works_best.tone == "success"
    assert limits.tone == "warn"
    assert coming_soon.tone == "info"

    best_blob = "\n".join(f"{i.title}: {i.detail}" for i in works_best.items).lower()
    for token in (
        "5-line",
        "notes",
        "rhythms",
        "dynamics",
        "key/time",
        "transpositions",
        "tempo markings",
        "rehearsal",
        "pizz.",
        "400 dpi",
        "faded scan",
        "phone photo",
    ):
        assert token in best_blob, f"Missing '{token}' in Works Best On section"

    limits_blob = (limits.intro + "\n" + "\n".join(f"{i.title}: {i.detail}" for i in limits.items)).lower()
    for token in (
        "single-line percussion",
        "bass drum",
        "cymbals",
        "tam-tam",
        "d.c.",
        "coda",
        "hairpins",
        "crescendo",
        "decrescendo",
        "fermatas",
        "pauses",
        "handwritten",
        "still converts normally",
        "musescore",
    ):
        assert token in limits_blob, f"Missing '{token}' in Current Limitations section"

    exp_blob = content.expectations_text.lower()
    assert "dense full scores" in exp_blob
    assert "cue notes" in exp_blob
    assert "minor touch-ups" in exp_blob
    assert "musescore 4" in exp_blob

    cs_blob = (
        coming_soon.badge
        + "\n"
        + coming_soon.heading
        + "\n"
        + coming_soon.intro
        + "\n"
        + "\n".join(f"{i.title}: {i.detail}" for i in coming_soon.items)
    ).lower()
    for token in (
        "coming soon",
        "already",
        "missed repeat signs",
        "extra blank bar",
        "8va",
        "8vb",
        "4/2",
        "courtesy accidentals",
        "cover pages",
    ):
        assert token in cs_blob, f"Missing '{token}' in Coming Soon section"

    banner_low = FULL_SCORE_BANNER_TEXT.lower()
    assert "5-line" in banner_low
    assert "still convert normally" in banner_low
    assert "skipped" in banner_low
    assert "f1" in GUIDE_BUTTON_TOOLTIP.lower()


def test_guide_dialog_lifecycle_theme_and_callbacks(root) -> None:
    events: list[tuple[str, object]] = []
    closed_count = [0]

    dlg = GuideDialog(
        root,
        get_theme("dark"),
        "Segoe UI",
        engine_version="0.7.1",
        on_close=lambda: closed_count.__setitem__(0, closed_count[0] + 1),
        on_feedback=lambda: events.append(("feedback", True)),
        on_open_docs=lambda url: events.append(("docs", url)),
    )
    try:
        assert dlg.is_open() is True
        assert "Best Results" in dlg.window.title()
        assert dlg.version_pill_lbl is not None
        assert "0.7.1" in dlg.version_pill_lbl.cget("text")
        assert len(dlg.cards) == 3

        # Re-theming updates surfaces cleanly in both Light and Dark modes
        light = get_theme("light")
        dlg.apply_theme(light)
        assert dlg.window.cget("bg") == light.card
        assert dlg.cards[0]["frame"].cget("background") == light.card_alt
        assert dlg.expectations_frame.cget("background") == light.accent_soft

        dark = get_theme("dark")
        dlg.apply_theme(dark)
        assert dlg.window.cget("bg") == dark.card

        # Focus helper works without error and stays withdrawn under withdrawn master
        dlg.lift_and_focus()
        assert str(dlg.window.state()).lower() == "withdrawn"

        # Online Docs keeps guide open and triggers callback
        dlg.docs_btn.invoke()
        assert events == [("docs", GUIDE_DOCS_URL)]
        assert dlg.is_open() is True

        # Send Feedback closes guide cleanly before opening feedback dialog
        dlg.feedback_btn.invoke()
        assert events[-1] == ("feedback", True)
        assert dlg.is_open() is False
        assert closed_count[0] == 1

        # Idempotent close after already closed
        dlg.close()
        assert closed_count[0] == 1
    finally:
        dlg.close()


def test_guide_dialog_got_it_and_escape_close(root) -> None:
    dlg = GuideDialog(root, get_theme("light"), "Segoe UI", engine_version="")
    assert dlg.version_pill_lbl is None
    assert dlg.is_open() is True
    dlg.got_it_btn.invoke()
    assert dlg.is_open() is False

    import re

    dlg2 = GuideDialog(root, get_theme("dark"), "Segoe UI")
    assert dlg2.is_open() is True
    assert str(dlg2.window.state()).lower() == "withdrawn"
    esc_cmd = dlg2.window.bind("<Escape>")
    assert esc_cmd
    dlg2.window.tk.eval(re.sub(r"%[A-Za-z#?]", "0", esc_cmd))
    assert dlg2.is_open() is False


def test_guide_copy_synced_with_readme_and_docs() -> None:
    from pathlib import Path

    root_dir = Path(__file__).resolve().parents[2]
    readme_low = (root_dir / "README.md").read_text(encoding="utf-8").lower()
    docs_low = (root_dir / "docs" / "index.html").read_text(encoding="utf-8").lower()

    content = get_guide_content()
    guide_blob = (
        content.title
        + " "
        + content.expectations_text
        + " "
        + " ".join(s.intro + " " + " ".join(f"{i.title} {i.detail}" for i in s.items) for s in content.sections)
    ).lower()

    shared_tokens = (
        "5-line",
        "transpositions",
        "tempo markings",
        "rehearsal",
        "single-line percussion",
        "bass drum",
        "cymbals",
        "tam-tam",
        "d.c.",
        "coda",
        "hairpins",
        "crescendo",
        "decrescendo",
        "fermatas",
        "handwritten",
        "d.c.",
        "coda",
        "missed repeat signs",
        "extra blank bar",
        "8va",
        "4/2",
        "courtesy accidentals",
        "minor touch-ups in musescore 4",
        "still convert",
    )
    for token in shared_tokens:
        assert token in guide_blob, f"Token '{token}' missing from ui_guide.py"
        assert token in readme_low, f"Token '{token}' out of sync in README.md"
        assert token in docs_low, f"Token '{token}' out of sync in docs/index.html"
