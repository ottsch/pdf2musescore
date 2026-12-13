"""Unit tests for mid-page section/piece heading detection and validation."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import numpy as np

from pdf2musescore.rehearsal import PositionedRehearsal, RehearsalMark
from pdf2musescore.sections import (
    SectionHeading,
    _merge_title_ocr_boxes,
    _should_scan_inter_system_gap,
    apply_section_heading,
    detect_and_apply_page_sections,
    extract_section_title_in_band,
    has_section_heading,
    is_garbled_page_title,
    is_section_heading_direction,
    is_valid_section_title,
)


def _blank_img(w: int = 1600, h: int = 2200) -> np.ndarray:
    return np.full((h, w, 3), 255, dtype=np.uint8)


def test_is_section_heading_direction_and_has_section_heading():
    heading_dir = ET.fromstring(
        '<direction placement="above"><direction-type>'
        '<words font-weight="bold" font-size="14">2. I WILL NOT LEAVE THEE</words>'
        "</direction-type></direction>"
    )
    tempo_dir = ET.fromstring(
        '<direction placement="above"><direction-type>'
        '<words font-weight="bold" font-size="14">Allegro</words>'
        '</direction-type><sound tempo="120"/></direction>'
    )
    expr_dir = ET.fromstring(
        '<direction placement="above"><direction-type>'
        '<words font-style="italic">rit.</words>'
        "</direction-type></direction>"
    )
    reh_dir = ET.fromstring(
        '<direction placement="above"><direction-type>'
        '<rehearsal enclosure="square">5</rehearsal>'
        "</direction-type></direction>"
    )
    assert is_section_heading_direction(heading_dir) is True
    assert is_section_heading_direction(tempo_dir) is False
    assert is_section_heading_direction(expr_dir) is False
    assert is_section_heading_direction(reh_dir) is False
    assert is_section_heading_direction(ET.Element("note")) is False

    m1 = ET.Element("measure", number="1")
    m1.append(tempo_dir)
    assert has_section_heading(m1) is False
    m1.append(heading_dir)
    assert has_section_heading(m1) is True


def test_is_garbled_page_title():
    assert is_garbled_page_title("CHO  LR        )") is True
    assert is_garbled_page_title("CH  OR  AL  E") is True
    assert is_garbled_page_title("A  B  C  D") is True
    assert is_garbled_page_title("X Y Z W") is True
    assert is_garbled_page_title("1. CHRIST, THOU ART MY LIFE") is False
    assert is_garbled_page_title("SUITE II.") is False
    assert is_garbled_page_title("WEST SIDE STORY") is False
    assert is_garbled_page_title("W") is False
    assert is_garbled_page_title("") is False


def test_is_valid_section_title_filters_non_titles_and_keeps_real_headings():
    assert is_valid_section_title("2. I WILL NOT LEAVE THEE, JESUS") is True
    assert is_valid_section_title("3. CHRIST THE LORD, GOD'S ONLY SON") is True
    assert is_valid_section_title("FINAL CHORUS, “ST. MATTHEW PASSION” (BWV 244)") is True
    assert is_valid_section_title("FINAL CHORUS") is True
    assert is_valid_section_title("CHORALE PRELUDE: WE ALL BELIEVE IN ONE GOD (BWV 680)") is True
    assert is_valid_section_title("1. Allegro") is True
    assert is_valid_section_title("II. Courante") is True

    assert is_valid_section_title("") is False
    assert is_valid_section_title("40") is False
    assert is_valid_section_title("15") is False
    assert is_valid_section_title("A") is False
    assert is_valid_section_title("X" * 120) is False
    assert is_valid_section_title("(Meinen Jesum lass' ich nicht)") is False
    assert is_valid_section_title("CHO  LR        )") is False

    assert is_valid_section_title("Copyright 1991 by Southern Music Company") is False
    assert is_valid_section_title("All rights reserved.") is False
    assert is_valid_section_title("B-474") is False

    assert is_valid_section_title("Allegro") is False
    assert is_valid_section_title("Andante maestoso") is False
    assert is_valid_section_title("rit.") is False
    assert is_valid_section_title("rall. al fine") is False
    assert is_valid_section_title("D.S. al Fine") is False
    assert is_valid_section_title("FINE") is False
    assert is_valid_section_title("Alleluia") is False
    assert is_valid_section_title("simile") is False
    assert is_valid_section_title("2nd time only") is False
    assert is_valid_section_title("arco") is False
    assert is_valid_section_title("arço") is False
    assert is_valid_section_title("pizz.") is False
    assert is_valid_section_title("pizzicato") is False
    assert is_valid_section_title("sempre pizz.") is False
    assert is_valid_section_title("Sostenuto.") is False
    assert is_valid_section_title("Piu animato.") is False
    assert is_valid_section_title("espr.") is False
    assert is_valid_section_title("appassionato") is False
    assert is_valid_section_title("scherzando") is False

    assert is_valid_section_title("Baritone T.C.", part_names_lower=["", "baritone"]) is False
    assert is_valid_section_title("Baritone", part_names_lower=["baritone"]) is False
    assert is_valid_section_title("Trombone", part_names_lower=["piano"]) is False


def test_merge_title_ocr_boxes_and_gap_gate():
    boxes = [
        [[180, 20], [520, 20], [520, 60], [180, 60]],
        [[545, 22], [900, 22], [900, 58], [545, 58]],
        [[120, 90], [450, 90], [450, 114], [120, 114]],
    ]
    txts = ["2. I WILL NOT", "LEAVE THEE, JESUS", "(Meinen Jesum)"]
    merged = _merge_title_ocr_boxes(boxes, txts)
    assert len(merged) == 2
    assert merged[0][4] == "2. I WILL NOT LEAVE THEE, JESUS"
    assert merged[1][4] == "(Meinen Jesum)"
    assert _merge_title_ocr_boxes(boxes, [" ", " ", " "]) == []

    assert _should_scan_inter_system_gap(180.0, 90.0, 90.0, 60.0, has_structural_boundary=False) is True
    assert _should_scan_inter_system_gap(95.0, 90.0, 90.0, 60.0, has_structural_boundary=False) is False
    assert _should_scan_inter_system_gap(95.0, 90.0, 90.0, 60.0, has_structural_boundary=True) is True
    assert _should_scan_inter_system_gap(60.0, 90.0, 90.0, 60.0, has_structural_boundary=True) is False


def test_extract_section_title_in_band_edge_cases():
    img = _blank_img(1600, 1200)

    # Too narrow band -> None
    assert extract_section_title_in_band(img, 400, 410, ocr_runner=lambda _c: ([], [])) is None
    # Empty OCR result -> None
    assert extract_section_title_in_band(img, 400, 600, ocr_runner=lambda _c: ([], [])) is None

    # All excluded -> None
    assert (
        extract_section_title_in_band(
            img,
            400,
            600,
            sys_min_x=160.0,
            sys_max_x=1440.0,
            avg_h=60.0,
            exclude_boxes=[(450.0, 430.0, 1150.0, 468.0)],
            ocr_runner=lambda _c: (
                [[[450, 50], [1150, 50], [1150, 88], [450, 88]]],
                ["2. I WILL NOT LEAVE THEE, JESUS"],
            ),
        )
        is None
    )

    def _ocr_mixed(_crop):
        return (
            [
                # Too small font height (< 16px)
                [[600, 60], [900, 60], [900, 70], [600, 70]],
                # Note/fermata bleed hugging top edge of band (page_top < 400 + 4.8)
                [[600, 21], [900, 21], [900, 45], [600, 45]],
                # Note/fermata bleed hugging bottom edge (page_bot > 600 - 6)
                [[600, 185], [900, 185], [900, 218], [600, 218]],
                # Left-aligned tempo -> rejected by centering & tempo check
                [[170, 145], [320, 145], [320, 175], [170, 175]],
                # Boxed rehearsal "40" at center -> excluded & rejected
                [[770, 140], [830, 140], [830, 175], [770, 175]],
                # Parenthesized subtitle -> rejected (primary title only)
                [[580, 100], [1020, 100], [1020, 128], [580, 128]],
                # Centered primary title
                [[450, 50], [1150, 50], [1150, 88], [450, 88]],
            ],
            [
                "TINY TEXT",
                "BLEED TOP",
                "BLEED BOT",
                "Andante",
                "40",
                "(Meinen Jesum lass' ich nicht)",
                "2. I WILL NOT LEAVE THEE, JESUS",
            ],
        )

    res = extract_section_title_in_band(
        img,
        400,
        600,
        sys_min_x=160.0,
        sys_max_x=1440.0,
        avg_h=60.0,
        exclude_boxes=[(770.0, 520.0, 830.0, 555.0)],
        ocr_runner=_ocr_mixed,
        source_name="page_001.png",
    )
    assert isinstance(res, SectionHeading)
    assert res.title == "2. I WILL NOT LEAVE THEE, JESUS"
    assert 425.0 <= res.y_top <= 435.0

    # Only non-valid lines -> None
    assert (
        extract_section_title_in_band(
            img,
            400,
            600,
            sys_min_x=160.0,
            sys_max_x=1440.0,
            avg_h=60.0,
            ocr_runner=lambda _c: (
                [[[650, 70], [950, 70], [950, 105], [650, 105]]],
                ["(Subtitle only)"],
            ),
        )
        is None
    )

    # Blank white image without ocr_runner short-circuits via ink check
    assert (
        extract_section_title_in_band(
            img, 400, 600, sys_min_x=160.0, sys_max_x=1440.0, avg_h=60.0
        )
        is None
    )


def test_apply_section_heading_and_detect_and_apply_page_sections():
    # Degenerate inputs
    assert detect_and_apply_page_sections(_blank_img(), ET.Element("score-partwise"), []) == []
    assert detect_and_apply_page_sections(_blank_img(), ET.Element("score-partwise"), [(0, 100, 50, 100)]) == []
    assert apply_section_heading(ET.Element("score-partwise"), "Title", measure_index=0) is False

    xml = """<score-partwise version="4.0">
      <work><work-title>CHO  LR        )</work-title></work>
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1"><attributes><key><fifths>1</fifths></key></attributes><note/></measure>
        <measure number="2"><note/><barline location="right"><bar-style>light-heavy</bar-style></barline></measure>
        <measure number="3"><print new-system="yes"/><attributes><key><fifths>2</fifths></key></attributes><note/></measure>
        <measure number="4"><note/></measure>
        <measure number="5"><print new-system="yes"/><note/></measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(xml)
    img = _blank_img(1600, 2200)
    sys_boxes = [
        (160.0, 1440.0, 260.0, 320.0),   # top-of-page band [0..256)
        (160.0, 1440.0, 520.0, 580.0),   # gap = 200 (wide + light-heavy/key change -> scanned)
        (160.0, 1440.0, 670.0, 730.0),   # gap = 90 (normal continuation -> NOT scanned)
    ]

    calls: list[int] = []

    def _ocr(crop):
        calls.append(crop.shape[0])
        if len(calls) == 1:
            return (
                [[[320, 80], [1280, 80], [1280, 120], [320, 120]]],
                ["CHORALE PRELUDE: I CALL TO THEE (BWV 639)"],
            )
        return (
            [[[420, 70], [1180, 70], [1180, 110], [420, 110]]],
            ["2. I WILL NOT LEAVE THEE, JESUS"],
        )

    reh_0 = [PositionedRehearsal(RehearsalMark("5", "square"), 200, 240, 210, 245, 0.05)]
    section_sys = detect_and_apply_page_sections(
        img,
        root,
        sys_boxes,
        avg_h=60.0,
        part_names_lower=["baritone"],
        boxed_rehearsals_by_sys=[reh_0, [], []],
        ocr_runner=_ocr,
        source_name="page_001.png",
    )

    assert len(calls) == 2
    assert section_sys == [1]
    assert root.findtext("./work/work-title") == "CHORALE PRELUDE: I CALL TO THEE (BWV 639)"

    m3 = root.findall("./part/measure")[2]
    assert has_section_heading(m3) is True
    assert m3.findtext("./direction/direction-type/words") == "2. I WILL NOT LEAVE THEE, JESUS"
    # Idempotent apply_section_heading
    assert apply_section_heading(root, "Duplicate", measure_index=2) is False
    assert apply_section_heading(root, "", measure_index=4) is False
    assert apply_section_heading(root, "Out of range", measure_index=99) is False

    # Single-system page with clean movement-title does not trigger top-title OCR
    single_xml = """<score-partwise><movement-title>SUITE II.</movement-title>
      <part id="P1"><measure number="1"><note/></measure></part></score-partwise>"""
    single_root = ET.fromstring(single_xml)
    ocr_called = {"n": 0}
    assert (
        detect_and_apply_page_sections(
            img,
            single_root,
            [(160.0, 1440.0, 260.0, 320.0)],
            ocr_runner=lambda _c: (ocr_called.__setitem__("n", ocr_called["n"] + 1) or ([], [])),
        )
        == []
    )
    assert ocr_called["n"] == 0
