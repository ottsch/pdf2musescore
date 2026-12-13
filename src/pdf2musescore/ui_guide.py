"""Themed in-app 'Best Results & Known Limitations' guide dialog and single-source copy."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

from .ui_theme import ThemePalette, apply_windows_titlebar_theme, get_assets_dir

log = logging.getLogger(__name__)

GUIDE_DOCS_URL = "https://tomermayost.github.io/pdf2musescore/#expectations"

FULL_SCORE_BANNER_TEXT = (
    "✦  Full Score tip: Works best on 5-line printed staves — scores with 1-line drums, "
    "D.C./Coda jumps, hairpin wedges, or fermatas still convert normally (those symbols are just skipped for now)."
)

GUIDE_BUTTON_TOOLTIP = (
    "Tips, Known Limits & Coming-Soon Fixes (F1)\n"
    "Plain-English guide to what converts best, what symbols are skipped for now, "
    "and fixes already solved for an upcoming update."
)


@dataclass(frozen=True)
class GuideItem:
    """Single bullet item displayed in a guide section."""

    title: str
    detail: str


@dataclass(frozen=True)
class GuideSection:
    """Column card section inside the in-app guide dialog."""

    key: str
    badge: str
    heading: str
    tone: str  # "success" | "warn" | "info"
    intro: str
    items: tuple[GuideItem, ...]


@dataclass(frozen=True)
class GuideContent:
    """Complete structured copy for the in-app Best Results & Known Limitations guide."""

    title: str
    subtitle: str
    sections: tuple[GuideSection, ...]
    expectations_badge: str
    expectations_text: str
    full_score_banner_text: str = FULL_SCORE_BANNER_TEXT


def get_guide_content() -> GuideContent:
    """Return the canonical plain-English in-app guide copy for musicians."""
    works_best = GuideSection(
        key="works_best",
        badge="✓  WORKS BEST ON",
        heading="Printed 5-Line Sheet Music",
        tone="success",
        intro="Great results out of the box on clean printed music:",
        items=(
            GuideItem(
                title="5-line printed staves",
                detail=(
                    "Clean PDFs, solo & piano parts, songbooks, Multiple Parts (Batch) folders, "
                    "and band or orchestra scores in Full Score (Conductor) mode."
                ),
            ),
            GuideItem(
                title="Everyday music notation",
                detail=(
                    "Notes, rhythms, beams, ties, slurs, dynamics (p, mf, f), "
                    "clefs, and key/time signatures."
                ),
            ),
            GuideItem(
                title="Instruments, transpose & tempo",
                detail=(
                    "Automatic instrument sounds & transpositions, song/section titles, "
                    "printed tempo markings, expressions (rit., espr.), string pizz./arco, "
                    "and rehearsal letters ([A], [B])."
                ),
            ),
            GuideItem(
                title="Scan presets for real paper",
                detail=(
                    "Clean PDF scans at sharp 400 DPI (500 DPI in Full Score); "
                    "pick Faded Scan for light photocopies or Phone Photo for camera shots."
                ),
            ),
        ),
    )

    limitations = GuideSection(
        key="limitations",
        badge="⚠  SKIPPED FOR NOW",
        heading="Easy to Add in MuseScore",
        tone="warn",
        intro=(
            "If your page has any of these, don't worry — the rest of your score "
            "still converts normally; only these symbols are left out:"
        ),
        items=(
            GuideItem(
                title="Single-line percussion staves",
                detail=(
                    "1-line drum parts (Bass Drum, Cymbals, Tam-tam) are skipped — "
                    "standard 5-line drum & mallet staves still convert."
                ),
            ),
            GuideItem(
                title="D.C. / Coda & '%' bar repeats",
                detail=(
                    "Road-map jumps (D.C., D.S., Segno, Coda) and '%' repeat-previous-bar "
                    "signs are skipped; add them in MuseScore."
                ),
            ),
            GuideItem(
                title="Hairpins (cresc. / decresc.)",
                detail=(
                    "Crescendo (<) and decrescendo (>) wedges are safely ignored during scanning "
                    "and take seconds to add in MuseScore."
                ),
            ),
            GuideItem(
                title="Barline fermatas & ornaments",
                detail=(
                    "Fermatas / pauses over barlines and ornaments (trills, turns) "
                    "are skipped without changing your notes or rhythm."
                ),
            ),
            GuideItem(
                title="Handwritten sheet music",
                detail=(
                    "Handwritten manuscripts and blurry, dark photos cannot be read reliably yet."
                ),
            ),
        ),
    )

    coming_soon = GuideSection(
        key="coming_soon",
        badge="✦  COMING SOON",
        heading="Already Fixed for Next Update",
        tone="info",
        intro=(
            "Good news — these known quirks are already solved in our music engine "
            "and will arrive automatically in a future update (no need to report):"
        ),
        items=(
            GuideItem(
                title="Missed repeat signs & endings",
                detail=(
                    "Repeat bars (||: / :||, especially at line starts) that get ignored today — "
                    "or add an extra blank bar at 1st/2nd endings — are already retrained & fixed."
                ),
            ),
            GuideItem(
                title="8va / 8vb octave lines",
                detail="Dashed 'play an octave higher or lower' lines and octave clefs.",
            ),
            GuideItem(
                title="Unusual meters & long rests",
                detail=(
                    "Time signatures like 4/2 (sometimes read as 4/4) and exact bar numbers "
                    "on multi-measure rests."
                ),
            ),
            GuideItem(
                title="Courtesy accidentals & covers",
                detail=(
                    "Reminder accidentals, full ties on multi-note chords, and auto-skipping "
                    "title or blank cover pages."
                ),
            ),
        ),
    )

    return GuideContent(
        title="Best Results & Known Limitations",
        subtitle=(
            "PDF to MuseScore reads your sheet music privately on your computer. "
            "Here is a plain-English look at what works great today, what is skipped, "
            "and what is already solved for an upcoming update."
        ),
        sections=(works_best, limitations, coming_soon),
        expectations_badge="ℹ  QUICK EXPECTATIONS",
        expectations_text=(
            "Dense full scores may still need minor touch-ups in MuseScore 4 after import "
            "(such as two instruments sharing one staff, trills/ornaments, or very high ledger-line chords). "
            "Small-print cue notes in solo parts are read as normal notes — pick your part's main Clef "
            "under Instrument, Clef & Transpose to clear mid-part cue clef changes! "
            "Tip: try 1–2 pages first using the Pages box."
        ),
        full_score_banner_text=FULL_SCORE_BANNER_TEXT,
    )


class GuideDialog:
    """Studio-themed modal/floating dialog displaying Best Results, Limits & Coming-Soon fixes."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        ui_font: str,
        *,
        engine_version: str = "",
        content: Optional[GuideContent] = None,
        on_close: Optional[Callable[[], None]] = None,
        on_feedback: Optional[Callable[[], None]] = None,
        on_open_docs: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.master = master
        self.palette = palette
        self.ui_font = ui_font
        self.engine_version = (engine_version or "").strip()
        self.content = content if content is not None else get_guide_content()
        self._on_close = on_close
        self._on_feedback = on_feedback
        self._on_open_docs = on_open_docs
        self._closed = False

        self.cards: list[dict[str, Any]] = []
        self._bullet_labels: list[tk.Label] = []
        self._item_title_labels: list[tk.Label] = []
        self._item_detail_labels: list[tk.Label] = []

        self.window = tk.Toplevel(master)
        self.window.withdraw()
        self.window.title(f"{self.content.title} — PDF to MuseScore")
        self.window.resizable(False, False)

        try:
            ico_path = get_assets_dir() / "icon.ico"
            if ico_path.is_file():
                self.window.iconbitmap(default=str(ico_path))
        except Exception:
            pass

        self._dpi_scale = self._compute_dpi_scale()
        self._build_ui()
        self.apply_theme(palette)
        self._position_and_show()
        log.info("Opened Tips & Limits guide dialog (homr=%s)", self.engine_version or "unknown")

    def _compute_dpi_scale(self) -> float:
        try:
            dpi = float(self.window.winfo_fpixels("1i"))
            return max(1.0, min(2.25, dpi / 96.0))
        except Exception:
            return 1.0

    def _px(self, logical_px: int) -> int:
        return int(round(logical_px * self._dpi_scale))

    def _build_ui(self) -> None:
        p = self.palette
        c = self.content
        num_cols = max(1, len(c.sections))
        col_wrap = self._px(265)
        item_wrap = self._px(248)
        full_wrap = self._px(840)

        self.accent_bar = tk.Frame(self.window, bg=p.accent, height=4)
        self.accent_bar.pack(fill="x")

        self.body = ttk.Frame(self.window, style="Card.TFrame", padding=(18, 12, 18, 14))
        self.body.pack(fill="both", expand=True)

        hdr = ttk.Frame(self.body, style="Card.TFrame")
        hdr.pack(fill="x")

        self.title_lbl = tk.Label(
            hdr,
            text=f"✦  {c.title}",
            font=(self.ui_font, 12, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(side="left")

        self.version_pill_lbl: Optional[tk.Label] = None
        if self.engine_version:
            self.version_pill_lbl = tk.Label(
                hdr,
                text=f"homr {self.engine_version}",
                font=(self.ui_font, 8, "bold"),
                padx=8,
                pady=2,
            )
            self.version_pill_lbl.pack(side="right", padx=(12, 0))

        self.subtitle_lbl = ttk.Label(
            self.body,
            text=c.subtitle,
            style="Muted.TLabel",
            wraplength=full_wrap,
            justify="left",
        )
        self.subtitle_lbl.pack(anchor="w", pady=(4, 10))

        columns = ttk.Frame(self.body, style="Card.TFrame")
        columns.pack(fill="both", expand=True)
        for col_i in range(num_cols):
            columns.columnconfigure(col_i, weight=1, uniform="guide")

        for idx, section in enumerate(c.sections):
            card_frame = tk.Frame(
                columns,
                highlightthickness=1,
                padx=11,
                pady=9,
            )
            if idx == 0:
                pad_x = (0, 6)
            elif idx == num_cols - 1:
                pad_x = (6, 0)
            else:
                pad_x = (6, 6)
            card_frame.grid(row=0, column=idx, sticky="nsew", padx=pad_x)

            badge_lbl = tk.Label(
                card_frame,
                text=section.badge,
                font=(self.ui_font, 8, "bold"),
                padx=8,
                pady=2,
            )
            badge_lbl.pack(anchor="w")

            heading_lbl = tk.Label(
                card_frame,
                text=section.heading,
                font=(self.ui_font, 10, "bold"),
                wraplength=col_wrap,
                justify="left",
                anchor="w",
            )
            heading_lbl.pack(anchor="w", pady=(5, 3))

            intro_lbl: Optional[tk.Label] = None
            if section.intro:
                intro_lbl = tk.Label(
                    card_frame,
                    text=section.intro,
                    font=(self.ui_font, 8),
                    wraplength=col_wrap,
                    justify="left",
                    anchor="w",
                )
                intro_lbl.pack(anchor="w", pady=(0, 5))

            items_frame = tk.Frame(card_frame)
            items_frame.pack(fill="both", expand=True, pady=(2, 0))

            for item in section.items:
                row = tk.Frame(items_frame)
                row.pack(fill="x", anchor="w", pady=(0, 5))

                dot_lbl = tk.Label(
                    row,
                    text="•",
                    font=(self.ui_font, 9, "bold"),
                    anchor="n",
                )
                dot_lbl.pack(side="left", anchor="n", padx=(0, 5))

                text_col = tk.Frame(row)
                text_col.pack(side="left", fill="x", expand=True)

                item_title = tk.Label(
                    text_col,
                    text=item.title,
                    font=(self.ui_font, 9, "bold"),
                    wraplength=item_wrap,
                    justify="left",
                    anchor="w",
                )
                item_title.pack(anchor="w")

                item_detail = tk.Label(
                    text_col,
                    text=item.detail,
                    font=(self.ui_font, 8),
                    wraplength=item_wrap,
                    justify="left",
                    anchor="w",
                )
                item_detail.pack(anchor="w", pady=(1, 0))

                self._bullet_labels.append(dot_lbl)
                self._item_title_labels.append(item_title)
                self._item_detail_labels.append(item_detail)

            self.cards.append(
                {
                    "section": section,
                    "frame": card_frame,
                    "badge": badge_lbl,
                    "heading": heading_lbl,
                    "intro": intro_lbl,
                    "items_frame": items_frame,
                    "bullet_rows": [
                        (dot, tc, tc.winfo_children()[0], tc.winfo_children()[1], row)
                        for row in items_frame.winfo_children()
                        for dot, tc in [row.winfo_children()]
                    ],
                }
            )

        self.expectations_frame = tk.Frame(
            self.body,
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        self.expectations_frame.pack(fill="x", pady=(10, 11))

        self.expectations_title_lbl = tk.Label(
            self.expectations_frame,
            text=c.expectations_badge,
            font=(self.ui_font, 8, "bold"),
            anchor="w",
        )
        self.expectations_title_lbl.pack(anchor="w")

        self.expectations_body_lbl = tk.Label(
            self.expectations_frame,
            text=c.expectations_text,
            font=(self.ui_font, 8),
            wraplength=full_wrap,
            justify="left",
            anchor="w",
        )
        self.expectations_body_lbl.pack(anchor="w", pady=(2, 0))

        btn_row = ttk.Frame(self.body, style="Card.TFrame")
        btn_row.pack(fill="x")

        self.feedback_btn = ttk.Button(
            btn_row,
            text="Send Feedback",
            style="Secondary.TButton",
            command=self._handle_feedback,
        )
        self.feedback_btn.pack(side="left", padx=(0, 8))

        self.docs_btn = ttk.Button(
            btn_row,
            text="Online Docs",
            style="Secondary.TButton",
            command=self._handle_open_docs,
        )
        self.docs_btn.pack(side="left")

        self.got_it_btn = ttk.Button(
            btn_row,
            text="Got it",
            style="Primary.TButton",
            command=self.close,
        )
        self.got_it_btn.pack(side="right")

        self.window.got_it_btn = self.got_it_btn  # type: ignore[attr-defined]
        self.window.feedback_btn = self.feedback_btn  # type: ignore[attr-defined]
        self.window.docs_btn = self.docs_btn  # type: ignore[attr-defined]

        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _e: self.close())
        self.window.bind("<Return>", lambda _e: self.close())

    def _position_and_show(self) -> None:
        self.window.update_idletasks()
        w = max(self._px(640), self.window.winfo_reqwidth())
        h = self.window.winfo_reqheight()
        sw = max(w, self.window.winfo_screenwidth())
        sh = max(h, self.window.winfo_screenheight())
        x = max(0, (sw - w) // 2)
        y = max(12, min((sh - h) // 3, sh - h - 48))
        self.window.geometry(f"{w}x{h}+{x}+{y}")

        master_state = "normal"
        try:
            master_state = str(self.master.state()).lower()
        except Exception:
            pass
        if master_state != "withdrawn":
            apply_windows_titlebar_theme(self.window, self.palette.is_dark)
            self.window.deiconify()
            self.lift_and_focus()

    def is_open(self) -> bool:
        """Return True if the dialog window still exists."""
        if self._closed:
            return False
        try:
            return bool(self.window.winfo_exists())
        except Exception:
            return False

    def lift_and_focus(self) -> None:
        """Bring an existing guide dialog to the foreground and focus it."""
        if not self.is_open():
            return
        master_state = "normal"
        try:
            master_state = str(self.master.state()).lower()
        except Exception:
            pass
        if master_state == "withdrawn":
            log.debug("Skipping deiconify/focus for guide dialog while master is withdrawn")
            return
        try:
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()
            log.debug("Focused existing Tips & Limits guide dialog")
        except Exception:
            pass

    def apply_theme(self, palette: ThemePalette) -> None:
        """Restyle every surface and label inside the guide dialog to match ``palette``."""
        self.palette = palette
        if self._closed:
            return
        try:
            if not self.window.winfo_exists():
                return
        except Exception:
            return

        self.window.configure(bg=palette.card)
        self.accent_bar.configure(bg=palette.accent)
        self.title_lbl.configure(background=palette.card, foreground=palette.text)
        if self.version_pill_lbl is not None:
            self.version_pill_lbl.configure(background=palette.pill_bg, foreground=palette.pill_text)

        for card_info in self.cards:
            section: GuideSection = card_info["section"]
            card_frame: tk.Frame = card_info["frame"]
            badge_lbl: tk.Label = card_info["badge"]
            heading_lbl: tk.Label = card_info["heading"]
            intro_lbl: Optional[tk.Label] = card_info["intro"]
            items_frame: tk.Frame = card_info["items_frame"]

            if section.tone == "warn":
                badge_bg, badge_fg = palette.warn_bg, palette.warn_text
                dot_fg = palette.warn_text
                border_col = palette.warn_border
            elif section.tone == "info":
                badge_bg, badge_fg = palette.pill_bg, palette.pill_text
                dot_fg = palette.accent
                border_col = palette.accent
            else:
                badge_bg, badge_fg = palette.success_bg, palette.success_text
                dot_fg = palette.success_text if not palette.is_dark else "#34D399"
                border_col = palette.border

            card_frame.configure(background=palette.card_alt, highlightbackground=border_col)
            items_frame.configure(background=palette.card_alt)
            badge_lbl.configure(background=badge_bg, foreground=badge_fg)
            heading_lbl.configure(background=palette.card_alt, foreground=palette.text)
            if intro_lbl is not None:
                intro_lbl.configure(background=palette.card_alt, foreground=palette.text_muted)

            for dot, tc, item_title, item_detail, row in card_info["bullet_rows"]:
                row.configure(background=palette.card_alt)
                tc.configure(background=palette.card_alt)
                dot.configure(background=palette.card_alt, foreground=dot_fg)
                item_title.configure(background=palette.card_alt, foreground=palette.text)
                item_detail.configure(background=palette.card_alt, foreground=palette.text_muted)

        exp_fg = "#DBEAFE" if palette.is_dark else "#1E40AF"
        self.expectations_frame.configure(background=palette.accent_soft, highlightbackground=palette.accent)
        self.expectations_title_lbl.configure(background=palette.accent_soft, foreground=exp_fg)
        self.expectations_body_lbl.configure(
            background=palette.accent_soft,
            foreground=palette.text if palette.is_dark else palette.text_muted,
        )

        try:
            if str(self.master.state()).lower() != "withdrawn":
                apply_windows_titlebar_theme(self.window, palette.is_dark)
        except Exception:
            pass
        log.debug("Applied %s theme to Tips & Limits guide dialog", palette.name)

    def _handle_feedback(self) -> None:
        log.debug("Guide dialog 'Send Feedback' clicked")
        cb = self._on_feedback
        self.close()
        if cb is not None:
            cb()

    def _handle_open_docs(self) -> None:
        log.info("Opening online expectations guide: %s", GUIDE_DOCS_URL)
        if self._on_open_docs is not None:
            self._on_open_docs(GUIDE_DOCS_URL)

    def close(self) -> None:
        """Close the guide dialog cleanly and invoke ``on_close`` once."""
        if self._closed:
            return
        self._closed = True
        try:
            if self.window.winfo_exists():
                self.window.destroy()
        except Exception:
            pass
        log.debug("Closed Tips & Limits guide dialog")
        if self._on_close is not None:
            self._on_close()
