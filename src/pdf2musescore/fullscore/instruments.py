"""Left-margin OCR instrument extraction, label consolidation, and MusicXML profile delegation."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np
from musicxml_instruments import (
    ResolvedInstrument,
    abbreviate_label,
    clean_ocr_label,
    expand_label,
    is_recognized_instrument_label as _lib_is_recognized_instrument_label,
    is_unpitched_percussion_label,
    looks_abbreviated_label as _lib_looks_abbreviated_label,
    looks_low_quality_label as _lib_looks_low_quality_label,
    resolve_instrument,
)
from musicxml_instruments.normalize import HEADER_NON_INSTRUMENT_RE

from ..logging_setup import refresh_rapidocr_logger_level

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class InstrumentPlaybackProfile:
    """Playback sound ID, written-to-sounding transposition parameters, and 1-based GM MIDI program."""

    sound_id: str
    diatonic: int = 0
    chromatic: int = 0
    octave_change: int = 0
    fifths_shift: int = 0
    midi_program: int = 1

    @property
    def is_transposing(self) -> bool:
        """Return True if this instrument sounds at a different pitch than written."""
        return self.diatonic != 0 or self.chromatic != 0 or self.octave_change != 0

    @classmethod
    def from_resolved(cls, resolved: ResolvedInstrument) -> InstrumentPlaybackProfile:
        """Build an ``InstrumentPlaybackProfile`` from a ``musicxml_instruments.ResolvedInstrument``."""
        return cls(
            sound_id=resolved.sound_id,
            diatonic=resolved.diatonic,
            chromatic=resolved.chromatic,
            octave_change=resolved.octave_change,
            fifths_shift=resolved.fifths_shift,
            midi_program=resolved.midi_program,
        )


@dataclass(frozen=True)
class InstrumentLabel:
    """Normalized instrument name and score-part abbreviation for a staff."""

    full_name: str
    abbreviation: str
    raw_ocr: str = ""
    is_fallback: bool = False
    is_abbreviated_source: bool = False


_BOILERPLATE_TOKENS: tuple[str, ...] = (
    "full score",
    "conductor",
    "copyright",
    "all rights reserved",
    "printed in",
    "montfortstraat",
    "beriato",
    "concert pitch",
    "transposed score",
)


def clean_instrument_label(raw: str) -> str:
    """Normalize common RapidOCR misreads in conductor-score left-margin instrument labels."""
    return clean_ocr_label(raw)


def abbreviate_instrument_name(full_name: str) -> str:
    """Convert a full instrument label into a compact MusicXML <part-abbreviation>."""
    raw_abbr = abbreviate_label(full_name)
    norm_abbr = re.sub(r"\.{2,}", ".", raw_abbr)
    if norm_abbr != raw_abbr:
        log.debug(
            "Normalized consecutive periods in instrument abbreviation: %r -> %r (source=%r)",
            raw_abbr,
            norm_abbr,
            full_name,
        )
    return norm_abbr


def expand_abbreviated_name(label: str) -> str:
    """Expand standard score abbreviations (e.g. ``'Ob. 1, 2'``) into full instrument names."""
    return expand_label(label)


def looks_abbreviated_label(label: str) -> bool:
    """Return True if ``label`` appears to use abbreviated instrument tokens rather than full names."""
    return _lib_looks_abbreviated_label(label)


def looks_low_quality_label(label: str) -> bool:
    """Return True if OCR output looks garbled (e.g. ``'DG'``, ``'B2'``, ``'B13 / B1 3'``)."""
    return _lib_looks_low_quality_label(label)


def is_recognized_instrument_label(label: str) -> bool:
    """Return True if ``label`` is a plausible, recognized instrument name rather than a title or stray text."""
    return _lib_is_recognized_instrument_label(label)


def is_percussion_instrument(name: str) -> bool:
    """Return True ONLY for unpitched percussion (Channel 10); pitched percussion (Timpani/Mallets) stays False."""
    return is_unpitched_percussion_label(name)


def is_keyless_notation_instrument(
    label: str,
    clef: Optional[tuple[str, str]] = None,
) -> bool:
    """Return True if ``label`` conventionally uses keyless notation (``fifths=0``).

    Includes pitched instruments engraved without a key signature (such as
    ``Timpani``, ``Pauken``, ``Timbales``) as well as unpitched percussion
    instruments (or staves carrying a ``percussion`` clef). Returns False for
    pitched mallet percussion (``Marimba``, ``Xylophone``, ``Glockenspiel``,
    ``Vibraphone``, ``Tubular Bells``) and standard key-signature instruments.
    """
    if clef is not None and len(clef) >= 1 and (clef[0] or "").strip().lower() in ("percussion", "perc"):
        return True
    text = (label or "").strip()
    if not text:
        return False
    if is_percussion_instrument(text):
        return True
    return bool(resolve_instrument(text, clef=clef).keyless_notation)


def infer_instrument_profile(
    name: str,
    clef: Optional[tuple[str, str]] = None,
    *,
    section_strings: bool = False,
) -> InstrumentPlaybackProfile:
    """Infer MusicXML ``<instrument-sound>``, transposition intervals, and 1-based GM MIDI program."""
    resolved = resolve_instrument(name, clef=clef, section_strings=section_strings)
    return InstrumentPlaybackProfile.from_resolved(resolved)


def _label_from_cleaned_text(cleaned: str, raw_joined: str) -> InstrumentLabel:
    if looks_abbreviated_label(cleaned):
        expanded = expand_abbreviated_name(cleaned)
        abbr = abbreviate_instrument_name(expanded)
        return InstrumentLabel(
            full_name=expanded,
            abbreviation=abbr,
            raw_ocr=raw_joined,
            is_fallback=False,
            is_abbreviated_source=True,
        )
    abbr = abbreviate_instrument_name(cleaned)
    return InstrumentLabel(
        full_name=cleaned,
        abbreviation=abbr,
        raw_ocr=raw_joined,
        is_fallback=False,
        is_abbreviated_source=False,
    )


def _run_rapidocr_on_crop(
    crop: np.ndarray,
    *,
    ocr_reader: Any = None,
    ocr_dir: Optional[Path] = None,
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]] = None,
) -> tuple[Sequence[Any], Sequence[str]]:
    """Run RapidOCR (or a test ``ocr_runner``) on ``crop`` and return ``(boxes, texts)``."""
    if ocr_runner is not None:
        return ocr_runner(crop)
    reader = ocr_reader
    if reader is None:  # pragma: no cover - live RapidOCR init
        from ..model_store import create_rapidocr_reader

        reader = create_rapidocr_reader(ocr_dir)
    refresh_rapidocr_logger_level()
    res = reader(crop)
    txts_raw = list(res.txts) if getattr(res, "txts", None) is not None else []
    boxes_raw = list(res.boxes) if getattr(res, "boxes", None) is not None else []
    return boxes_raw, txts_raw


def extract_header_instrument_label(
    png_path: Path,
    top_y: float,
    *,
    ocr_reader: Any = None,
    ocr_dir: Optional[Path] = None,
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]] = None,
) -> Optional[InstrumentLabel]:
    """Scan the header region above ``top_y`` on ``png_path`` for a single-part instrument label."""
    if top_y < 25:
        return None
    img = cv2.imread(str(png_path))
    if img is None:
        log.warning("Could not read %s for header instrument OCR", png_path)
        return None

    h_px, w_px = img.shape[:2]
    crop_h = max(1, min(int(top_y), h_px))
    header = img[:crop_h, :]
    boxes_raw, txts_raw = _run_rapidocr_on_crop(
        header, ocr_reader=ocr_reader, ocr_dir=ocr_dir, ocr_runner=ocr_runner
    )

    candidates: list[tuple[tuple[int, int, float, int], InstrumentLabel]] = []
    for box, text in zip(boxes_raw, txts_raw):
        raw_t = str(text).strip()
        if not raw_t or "=" in raw_t:
            continue
        low = raw_t.lower()
        if any(tok in low for tok in _BOILERPLATE_TOKENS):
            continue
        if HEADER_NON_INSTRUMENT_RE.search(raw_t):
            continue
        cleaned = clean_instrument_label(raw_t)
        words = cleaned.split()
        if not words or len(words) > 5:
            continue
        if not is_recognized_instrument_label(cleaned):
            continue
        cx = float(sum(float(pt[0]) for pt in box)) / max(1, len(box))
        cy = float(sum(float(pt[1]) for pt in box)) / max(1, len(box))
        is_left = 1 if (w_px > 0 and cx / float(w_px) < 0.45) else 0
        lbl = _label_from_cleaned_text(cleaned, raw_t)
        score = (is_left, -len(words), cy, -len(lbl.full_name))
        candidates.append((score, lbl))

    if not candidates:
        log.debug("Header instrument OCR on %s (y<%.1f): no written instrument label found", Path(png_path).name, top_y)
        return None

    best_lbl = max(candidates, key=lambda item: item[0])[1]
    log.info(
        "Header instrument OCR on %s detected %r (abbr=%r, raw=%r)",
        Path(png_path).name,
        best_lbl.full_name,
        best_lbl.abbreviation,
        best_lbl.raw_ocr,
    )
    return best_lbl


def extract_instrument_labels(
    png_path: Path,
    staff_cys: Sequence[float],
    crop_x: int,
    median_gap: float,
    y_lo: float,
    y_hi: float,
    *,
    ocr_reader: Any = None,
    ocr_dir: Optional[Path] = None,
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]] = None,
) -> list[InstrumentLabel]:
    """Run left-margin OCR on ``png_path`` and map labels cleanly to each staff."""
    if not staff_cys:
        return []

    fallbacks = [
        InstrumentLabel(full_name=f"Part {i + 1}", abbreviation=f"P{i + 1}", is_fallback=True)
        for i in range(len(staff_cys))
    ]

    img = cv2.imread(str(png_path))
    if img is None:
        log.warning("Could not read %s for instrument OCR; using fallback part names", png_path)
        return fallbacks

    safe_crop_x = max(1, min(int(crop_x), img.shape[1]))
    margin = img[:, :safe_crop_x]
    log.info("Running left-margin OCR on %s (0..%d px, median_gap=%.1f px)", Path(png_path).name, safe_crop_x, median_gap)

    boxes_raw, txts_raw = _run_rapidocr_on_crop(
        margin, ocr_reader=ocr_reader, ocr_dir=ocr_dir, ocr_runner=ocr_runner
    )

    assigned: list[list[tuple[float, str]]] = [[] for _ in staff_cys]
    for box, text in zip(boxes_raw, txts_raw):
        clean_t = str(text).strip()
        if not clean_t:
            continue
        cy = float(sum(float(pt[1]) for pt in box)) / max(1, len(box))
        if cy < y_lo or cy > y_hi:
            log.debug("OCR skip outside Y band (y=%.1f): %r", cy, clean_t)
            continue
        if clean_t.isdigit() and (len(clean_t) == 1 or int(clean_t) > 12):
            log.debug("OCR skip numeric stray (y=%.1f): %r", cy, clean_t)
            continue
        low = clean_t.lower()
        if any(tok in low for tok in _BOILERPLATE_TOKENS):
            log.debug("OCR skip boilerplate (y=%.1f): %r", cy, clean_t)
            continue

        dists = [abs(cy - scy) for scy in staff_cys]
        best_idx = int(np.argmin(dists))
        dist = dists[best_idx]
        if dist <= 0.65 * max(1.0, float(median_gap)):
            assigned[best_idx].append((cy, clean_t))
        else:
            log.debug("OCR skip unmatched (y=%.1f, min_dist=%.1f): %r", cy, dist, clean_t)

    labels: list[InstrumentLabel] = []
    missing = 0
    for idx, items in enumerate(assigned):
        if not items:
            missing += 1
            lbl = fallbacks[idx]
            labels.append(lbl)
            log.debug("  staff[%02d] (cy=%.1f): <NONE> -> fallback %r / %r", idx, staff_cys[idx], lbl.full_name, lbl.abbreviation)
            continue
        items_sorted = sorted(items, key=lambda x: x[0])
        parts_txt = [clean_instrument_label(t) for _, t in items_sorted]
        combined = parts_txt[0]
        for nxt in parts_txt[1:]:
            if nxt.startswith("(") or combined.lower() in ("mallet", "mall."):
                combined = f"{combined} {nxt}"
            else:
                combined = f"{combined} / {nxt}"
        raw_joined = " | ".join(t for _, t in items_sorted)
        lbl = _label_from_cleaned_text(combined, raw_joined)
        labels.append(lbl)
        log.debug(
            "  staff[%02d] (cy=%.1f): raw=%r -> full=%r | abbr=%r%s",
            idx,
            staff_cys[idx],
            raw_joined,
            lbl.full_name,
            lbl.abbreviation,
            " (expanded)" if lbl.is_abbreviated_source else "",
        )

    log.info("Instrument OCR summary: %d/%d matched (%d fallback)", len(labels) - missing, len(labels), missing)
    return labels


def _label_quality_score(lbl: InstrumentLabel) -> tuple[int, int, int, int]:
    """Higher tuple means better label quality."""
    is_valid = 0 if lbl.is_fallback else 1
    is_good = 0 if looks_low_quality_label(lbl.full_name) else 1
    is_full_src = 0 if lbl.is_abbreviated_source else 1
    return (is_valid, is_good, is_full_src, len(lbl.full_name))


def _adopt_printed_sibling_abbreviation(
    cur: InstrumentLabel,
    siblings: Sequence[InstrumentLabel],
) -> Optional[str]:
    """Return a clean, matching printed abbreviation from continuation pages, if verified."""
    if cur.is_fallback or cur.is_abbreviated_source or looks_low_quality_label(cur.full_name):
        return None
    cur_res = resolve_instrument(cur.full_name)
    if cur_res.is_fallback_sound:
        return None

    has_in_key = bool(re.search(r"\bin\s+", cur.full_name, re.IGNORECASE))
    requires_slash = "/" in cur.full_name

    counts: Counter[str] = Counter()
    first_order: dict[str, int] = {}
    for order_idx, sib in enumerate(siblings):
        if not sib.is_abbreviated_source or sib.is_fallback or looks_low_quality_label(sib.full_name):
            continue
        abbr = sib.abbreviation.strip()
        if not abbr or re.search(r"\b[A-Za-z],\s", abbr) or re.search(r"[A-Za-z]\d+\.", abbr):
            continue
        if requires_slash and "/" not in abbr:
            continue
        expanded_abbr = expand_abbreviated_name(abbr)
        if expanded_abbr == abbr or not is_recognized_instrument_label(expanded_abbr):
            continue

        sib_res = resolve_instrument(sib.full_name)
        if sib_res.is_fallback_sound or sib_res.spec.key != cur_res.spec.key:
            continue
        if cur_res.part_designation is not None and sib_res.part_designation != cur_res.part_designation:
            continue
        if cur_res.written_key is not None and not has_in_key and sib_res.written_key != cur_res.written_key:
            continue

        counts[abbr] += 1
        first_order.setdefault(abbr, order_idx)

    if not counts:
        return None

    chosen = min(counts.keys(), key=lambda a: (-counts[a], len(a), first_order[a]))
    return chosen if chosen != cur.abbreviation else None


def consolidate_page_labels(pages_labels: Sequence[list[InstrumentLabel]]) -> list[InstrumentLabel]:
    """Select the richest label page, repair missing/garbled slots, and keep printed score abbreviations."""
    if not pages_labels:
        return []
    part_count = len(pages_labels[0])
    compatible = [pl for pl in pages_labels if len(pl) == part_count]
    if not compatible:
        return list(pages_labels[0])

    def _page_score(idx_pl: tuple[int, list[InstrumentLabel]]) -> tuple[int, int, int, int]:
        page_idx, pl = idx_pl
        good_count = sum(1 for lbl in pl if not lbl.is_fallback and not looks_low_quality_label(lbl.full_name))
        full_src_count = sum(1 for lbl in pl if not lbl.is_fallback and not lbl.is_abbreviated_source)
        total_len = sum(len(lbl.full_name) for lbl in pl if not lbl.is_fallback)
        return (good_count, full_src_count, total_len, -page_idx)

    best_idx, best_page = max(enumerate(compatible), key=_page_score)
    result = list(best_page)

    repaired = 0
    adopted_abbrs = 0
    for slot in range(part_count):
        cur = result[slot]
        if cur.is_fallback or looks_low_quality_label(cur.full_name):
            candidates = [pl[slot] for pl in compatible]
            best_cand = max(candidates, key=_label_quality_score)
            if _label_quality_score(best_cand) > _label_quality_score(cur):
                result[slot] = best_cand
                repaired += 1
                log.info(
                    "Repaired slot[%02d] label from %r to %r using sibling page",
                    slot,
                    cur.full_name,
                    best_cand.full_name,
                )
            continue

        printed_abbr = _adopt_printed_sibling_abbreviation(cur, [pl[slot] for pl in compatible])
        if printed_abbr is not None:
            result[slot] = InstrumentLabel(
                full_name=cur.full_name,
                abbreviation=printed_abbr,
                raw_ocr=cur.raw_ocr,
                is_fallback=cur.is_fallback,
                is_abbreviated_source=cur.is_abbreviated_source,
            )
            adopted_abbrs += 1
            log.debug(
                "Adopted printed score abbreviation for slot[%02d] (%r): %r -> %r",
                slot,
                cur.full_name,
                cur.abbreviation,
                printed_abbr,
            )

    log.info(
        "Consolidated instrument labels from page #%d/%d (%d slot(s) repaired, %d printed abbr(s) adopted)",
        best_idx + 1,
        len(compatible),
        repaired,
        adopted_abbrs,
    )
    return result
