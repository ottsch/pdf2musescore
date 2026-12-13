"""Mid-page section/piece heading OCR detection, validation, and MusicXML injection."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

import cv2
import numpy as np

from .tempo import _overlaps_excluded_box, parse_expression_tokens, parse_tempo_text

log = logging.getLogger(__name__)

_SECTION_BAR_STYLES = frozenset({"light-light", "heavy-heavy", "light-heavy"})

_NUMBERED_PREFIX_RE = re.compile(r"^(?:\d{1,3}[\.\)]\s+|[IVXLCDM]+\.\s+)")

_TITLE_BOILERPLATE_RE = re.compile(
    r"\b(?:copyright|all\s+rights\s+reserved|printed\s+in|international\s+copyright|"
    r"southern\s+music|page\s+\d+|edition|full\s+score|conductor)\b",
    re.IGNORECASE,
)

_CATALOG_CODE_RE = re.compile(r"^(?:[A-Z]{1,3}-?\d{2,5}|-?\d{3,5})$")

_NON_TITLE_CUE_RE = re.compile(
    r"^(?:"
    r"fine|d\.?\s*s\.?(?:\s+al\s+(?:fine|coda))?|d\.?\s*c\.?(?:\s+al\s+(?:fine|coda))?|"
    r"al\s+(?:fine|coda)|to\s+coda|coda|segno|dal\s+segno|da\s+capo|"
    r"simile|sim\.|tacet|solo|tutti|one|all|attacca|v\.?\s*s\.?|"
    r"alleluia|amen|"
    r"(?:1st|2nd|first|second)\s+time\s+only|"
    r"dim\.?|cresc\.?|decresc\.?|rall\.?(?:\s+al\s+fine)?|rit\.?(?:\s+al\s+fine)?|"
    r"accel\.?|espr\.?|espress\.?|espressivo|cantabile|dolce|appassionato|scherzando|maestoso|"
    r"legato|staccato|marcato|poco\s+a\s+poco|a\s+tempo|subito|"
    r"(?:sempre\s+|poc{1,2}o\s+)?(?:pizzicato|pizz\.{0,3}|ar[cç]o\.?)"
    r")[\.\!\:\;]*$",
    re.IGNORECASE,
)

_FORM_TITLE_WORDS_RE = re.compile(
    r"\b(?:chorus|chorale|prelude|fugue|aria|finale|overture|suite|sonata|"
    r"symphony|concerto|march|hymn|anthem|motet|mass|psalm|passion|"
    r"interlude|postlude|fantasia|toccata|invention|partita|canon|ricercar|"
    r"etude|study|variation|variations|movement|nocturne|serenade|elegy|romance)\b",
    re.IGNORECASE,
)

_RUNNING_PART_QUALIFIER_RE = re.compile(
    r"^(?:t\.?\s*c\.?|b\.?\s*c\.?|in\s+[a-g](?:b|#|\s*flat|\s*sharp)?|\d{1,2}|[ivx]{1,4})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SectionHeading:
    """Detected centered section or movement heading above a system."""

    title: str
    raw_ocr: str
    x_left: float
    x_right: float
    y_top: float
    y_bottom: float
    score: float = 0.0


def is_section_heading_direction(direction: ET.Element) -> bool:
    """Return True if ``direction`` is a MusicXML section/movement heading injected by ``_mark_movement_start`` or ``apply_section_heading``."""
    if direction.tag != "direction":
        return False
    if (
        direction.find(".//metronome") is not None
        or direction.find(".//sound[@tempo]") is not None
        or direction.find(".//rehearsal") is not None
        or direction.find(".//dynamics") is not None
    ):
        return False
    for w_el in direction.findall("./direction-type/words"):
        if (
            w_el.get("font-weight") == "bold"
            and w_el.get("font-size") == "14"
            and (w_el.text or "").strip()
        ):
            return True
    return False


def has_section_heading(measure: ET.Element) -> bool:
    """Return True if ``measure`` carries a direct section heading ``<direction>``."""
    return any(is_section_heading_direction(d) for d in measure.findall("direction"))


def is_garbled_page_title(text: str) -> bool:
    """Return True when a page-top OCR title looks severely fragmented or unbalanced (e.g. ``'CHO  LR        )'``)."""
    raw = (text or "").strip()
    if not raw:
        return False

    if raw.count("(") != raw.count(")"):
        if re.search(r"\s{2,}", raw) or raw.endswith(")") or raw.startswith("("):
            return True

    multi_gaps = re.findall(r"\s{2,}", raw)
    if any(len(g) >= 4 for g in multi_gaps):
        return True

    if len(multi_gaps) >= 2:
        tokens = [t for t in raw.split() if t]
        short_alpha = sum(1 for t in tokens if t.isalpha() and len(t) <= 3)
        if tokens and short_alpha >= max(2, len(tokens) - 1):
            return True

    tokens = [t for t in raw.split() if t]
    if len(tokens) >= 4:
        single_chars = sum(1 for t in tokens if len(t) == 1 and t.lower() not in ("a", "i"))
        if single_chars / len(tokens) >= 0.5:
            return True

    return False


def _matches_running_part_name(cleaned: str, part_names_lower: set[str]) -> bool:
    low = cleaned.lower().rstrip(".:")
    if low in part_names_lower:
        return True
    for pname in part_names_lower:
        if not pname:
            continue
        if low.startswith(pname + " "):
            tail = low[len(pname) :].strip().rstrip(".:")
            if _RUNNING_PART_QUALIFIER_RE.match(tail):
                return True
    return False


def is_valid_section_title(
    text: str,
    *,
    part_names_lower: Iterable[str] = (),
) -> bool:
    """Validate whether an OCR line represents a genuine primary piece/section heading."""
    raw = (text or "").strip()
    if not raw or is_garbled_page_title(raw):
        return False

    cleaned = re.sub(r"\s+", " ", raw).strip()
    if not cleaned or len(cleaned) > 110:
        return False

    alpha_count = sum(1 for ch in cleaned if ch.isalpha())
    if alpha_count < 3:
        return False

    if cleaned.startswith("(") and cleaned.endswith(")"):
        return False

    if _TITLE_BOILERPLATE_RE.search(cleaned) or _CATALOG_CODE_RE.match(cleaned):
        return False

    if _NON_TITLE_CUE_RE.match(cleaned):
        return False

    is_numbered = bool(_NUMBERED_PREFIX_RE.match(cleaned))

    if not is_numbered:
        if parse_tempo_text(cleaned) is not None:
            return False
        if parse_expression_tokens(cleaned, include_techniques=True):
            return False

    part_set = {str(p).strip().lower().rstrip(".:") for p in part_names_lower if p and str(p).strip()}
    if part_set and _matches_running_part_name(cleaned, part_set):
        return False

    if not is_numbered and len(cleaned.split()) <= 4 and not _FORM_TITLE_WORDS_RE.search(cleaned):
        from .fullscore.instruments import is_recognized_instrument_label

        if is_recognized_instrument_label(cleaned):
            return False

    return True


def _merge_title_ocr_boxes(
    boxes: Sequence[Any],
    txts: Sequence[str],
) -> list[tuple[float, float, float, float, str]]:
    """Merge horizontally adjacent OCR fragments on the same title line."""
    items: list[tuple[float, float, float, float, str]] = []
    for box, text in zip(boxes, txts):
        clean_t = str(text).strip()
        if not clean_t:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        items.append((min(xs), min(ys), max(xs), max(ys), clean_t))

    merged: list[list[Any]] = []
    for left, top, right, bottom, text in sorted(items, key=lambda it: (it[0], it[1])):
        cur_h = max(1.0, bottom - top)
        for prev in merged:
            prev_h = max(1.0, prev[3] - prev[1])
            y_overlap = min(prev[3], bottom) - max(prev[1], top)
            x_gap = left - prev[2]
            min_h = min(prev_h, cur_h)
            max_h = max(prev_h, cur_h)
            if y_overlap > 0.45 * min_h and -0.35 * min_h <= x_gap <= 1.5 * max_h:
                prev[0] = min(prev[0], left)
                prev[1] = min(prev[1], top)
                prev[2] = max(prev[2], right)
                prev[3] = max(prev[3], bottom)
                prev[4] = f"{prev[4]} {text}"
                break
        else:
            merged.append([left, top, right, bottom, text])

    return sorted(
        ((float(m[0]), float(m[1]), float(m[2]), float(m[3]), str(m[4])) for m in merged),
        key=lambda item: (item[1], item[0]),
    )


def _should_scan_inter_system_gap(
    gap_px: float,
    min_gap: float,
    median_gap: float,
    avg_h: float,
    *,
    has_structural_boundary: bool,
) -> bool:
    """Return True when an inter-system gap is wide enough or structurally bounded to host a new piece title."""
    del median_gap  # Kept in signature for caller symmetry/diagnostics
    if gap_px >= max(1.9 * avg_h, 1.28 * min_gap):
        return True
    if has_structural_boundary and gap_px >= 1.35 * avg_h:
        return True
    return False


def extract_section_title_in_band(
    img: np.ndarray,
    y_top: int,
    y_bot: int,
    *,
    sys_min_x: float = 0.0,
    sys_max_x: float = 0.0,
    avg_h: float = 60.0,
    part_names_lower: Iterable[str] = (),
    exclude_boxes: Sequence[tuple[float, float, float, float]] = (),
    ocr_reader: Any = None,
    ocr_dir: Optional[Path] = None,
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]] = None,
    source_name: str = "",
) -> Optional[SectionHeading]:
    """Scan vertical band ``[y_top, y_bot)`` for a centered primary section/piece heading."""
    h_px, w_px = img.shape[:2]
    y0 = max(0, int(y_top))
    y1 = min(h_px, int(y_bot))
    band_h = y1 - y0
    if band_h < 20 or w_px < 40:
        return None

    has_sys_span = sys_max_x > sys_min_x + 20.0
    x_left_bound = float(sys_min_x) if has_sys_span else 0.0
    x_right_bound = float(sys_max_x) if has_sys_span else float(w_px)
    sys_w = max(40.0, x_right_bound - x_left_bound)
    sys_cx = 0.5 * (x_left_bound + x_right_bound)

    if ocr_runner is None:
        ix0 = max(0, int(x_left_bound))
        ix1 = min(w_px, int(x_right_bound))
        sub = img[y0:y1, ix0:ix1] if ix1 > ix0 else img[y0:y1, :]
        gray_sub = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY) if sub.ndim == 3 else sub
        if int((gray_sub < 210).sum()) < 60:
            return None

    from .fullscore.instruments import _run_rapidocr_on_crop

    crop = img[y0:y1, :]
    pad_y = 20
    pad_val: Any = 255 if crop.ndim == 2 else (255,) * crop.shape[2]
    padded = cv2.copyMakeBorder(crop, pad_y, pad_y, 0, 0, cv2.BORDER_CONSTANT, value=pad_val)

    boxes_raw, txts_raw = _run_rapidocr_on_crop(
        padded,
        ocr_reader=ocr_reader,
        ocr_dir=ocr_dir,
        ocr_runner=ocr_runner,
    )
    if not boxes_raw or not txts_raw:
        return None

    # Shift padded Y coordinates back into band-local coordinates (same frame expected by _overlaps_excluded_box)
    adj_boxes: list[list[list[float]]] = []
    adj_txts: list[str] = []
    for box, txt in zip(boxes_raw, txts_raw):
        shifted = [[float(pt[0]), float(pt[1]) - pad_y] for pt in box]
        if exclude_boxes and _overlaps_excluded_box(shifted, y0, exclude_boxes):
            continue
        adj_boxes.append(shifted)
        adj_txts.append(str(txt))

    if not adj_boxes:
        return None

    merged = _merge_title_ocr_boxes(adj_boxes, adj_txts)
    min_font_h = max(16.0, 0.24 * float(avg_h))
    max_center_offset = 0.18 * sys_w
    eff_max_h = max([b - t for _l, t, _r, b, _txt in merged] + [1.0])

    candidates: list[SectionHeading] = []
    for left, top, right, bottom, raw_txt in merged:
        box_h = float(bottom - top)
        if box_h < min_font_h:
            continue
        page_top = float(y0 + top)
        page_bot = float(y0 + bottom)
        # Reject notehead/fermata bleed hugging the previous staff or top of the target staff
        if y0 > 0 and band_h > 2.2 * float(avg_h) and page_top < float(y0) + 0.08 * float(avg_h):
            continue
        if y0 > 0 and page_bot > float(y1) - 0.10 * float(avg_h):
            continue

        cx = 0.5 * float(left + right)
        center_offset = abs(cx - sys_cx)
        if center_offset > max_center_offset:
            continue

        cleaned = re.sub(r"\s+", " ", raw_txt).strip()
        if not is_valid_section_title(cleaned, part_names_lower=part_names_lower):
            continue

        height_score = box_h / eff_max_h
        center_score = max(0.0, 1.0 - center_offset / (0.5 * sys_w))
        numbered_bonus = 0.20 if _NUMBERED_PREFIX_RE.match(cleaned) else 0.0
        alpha_chars = [c for c in cleaned if c.isalpha()]
        upper_ratio = (
            sum(1 for c in alpha_chars if c.isupper()) / float(len(alpha_chars))
            if alpha_chars
            else 0.0
        )
        upper_bonus = 0.15 if upper_ratio >= 0.70 else 0.0
        total_score = 0.55 * height_score + 0.45 * center_score + numbered_bonus + upper_bonus

        candidates.append(
            SectionHeading(
                title=cleaned,
                raw_ocr=raw_txt,
                x_left=float(left),
                x_right=float(right),
                y_top=page_top,
                y_bottom=page_bot,
                score=total_score,
            )
        )

    if not candidates:
        log.debug(
            "Section OCR on %s (y=%d..%d): no centered primary title found among %d box(es)",
            source_name or "image",
            y0,
            y1,
            len(merged),
        )
        return None

    best = max(candidates, key=lambda c: (c.score, -c.y_top))
    log.info(
        "Section OCR on %s (y=%d..%d) detected heading %r (score=%.2f, h=%.1f)",
        source_name or "image",
        y0,
        y1,
        best.title,
        best.score,
        best.y_bottom - best.y_top,
    )
    return best


def apply_section_heading(
    root: ET.Element,
    title: str,
    *,
    measure_index: int,
) -> bool:
    """Inject a centered-style bold section heading ``<direction>`` into the first part at ``measure_index``."""
    clean_title = (title or "").strip()
    if not clean_title:
        return False
    first_part = root.find("part")
    if first_part is None:
        return False
    measures = first_part.findall("measure")
    if measure_index < 0 or measure_index >= len(measures):
        return False
    measure = measures[measure_index]
    if has_section_heading(measure):
        return False

    direction = ET.Element("direction", {"placement": "above"})
    dt = ET.SubElement(direction, "direction-type")
    words = ET.SubElement(dt, "words", {"font-weight": "bold", "font-size": "14"})
    words.text = clean_title

    insert_pos = 0
    for idx, child in enumerate(list(measure)):
        if child.tag in ("print", "attributes"):
            insert_pos = idx + 1
        else:
            break
    measure.insert(insert_pos, direction)
    log.info(
        "Injected section heading %r into %s measure %s",
        clean_title,
        first_part.get("id", "P1"),
        measure.get("number", str(measure_index + 1)),
    )
    return True


def _partition_measures_by_system(measures: Sequence[ET.Element]) -> list[list[int]]:
    if not measures:
        return []
    systems: list[list[int]] = [[0]]
    for mi in range(1, len(measures)):
        pr = measures[mi].find("print")
        if pr is not None and pr.get("new-system") == "yes":
            systems.append([mi])
        else:
            systems[-1].append(mi)
    return systems


def _is_structural_system_boundary(measures: Sequence[ET.Element], measure_idx: int) -> bool:
    if measure_idx <= 0 or measure_idx >= len(measures):
        return False
    cur_m = measures[measure_idx]
    if cur_m.find("./attributes/key") is not None or cur_m.find("./attributes/time") is not None:
        return True
    prev_m = measures[measure_idx - 1]
    for bl in prev_m.findall("barline"):
        if bl.find("repeat") is not None:
            return True
        style = (bl.findtext("bar-style") or "").strip().lower()
        if style in _SECTION_BAR_STYLES:
            return True
    return False


def _replace_garbled_top_title(
    img: np.ndarray,
    root: ET.Element,
    sys0_box: tuple[float, float, float, float],
    *,
    avg_h: float,
    part_names_lower: set[str],
    exclude_boxes: Sequence[tuple[float, float, float, float]],
    ocr_reader: Any,
    ocr_dir: Optional[Path],
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]],
    source_name: str,
) -> None:
    title_el = root.find("./work/work-title")
    if title_el is None or not (title_el.text or "").strip():
        title_el = root.find("movement-title")
    if title_el is None or not (title_el.text or "").strip():
        return

    cur_title = title_el.text.strip()
    if not is_garbled_page_title(cur_title):
        return

    sx0, sx1, sy0, _sy1 = sys0_box
    recovered = extract_section_title_in_band(
        img,
        0,
        max(0, int(sy0) - 4),
        sys_min_x=sx0,
        sys_max_x=sx1,
        avg_h=avg_h,
        part_names_lower=part_names_lower,
        exclude_boxes=exclude_boxes,
        ocr_reader=ocr_reader,
        ocr_dir=ocr_dir,
        ocr_runner=ocr_runner,
        source_name=source_name,
    )
    if recovered is not None:
        log.info(
            "Replaced garbled top title %r with %r on %s",
            cur_title,
            recovered.title,
            source_name or "image",
        )
        title_el.text = recovered.title


def detect_and_apply_page_sections(
    img: np.ndarray,
    root: ET.Element,
    sys_boxes: Sequence[tuple[float, float, float, float]],
    *,
    avg_h: float = 60.0,
    part_names_lower: Iterable[str] = (),
    boxed_rehearsals_by_sys: Sequence[Sequence[Any]] = (),
    exclude_boxes_by_sys: Sequence[Sequence[tuple[float, float, float, float]]] = (),
    ocr_reader: Any = None,
    ocr_dir: Optional[Path] = None,
    ocr_runner: Optional[Callable[[np.ndarray], tuple[Sequence[Any], Sequence[str]]]] = None,
    source_name: str = "",
) -> list[int]:
    """Detect mid-page section/piece headings (and repair garbled page-top titles) on a single MusicXML page."""
    if not sys_boxes:
        return []
    first_part = root.find("part")
    if first_part is None:
        return []
    measures = first_part.findall("measure")
    systems = _partition_measures_by_system(measures)
    if not systems:
        return []

    part_set = {str(p).strip().lower() for p in part_names_lower if p and str(p).strip()}

    # Top-of-page garbled title recovery
    top_excludes: list[tuple[float, float, float, float]] = []
    if exclude_boxes_by_sys and len(exclude_boxes_by_sys) > 0:
        top_excludes.extend(exclude_boxes_by_sys[0])
    elif boxed_rehearsals_by_sys and len(boxed_rehearsals_by_sys) > 0:
        for pr in boxed_rehearsals_by_sys[0]:
            top_excludes.append((float(pr.x_left), float(pr.y_top), float(pr.x_right), float(pr.y_bottom)))

    _replace_garbled_top_title(
        img,
        root,
        sys_boxes[0],
        avg_h=avg_h,
        part_names_lower=part_set,
        exclude_boxes=top_excludes,
        ocr_reader=ocr_reader,
        ocr_dir=ocr_dir,
        ocr_runner=ocr_runner,
        source_name=source_name,
    )

    n_sys = min(len(sys_boxes), len(systems))
    if n_sys < 2:
        return []

    gaps = [float(sys_boxes[i][2]) - float(sys_boxes[i - 1][3]) for i in range(1, len(sys_boxes))]
    min_gap = min(gaps) if gaps else 0.0
    median_gap = float(np.median(gaps)) if gaps else 0.0

    section_sys_indices: list[int] = []
    for s_idx in range(1, n_sys):
        sx0, sx1, sy0, _sy1 = sys_boxes[s_idx]
        prev_bot = float(sys_boxes[s_idx - 1][3])
        gap_px = float(sy0) - prev_bot
        sys_first_m = systems[s_idx][0]
        is_boundary = _is_structural_system_boundary(measures, sys_first_m)
        if not _should_scan_inter_system_gap(
            gap_px,
            min_gap,
            median_gap,
            avg_h,
            has_structural_boundary=is_boundary,
        ):
            continue

        excludes: list[tuple[float, float, float, float]] = []
        if s_idx < len(exclude_boxes_by_sys):
            excludes.extend(exclude_boxes_by_sys[s_idx])
        elif s_idx < len(boxed_rehearsals_by_sys):
            for pr in boxed_rehearsals_by_sys[s_idx]:
                excludes.append((float(pr.x_left), float(pr.y_top), float(pr.x_right), float(pr.y_bottom)))

        heading = extract_section_title_in_band(
            img,
            int(prev_bot) + 4,
            int(sy0) - 4,
            sys_min_x=sx0,
            sys_max_x=sx1,
            avg_h=avg_h,
            part_names_lower=part_set,
            exclude_boxes=excludes,
            ocr_reader=ocr_reader,
            ocr_dir=ocr_dir,
            ocr_runner=ocr_runner,
            source_name=source_name,
        )
        if heading is None:
            continue

        if apply_section_heading(root, heading.title, measure_index=sys_first_m):
            section_sys_indices.append(s_idx)

    return section_sys_indices
