from __future__ import annotations

from types import SimpleNamespace
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from pdf2musescore.rehearsal import PositionedRehearsal, RehearsalMark
from pdf2musescore.tempo import (
    MarkingKind,
    PositionedTempo,
    TempoMarking,
    TempoTracker,
    apply_tempo_marking,
    classify_expression_kind,
    detect_staff_barlines,
    extract_system_band_annotations,
    extract_techniques_below_system,
    extract_tempo_markings_in_band,
    map_range_tempos_to_measures,
    map_system_tempos_to_measures,
    parse_band_line_spans,
    parse_expression_tokens,
    parse_tempo_text,
)


@pytest.mark.parametrize(
    "raw,exp_text,exp_bpm,exp_unit,exp_dot",
    [
        ("Adagio affetuoso= 72", "Adagio affetuoso", 72, "quarter", False),
        ("Andante= 84", "Andante", 84, "quarter", False),
        ("Andante moderato (J=s4)", "Andante moderato", 84, "quarter", False),
        ("Andante moderato (J=,84)", "Andante moderato", 84, "quarter", False),
        ("5 Andante moderato (J= 84)", "Andante moderato", 84, "quarter", False),
        ("Allegro (q = 120)", "Allegro", 120, "quarter", False),
        ("Moderato ♩. = 66", "Moderato", 66, "quarter", True),
        ("Andante h = 58", "Andante", 58, "half", False),
        ("Presto e = 180", "Presto", 180, "eighth", False),
        ("= 120", "", 120, "quarter", False),
        ("BPM 108", "", 108, "quarter", False),
        ("120 BPM", "", 120, "quarter", False),
        ("M.M. 96", "", 96, "quarter", False),
        ("ca. = 104", "", 104, "quarter", False),
        ("With energy = 132", "With energy", 132, "quarter", False),
        ("Allegro ma non troppo", "Allegro ma non troppo", None, "quarter", False),
        ("Allegro (in t) alla Spagnola", "Allegro (in 1) alla Spagnola", None, "quarter", False),
        ("Allegro (in 1) alla Spagnola", "Allegro (in 1) alla Spagnola", None, "quarter", False),
        ("Andante moderato (J=??)", "Andante moderato", None, "quarter", False),
        ("Andante cantabile", "Andante cantabile", None, "quarter", False),
        ("Largo", "Largo", None, "quarter", False),
        ("Slowly", "Slowly", None, "quarter", False),
        ("0 d=76", "", 76, "quarter", False),
        ("₀ = 72", "", 72, "quarter", False),
        ("Meno mosso • = 69", "Meno mosso", 69, "quarter", False),
        ("A Tempo • = 76", "A Tempo", 76, "quarter", False),
        ("E Jig • = 152", "Jig", 152, "quarter", False),
        ("P Andante appassionato = 76", "Andante appassionato", 76, "quarter", False),
        ("N A Tempo (in 2)", "A Tempo (in 2)", None, "quarter", False),
        ("Poco meno mosso ₀ d=72", "Poco meno mosso", 72, "quarter", False),
        ("Sostenuto.", "Sostenuto", None, "quarter", False),
        ("Piu animato.", "Piu animato", None, "quarter", False),
        ("Più animato", "Più animato", None, "quarter", False),
        ("Poco più animato", "Poco più animato", None, "quarter", False),
        ("Animato", "Animato", None, "quarter", False),
        ("Andante appassionato", "Andante appassionato", None, "quarter", False),
        ("Allegro scherzando", "Allegro scherzando", None, "quarter", False),
    ],
)
def test_parse_tempo_text_valid(raw, exp_text, exp_bpm, exp_unit, exp_dot):
    res = parse_tempo_text(raw)
    assert res is not None
    assert res.text == exp_text
    assert res.bpm == exp_bpm
    assert res.beat_unit == exp_unit
    assert res.beat_unit_dot is exp_dot


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "Prélude.",
        "SUITE II.",
        "Air",
        "dolce",
        "molto cantabile",
        "Bert APPERMONT",
        "Full score CONCERT BAND",
        "Copyright 2005 Edition",
        "64",
        "= 5",
        "= 15",
        "= 999",
        "= abc",
        "BPM 300",
        "Allegro ma non troppo con molto fuoco e passione sempre accelerando",
        "Allegro 123",
        "Allegro ma non troppo davvero molto subito",
    ],
)
def test_parse_tempo_text_rejects_non_tempo(raw):
    assert parse_tempo_text(raw) is None


def test_tempo_marking_quarter_bpm_and_serialization():
    assert TempoMarking(text="Adagio affetuoso", bpm=72).quarter_bpm() == 72
    assert TempoMarking(bpm=66, beat_unit="quarter", beat_unit_dot=True).quarter_bpm() == 99
    assert TempoMarking(bpm=58, beat_unit="half").quarter_bpm() == 116
    assert TempoMarking(bpm=60, beat_unit="half", beat_unit_dot=True).quarter_bpm() == 180
    assert TempoMarking(bpm=180, beat_unit="eighth").quarter_bpm() == 90
    assert TempoMarking(bpm=40, beat_unit="whole").quarter_bpm() == 160
    assert TempoMarking(text="Allegro ma non troppo").quarter_bpm() == 132
    assert TempoMarking(text="Andante moderato").quarter_bpm() == 84
    assert TempoMarking(text="A tempo").quarter_bpm() is None
    assert TempoMarking().quarter_bpm() is None

    tm = TempoMarking(text="Allegro", bpm=120, beat_unit="quarter", beat_unit_dot=False, raw_ocr="Allegro = 120")
    assert tm.kind == MarkingKind.TEMPO
    d = tm.to_dict()
    assert d["kind"] == "tempo"
    assert TempoMarking.from_dict(d) == tm
    assert TempoMarking.from_dict(None) is None
    assert TempoMarking.from_dict({}) is None
    assert TempoMarking.from_dict({"text": "Largo", "bpm": "bad", "beat_unit": "weird"}) == TempoMarking(
        text="Largo", bpm=None, beat_unit="quarter", beat_unit_dot=False, raw_ocr=""
    )
    # MarkingKind classification, string coercion, invalid fallback, and legacy sidecar compatibility
    assert classify_expression_kind("rit.") == MarkingKind.TEMPO_MODIFIER
    assert classify_expression_kind("poco accel.") == MarkingKind.TEMPO_MODIFIER
    assert classify_expression_kind("dolce") == MarkingKind.EXPRESSION
    tm_mod = TempoMarking(text="rit.", is_expression=True)
    assert tm_mod.kind == MarkingKind.TEMPO_MODIFIER
    assert tm_mod.quarter_bpm() is None
    tm_str = TempoMarking(text="rit.", kind="tempo_modifier")  # type: ignore[arg-type]
    assert tm_str.kind == MarkingKind.TEMPO_MODIFIER and tm_str.is_expression is True
    tm_bad_kind = TempoMarking(text="dolce", is_expression=True, kind="unknown")  # type: ignore[arg-type]
    assert tm_bad_kind.kind == MarkingKind.EXPRESSION
    assert TempoMarking.from_dict({"text": "rit.", "is_expression": True}) == tm_mod
    assert TempoMarking.from_dict({"text": "dolce", "kind": "invalid", "is_expression": True}).kind == MarkingKind.EXPRESSION


def test_extract_tempo_markings_horizontal_merge_and_split_guards():
    img = np.full((300, 1400, 3), 255, dtype=np.uint8)
    assert extract_tempo_markings_in_band(img, 0, 10) == []
    assert extract_tempo_markings_in_band(img, 0, 250, ocr_runner=lambda _c: ([], [])) == []

    # Non-tempo text only returns []
    assert (
        extract_tempo_markings_in_band(
            img,
            0,
            250,
            ocr_runner=lambda _c: ([[[300, 40], [500, 40], [500, 80], [300, 80]]], ["SUITE II."]),
        )
        == []
    )

    # Horizontally split "Allegro" + "= 120" merges cleanly
    def fake_split_ocr(_crop):
        boxes = [
            [[160, 200], [270, 200], [270, 232], [160, 232]],  # Allegro
            [[282, 202], [360, 202], [360, 234], [282, 234]],  # = 120
            [[100, 50], [120, 50], [120, 70], [100, 70]],      # blank
        ]
        txts = ["Allegro", "= 120", "  "]
        return boxes, txts

    found = extract_tempo_markings_in_band(img, 0, 260, ocr_runner=fake_split_ocr)
    assert len(found) == 1
    assert found[0].tempo.text == "Allegro"
    assert found[0].tempo.bpm == 120

    # Sibelius 500 DPI split '=' + '60' overlapping by -25px merges cleanly, while stray bar digit '9' and 'rit.' do not pollute 'd=60'
    def fake_sibelius_boxes(_crop):
        return (
            [
                [[310, 40], [380, 40], [380, 90], [310, 90]],      # '=' (h=50)
                [[355, 34], [460, 34], [460, 99], [355, 99]],      # '60' overlapping -25px
                [[560, 36], [680, 36], [680, 100], [560, 100]],    # 'rit.'
                [[710, 56], [735, 56], [735, 98], [710, 98]],      # stray digit '9' (must NOT pull d=60's x_left backwards)
                [[760, 36], [890, 36], [890, 100], [760, 100]],    # 'd=60'
                [[950, 36], [1070, 36], [1070, 100], [950, 100]],  # 'rit.' (must NOT merge onto 'd=60')
            ],
            ["=", "60", "rit.", "9", "d=60", "rit."],
        )

    sib_hits = extract_tempo_markings_in_band(img, 0, 150, ocr_runner=fake_sibelius_boxes)
    assert [(h.tempo.text, h.tempo.bpm, h.tempo.kind) for h in sib_hits] == [
        ("", 60, MarkingKind.TEMPO),
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
        ("", 60, MarkingKind.TEMPO),
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
    ]
    assert sib_hits[2].x_left == 760.0

    # Also works with numpy boxes via ocr_reader
    class _FakeRes:
        boxes = np.array([[[120, 180], [380, 180], [380, 210], [120, 210]]])
        txts = ["Adagio affetuoso= 72"]

    found2 = extract_tempo_markings_in_band(img, 0, 260, ocr_reader=lambda _c: _FakeRes())
    assert len(found2) == 1
    assert found2[0].tempo.text == "Adagio affetuoso"
    assert found2[0].tempo.bpm == 72


def test_apply_tempo_marking_xml_structure_and_guards():
    root = ET.fromstring(
        "<score-partwise><part id='P1'>"
        "<measure number='1'><attributes><divisions>4</divisions></attributes><note/></measure>"
        "<measure number='2'><print new-system='yes'/><note/></measure>"
        "</part></score-partwise>"
    )
    assert apply_tempo_marking(root, None) is False
    assert apply_tempo_marking(root, TempoMarking()) is False
    assert apply_tempo_marking(ET.Element("score-partwise"), TempoMarking(text="Largo")) is False
    assert apply_tempo_marking(root, TempoMarking(text="Largo"), measure_index=99) is False

    tm1 = TempoMarking(text="Adagio affetuoso", bpm=72, beat_unit="quarter", beat_unit_dot=True)
    assert apply_tempo_marking(root, tm1, measure_index=0) is True
    # Idempotent: second call on same measure returns False
    assert apply_tempo_marking(root, tm1, measure_index=0) is False

    m1 = root.find("./part/measure[@number='1']")
    assert [c.tag for c in m1] == ["attributes", "direction", "note"]
    d = m1.find("direction")
    assert d.get("placement") == "above"
    words_el = d.find("./direction-type/words")
    assert words_el is not None
    assert words_el.text == "Adagio affetuoso "
    assert words_el.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
    assert d.findtext("./direction-type/metronome/beat-unit") == "quarter"
    assert d.find("./direction-type/metronome/beat-unit-dot") is not None
    assert d.findtext("./direction-type/metronome/per-minute") == "72"
    assert d.find("sound").get("tempo") == "108"

    # Measure 2 has <print> without <attributes>, and word-only tempo without explicit BPM
    assert apply_tempo_marking(root, TempoMarking(text="Allegro"), measure_index=1) is True
    m2 = root.find("./part/measure[@number='2']")
    assert [c.tag for c in m2] == ["print", "direction", "note"]
    assert m2.findtext("./direction/direction-type/words") == "Allegro"
    assert m2.find("./direction/direction-type/metronome") is None
    assert m2.find("./direction/sound").get("tempo") == "132"


def test_extract_tempo_markings_in_band_and_map_to_measures():
    img = np.full((600, 1200, 3), 255, dtype=np.uint8)
    assert extract_tempo_markings_in_band(img, 100, 105) == []
    assert extract_tempo_markings_in_band(img, 100, 200, ocr_runner=lambda _c: ([], [])) == []

    # Returns both left and right markings on the same system, deduplicating overlapping candidates
    def _band_ocr(_c):
        boxes = [
            [[140, 20], [420, 20], [420, 50], [140, 50]],   # Andante maestoso (J=72)
            [[145, 5], [380, 5], [380, 22], [145, 22]],     # overlapping word-only "Andante" (dropped in favor of BPM)
            [[820, 20], [1080, 20], [1080, 50], [820, 50]], # Allegro (in t) alla Spagnola
            [[450, 10], [650, 10], [650, 35], [450, 35]],   # non-tempo title
        ]
        txts = ["Andante maestoso (J=72)", "Andante", "Allegro (in t) alla Spagnola", "WEST SIDE STORY"]
        return boxes, txts

    pts = extract_tempo_markings_in_band(
        img,
        10,
        100,
        sys_min_x=100.0,
        sys_max_x=1100.0,
        ocr_runner=_band_ocr,
        source_name="p1.png",
    )
    assert len(pts) == 2
    assert pts[0].tempo.text == "Andante maestoso" and pts[0].tempo.bpm == 72 and pts[0].u_norm < 0.12
    assert pts[1].tempo.text == "Allegro (in 1) alla Spagnola" and pts[1].u_norm > 0.65

    # map_system_tempos_to_measures snaps mid-system tempo to double-barline/key-change boundary
    xml = """<score-partwise><part id="P1">
      <measure number="1"><attributes><key><fifths>2</fifths></key></attributes><note/></measure>
      <measure number="2"><note/></measure>
      <measure number="3"><note/></measure>
      <measure number="4"><note/></measure>
      <measure number="5"><note/><barline location="right"><bar-style>light-light</bar-style></barline></measure>
      <measure number="6"><attributes><key><fifths>-2</fifths></key></attributes><note/></measure>
      <measure number="7"><note/></measure>
      <measure number="8"><print new-system="yes"/><note/></measure>
      <measure number="9"><note/></measure>
      <measure number="10"><note/></measure>
    </part></score-partwise>"""
    score_root = ET.fromstring(xml)
    sys1_right = PositionedTempo(TempoMarking(text="Andante moderato", bpm=84), 700, 950, 200, 230, u_norm=0.58)
    assert map_system_tempos_to_measures(ET.Element("score-partwise"), [pts]) == 0
    assert map_system_tempos_to_measures(ET.fromstring("<score-partwise><part id='P1'/></score-partwise>"), [pts]) == 0

    injected = map_system_tempos_to_measures(score_root, [pts, [sys1_right], []])
    assert injected == 3
    ms = score_root.findall("./part/measure")
    assert ms[0].findtext("./direction/direction-type/words") == "Andante maestoso "
    assert ms[5].findtext("./direction/direction-type/words") == "Allegro (in 1) alla Spagnola"
    assert ms[8].findtext("./direction/direction-type/words") == "Andante moderato "
    assert ms[8].find("./direction/sound").get("tempo") == "84"


@pytest.mark.parametrize(
    "raw,exp",
    [
        ("tranq.", [("tranq.", 0, 6)]),
        ("trang.", [("tranq.", 0, 6)]),
        ("rit.", [("rit.", 0, 4)]),
        ("trang. rit.", [("tranq.", 0, 6), ("rit.", 7, 11)]),
        ("poco rit.", [("poco rit.", 0, 9)]),
        ("molto espress.", [("molto espress.", 0, 14)]),
        ("dolce", [("dolce", 0, 5)]),
        ("a tempo", [("a tempo", 0, 7)]),
        ("poco a poco accel.", [("poco a poco accel.", 0, 18)]),
        ("Rit...", [("rit.", 0, 6)]),
        ("Poco Rit...", [("poco rit.", 0, 11)]),
        ("rit._", [("rit.", 0, 4)]),
        ("rit. _ _", [("rit.", 0, 4)]),
        ("espr.", [("espr.", 0, 5)]),
        ("espr:", [("espr.", 0, 4)]),
        ("poco espr.", [("poco espr.", 0, 10)]),
        ("appassionato", [("appassionato", 0, 12)]),
        ("molto appassionato", [("molto appassionato", 0, 18)]),
        ("scherzando", [("scherzando", 0, 10)]),
    ],
)
def test_parse_expression_tokens_valid(raw, exp):
    assert parse_expression_tokens(raw) == exp


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "WEST SIDE STORY",
        "Andante moderato (J=84)",
        "dolce in the band part",
        "1st Bsn.",
        "Copyright 1956 rit.",
        "spirit.",
        "guitar",
        "dolce_foo",
        "esprit",
    ],
)
def test_parse_expression_tokens_rejects_non_expressions(raw):
    assert parse_expression_tokens(raw) == []


def test_parse_band_line_spans_mixed_and_compound():
    # Pure expression prefix before BPM never leaks into tempo.text
    pt_rit = parse_tempo_text("rit. d=60")
    assert pt_rit is not None and pt_rit.text == "" and pt_rit.bpm == 60

    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("rit. d=60")] == [
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
        ("", 60, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("9 d=60 rit.")] == [
        ("", 60, MarkingKind.TEMPO),
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("poco rit. A Tempo (in 2)")] == [
        ("poco rit.", None, MarkingKind.TEMPO_MODIFIER),
        ("A Tempo (in 2)", None, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("rit. A Tempo")] == [
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
        ("A Tempo", None, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("Andante = 72 rit.")] == [
        ("Andante", 72, MarkingKind.TEMPO),
        ("rit.", None, MarkingKind.TEMPO_MODIFIER),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("d=60 tranq.")] == [
        ("", 60, MarkingKind.TEMPO),
        ("tranq.", None, MarkingKind.EXPRESSION),
    ]
    # Compound word-only tempo with expressive adjective stays a single TEMPO
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("Andante cantabile")] == [
        ("Andante cantabile", None, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("Andante appassionato")] == [
        ("Andante appassionato", None, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("P Andante appassionato = 76")] == [
        ("Andante appassionato", 76, MarkingKind.TEMPO),
    ]
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("Allegro scherzando")] == [
        ("Allegro scherzando", None, MarkingKind.TEMPO),
    ]

    # Issue #61 tempo headwords and expression spans
    for raw_tempo, exp_tempo in [
        ("Sostenuto.", "Sostenuto"),
        ("Piu animato.", "Piu animato"),
        ("Più animato", "Più animato"),
        ("Poco più animato", "Poco più animato"),
        ("Animato", "Animato"),
    ]:
        parsed = parse_tempo_text(raw_tempo)
        assert parsed == TempoMarking(text=exp_tempo, bpm=None, raw_ocr=raw_tempo)
        spans = parse_band_line_spans(raw_tempo)
        assert len(spans) == 1
        assert spans[0][0] == TempoMarking(text=exp_tempo, bpm=None, raw_ocr=raw_tempo)

    for raw_expr, exp_expr in [
        ("espr.", "espr."),
        ("espr:", "espr."),
        ("poco espr.", "poco espr."),
        ("appassionato", "appassionato"),
        ("molto appassionato", "molto appassionato"),
        ("scherzando", "scherzando"),
    ]:
        assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans(raw_expr)] == [
            (exp_expr, None, MarkingKind.EXPRESSION),
        ]

    assert parse_band_line_spans("esprit") == []
    # Mixed garbage is still rejected; include_expressions=False keeps only TEMPO
    assert parse_band_line_spans("dolce in the band part") == []
    assert parse_band_line_spans("Copyright 2005 rit.") == []
    assert parse_band_line_spans("rit._", include_expressions=False) == []
    assert [(t.text, t.bpm, t.kind) for t, _, _ in parse_band_line_spans("rit. d=60", include_expressions=False)] == [
        ("", 60, MarkingKind.TEMPO),
    ]


def test_expression_extraction_barlines_mapping_and_xml():
    assert TempoMarking(text="tranq.", is_expression=True).quarter_bpm() is None
    tm_expr = TempoMarking(text="rit.", is_expression=True, raw_ocr="rit.")
    assert TempoMarking.from_dict(tm_expr.to_dict()) == tm_expr

    img = np.full((300, 1200, 3), 255, dtype=np.uint8)

    # Combined box "trang. rit." coexists below overlapping wide main tempo box "Andante moderato (J=s4)"
    def _ocr(_c):
        return (
            [
                [[700, 10], [1080, 10], [1080, 42], [700, 42]],   # y=110..142
                [[820, 48], [1060, 48], [1060, 82], [820, 82]],  # y=148..182
                [[200, 5], [320, 5], [320, 28], [200, 28]],      # high title-zone expression y=105..128 (filtered by expr_min_y)
            ],
            ["Andante moderato (J=s4)", "trang. rit.", "dolce"],
        )

    pts = extract_tempo_markings_in_band(
        img,
        100,
        200,
        sys_min_x=50.0,
        sys_max_x=1150.0,
        ocr_runner=_ocr,
        expr_min_y=140,
    )
    assert [(p.tempo.text, p.tempo.is_expression, p.tempo.bpm) for p in pts] == [
        ("Andante moderato", False, 84),
        ("tranq.", True, None),
        ("rit.", True, None),
    ]
    assert pts[1].x_right < pts[2].x_left

    # Synthetic staff image with 4 bars (unequal widths) + 1 stem with a filled notehead blob
    gray = np.full((160, 1000), 255, dtype=np.uint8)
    assert detect_staff_barlines(gray, 2, 10, 50, 950) == []  # too short staff guard
    sy0, sy1 = 40, 100
    for r in (40, 55, 70, 85, 100):
        gray[r : r + 2, 40:961] = 0
    # True barlines at 320, 620, 780, 960
    for bx in (320, 620, 780, 960):
        gray[sy0 : sy1 + 1, bx - 1 : bx + 2] = 0
    # Note stem at x=470 spanning staff height + filled notehead on left [458..468]
    gray[sy0 : sy1 + 1, 470:472] = 0
    gray[62:76, 458:470] = 0
    bars = detect_staff_barlines(gray, sy0, sy1, 40, 960)
    assert bars == [320, 620, 780, 960]

    xml = """<score-partwise><part id="P1">
      <measure number="1"><attributes><key><fifths>-2</fifths></key></attributes><note/></measure>
      <measure number="2"><attributes><key><fifths>-3</fifths></key></attributes><note/></measure>
      <measure number="3"><note/></measure>
      <measure number="4"><note/></measure>
    </part></score-partwise>"""
    score_root = ET.fromstring(xml)
    assert map_system_tempos_to_measures(
        score_root,
        [pts],
        system_barlines=[bars],
        system_x_bounds=[(40.0, 960.0)],
    ) == 3

    ms = score_root.findall("./part/measure")
    # Andante moderato -> snaps to key change M2; tranq. (cx~885 -> 780..960? adjust boxes cleanly below)
    # Check M2..M4 received all 3 markings cleanly
    words_per_bar = {i + 1: [w.text for w in m.findall("./direction/direction-type/words")] for i, m in enumerate(ms)}
    assert words_per_bar[2] == ["Andante moderato "]

    # Explicitly test exact-barline expression localization across unequal measures + idempotency
    score_root2 = ET.fromstring(xml)
    p_tempo = PositionedTempo(TempoMarking("Andante moderato", bpm=84), 600, 920, 20, 35, u_norm=0.58)
    p_tranq = PositionedTempo(TempoMarking("tranq.", is_expression=True), 650, 750, 40, 58, u_norm=0.68)  # inside bar 3 [620..780]
    p_rit = PositionedTempo(TempoMarking("rit.", is_expression=True), 810, 880, 40, 58, u_norm=0.84)    # inside bar 4 [780..960]
    assert map_system_tempos_to_measures(
        score_root2,
        [[p_tempo, p_tranq, p_rit]],
        system_barlines=[bars],
        system_x_bounds=[(40.0, 960.0)],
    ) == 3
    ms2 = score_root2.findall("./part/measure")
    assert ms2[1].findtext("./direction/direction-type/words") == "Andante moderato "
    assert ms2[2].findtext("./direction/direction-type/words") == "tranq."
    assert ms2[2].find("./direction/direction-type/words").get("font-style") == "italic"
    assert ms2[2].find("./direction/sound") is None
    assert ms2[3].findtext("./direction/direction-type/words") == "rit."
    # Coexistence + idempotency: expression can be added to a bar that already has tempo, and duplicate expression is skipped
    assert apply_tempo_marking(score_root2, TempoMarking("tranq.", is_expression=True), measure_index=1) is True
    assert apply_tempo_marking(score_root2, TempoMarking("tranq.", is_expression=True), measure_index=1) is False

    # PositionedTempo round-trip + wider note-glyph merge + exclude_boxes + map_range_tempos_to_measures
    pt_ser = PositionedTempo(TempoMarking("Poco meno mosso", bpm=72), 100.0, 300.0, 20.0, 55.0, u_norm=0.35)
    assert PositionedTempo.from_dict(pt_ser.to_dict()) == pt_ser
    assert PositionedTempo.from_dict("bad") is None
    assert PositionedTempo.from_dict({"tempo": {}}) is None
    assert PositionedTempo.from_dict({"tempo": {"text": "Largo"}, "x_left": "bad"}) is None

    def _wide_and_excluded_ocr(_c):
        return (
            [
                [[100, 20], [140, 20], [140, 60], [100, 60]],  # inside excluded rehearsal box 'P'
                [[160, 20], [420, 20], [420, 55], [160, 55]],  # Poco meno mosso (h=35)
                [[395, 16], [510, 16], [510, 58], [395, 58]],  # ₀ d=72 overlapping slightly (-25px)
            ],
            ["P", "Poco meno mosso", "₀ d=72"],
        )

    wide_pts = extract_tempo_markings_in_band(
        img,
        0,
        100,
        sys_min_x=50.0,
        sys_max_x=950.0,
        ocr_runner=_wide_and_excluded_ocr,
        exclude_boxes=[(95.0, 15.0, 145.0, 65.0)],
    )
    assert len(wide_pts) == 1
    assert wide_pts[0].tempo.text == "Poco meno mosso" and wide_pts[0].tempo.bpm == 72

    from pdf2musescore.tempo import map_range_tempos_to_measures

    rng_root = ET.fromstring(
        "<score-partwise><part id='P1'>"
        "<measure number='1'><note/></measure>"
        "<measure number='2'><note/></measure>"
        "<measure number='3'><note/></measure>"
        "<measure number='4'><note/></measure>"
        "<measure number='5'><note/></measure>"
        "</part></score-partwise>"
    )
    t_left = PositionedTempo(TempoMarking("Meno mosso", bpm=69), 420.0, 600.0, 10.0, 40.0, u_norm=0.45)
    t_right = PositionedTempo(TempoMarking("A Tempo", bpm=76), 720.0, 880.0, 10.0, 40.0, u_norm=0.78)
    t_rit = PositionedTempo(TempoMarking("rit.", is_expression=True), 250.0, 310.0, 10.0, 40.0, u_norm=0.25)
    cnt, last_k = map_range_tempos_to_measures(
        rng_root,
        [t_rit, t_left, t_right],
        start_index=0,
        measure_count=5,
    )
    assert cnt == 3 and last_k is not None
    rms = rng_root.findall("./part/measure")
    assert rms[1].findtext("./direction/direction-type/words") == "rit."
    assert rms[2].findtext("./direction/direction-type/words") == "Meno mosso "
    assert rms[3].findtext("./direction/direction-type/words") == "A Tempo "


def test_extract_system_band_annotations_shared_ocr_and_isolation(caplog):
    img = np.full((220, 1200, 3), 255, dtype=np.uint8)
    pre_box = PositionedRehearsal(RehearsalMark("B", "square"), 500.0, 540.0, 30.0, 70.0, u_norm=0.45)

    # Band too thin (< 15px) returns empty tempos and preserves precomputed rehearsals
    thin = extract_system_band_annotations(img, 10, 20, precomputed_boxed_rehearsals=[pre_box])
    assert thin.tempos == [] and thin.rehearsal_marks == [pre_box]

    # Single shared OCR call (with 32px white bottom padding) extracts both rehearsal + tempo and excludes rehearsal box
    seen_shapes: list[tuple[int, ...]] = []

    def _shared_reader(crop):
        seen_shapes.append(crop.shape)
        return SimpleNamespace(
            boxes=[
                [[200, 40], [232, 40], [232, 74], [200, 74]],   # unboxed 'A'
                [[300, 40], [490, 40], [490, 74], [300, 74]],   # 'Allegro = 120'
                [[505, 34], [535, 34], [535, 66], [505, 66]],   # overlaps pre_box if passed
            ],
            txts=["A", "Allegro = 120", "C"],
        )

    res = extract_system_band_annotations(
        img,
        10,
        110,
        sys_min_x=100.0,
        sys_max_x=1100.0,
        unboxed_min_y=40,
        unboxed_max_y=95,
        pad_bottom_px=32,
        ocr_reader=_shared_reader,
        source_name="band.png",
    )
    assert len(seen_shapes) == 1
    assert seen_shapes[0] == (100 + 32, 1200, 3)
    assert [r.mark.label for r in res.rehearsal_marks] == ["A"]
    assert [(t.tempo.text, t.tempo.bpm) for t in res.tempos] == [("Allegro", 120)]

    # Precomputed boxed rehearsals + unboxed extraction skips overlapping letter and isolates errors
    res_pre = extract_system_band_annotations(
        img,
        10,
        110,
        sys_min_x=100.0,
        sys_max_x=1100.0,
        detect_boxed_rehearsal=False,
        detect_unboxed_rehearsal=True,
        precomputed_boxed_rehearsals=[pre_box],
        ocr_reader=_shared_reader,
    )
    assert [r.mark.label for r in res_pre.rehearsal_marks] == ["A", "B"]

    # Grayscale image padding + shared OCR failure logs warning and returns gracefully
    gray = np.full((120, 800), 255, dtype=np.uint8)

    def _boom_reader(_crop):
        raise RuntimeError("ocr down")

    with caplog.at_level("WARNING"):
        err_res = extract_system_band_annotations(gray, 0, 80, ocr_reader=_boom_reader, source_name="bad.png")
    assert err_res.tempos == [] and err_res.rehearsal_marks == []
    assert "Header band OCR failed" in caplog.text

    # Rehearsal runner error does not abort tempo, and tempo runner error does not abort rehearsal
    caplog.clear()
    with caplog.at_level("WARNING"):
        r_err = extract_system_band_annotations(
            img,
            10,
            110,
            detect_boxed_rehearsal=False,
            rehearsal_ocr_runner=lambda _c: (_ for _ in ()).throw(RuntimeError("reh boom")),
            tempo_ocr_runner=lambda _c: ([[[150, 30], [320, 30], [320, 65], [150, 65]]], ["Largo = 50"]),
        )
        t_err = extract_system_band_annotations(
            img,
            10,
            110,
            detect_boxed_rehearsal=False,
            rehearsal_ocr_runner=lambda _c: ([[[200, 30], [232, 30], [232, 66], [200, 66]]], ["A"]),
            tempo_ocr_runner=lambda _c: (_ for _ in ()).throw(RuntimeError("tempo boom")),
        )
    assert [(t.tempo.text, t.tempo.bpm) for t in r_err.tempos] == [("Largo", 50)]
    assert [r.mark.label for r in t_err.rehearsal_marks] == ["A"]
    assert "Rehearsal mark OCR failed" in caplog.text and "Tempo OCR failed" in caplog.text


def test_tempo_tracker_and_barline_aware_range_mapping():
    # Direct TempoTracker unit checks
    tr = TempoTracker()
    t60 = TempoMarking(text="", bpm=60)
    t_dolce = TempoMarking(text="dolce", kind=MarkingKind.EXPRESSION)
    t_rit = TempoMarking(text="rit.", kind=MarkingKind.TEMPO_MODIFIER)

    assert tr.should_inject_tempo(t60, is_system_start=True) is True
    tr.record_injected(t60)
    # System-start repeat without modifier is suppressed (running header)
    assert tr.should_inject_tempo(t60, is_system_start=True) is False
    # Mid-system repeat without modifier is STILL allowed (explicit mid-piece tempo)
    assert tr.should_inject_tempo(t60, is_system_start=False) is True
    # Pure expression ('dolce') does NOT reset active tempo state
    tr.record_injected(t_dolce)
    assert tr.should_inject_tempo(t60, is_system_start=True) is False
    # Tempo modifier ('rit.') DOES reset active tempo state even for subsequent page-start return
    tr.record_injected(t_rit)
    assert tr.should_inject_tempo(t60, is_system_start=True) is True

    # Wide Bar 1 on 6-bar page: barline_xs keeps m.3's second 'rit.' inside m.3 instead of drifting to m.4
    xml = (
        "<score-partwise><part id='P1'>"
        + "".join(f"<measure number='{i}'><note/></measure>" for i in range(1, 7))
        + "</part></score-partwise>"
    )
    root = ET.fromstring(xml)
    barline_xs = (200.0, 900.0, 1300.0, 1800.0, 2200.0, 2600.0, 3000.0)
    p1_rit = PositionedTempo(TempoMarking("rit.", kind=MarkingKind.TEMPO_MODIFIER), 950.0, 1080.0, 10.0, 40.0, u_norm=0.27)
    p3_60 = PositionedTempo(TempoMarking("", bpm=60), 1320.0, 1520.0, 10.0, 40.0, u_norm=0.40)
    p3_rit = PositionedTempo(TempoMarking("rit.", kind=MarkingKind.TEMPO_MODIFIER), 1620.0, 1750.0, 10.0, 40.0, u_norm=0.52)

    tracker = TempoTracker(active_key=TempoTracker.key_for(t60), modified_since_tempo=False)
    cnt, last_k = map_range_tempos_to_measures(
        root,
        [p1_rit, p3_60, p3_rit],
        start_index=0,
        measure_count=6,
        barline_xs=barline_xs,
        tracker=tracker,
    )
    assert cnt == 3
    assert last_k == TempoTracker.key_for(t60)
    assert tracker.modified_since_tempo is True  # p3_rit followed p3_60
    ms = root.findall("./part/measure")
    assert ms[1].findtext("./direction/direction-type/words") == "rit."
    assert ms[2].findtext("./direction/direction-type/metronome/per-minute") == "60"
    assert ms[2].findtext("./direction/direction-type/words") == "rit."
    assert ms[3].findall("./direction") == []

    # Fallback to u_norm when barline_xs length mismatches measure_count + 1
    root_fb = ET.fromstring(xml)
    cnt_fb, _ = map_range_tempos_to_measures(
        root_fb,
        [p3_rit],
        start_index=0,
        measure_count=6,
        barline_xs=(200.0, 900.0),  # mismatched length -> u_norm=0.52 -> int(0.52*6)=3 (m.4)
    )
    assert cnt_fb == 1
    assert root_fb.findall("./part/measure")[3].findtext("./direction/direction-type/words") == "rit."

    # Also test map_range_tempos_to_measures guards with tracker
    assert map_range_tempos_to_measures(ET.Element("score-partwise"), [p1_rit], start_index=0, measure_count=2)[0] == 0
    assert map_range_tempos_to_measures(ET.fromstring("<score-partwise><part id='P1'/></score-partwise>"), [p1_rit], start_index=0, measure_count=2)[0] == 0
    assert map_range_tempos_to_measures(root, [p1_rit], start_index=99, measure_count=2)[0] == 0


def test_map_system_tempos_resets_tracker_at_section_starts():
    xml = """<score-partwise><part id="P1">
      <measure number="1"><note/></measure>
      <measure number="2"><print new-system="yes"/><note/></measure>
      <measure number="3"><print new-system="yes"/><note/></measure>
    </part></score-partwise>"""
    pt_start = PositionedTempo(TempoMarking("Andante", bpm=72), 100.0, 220.0, 20.0, 50.0, u_norm=0.02)

    # Without section_system_indices, sys 1 & sys 2 repeat Andante at system start -> suppressed
    r_no_sec = ET.fromstring(xml)
    assert map_system_tempos_to_measures(r_no_sec, [[pt_start], [pt_start], [pt_start]]) == 1

    # With section_system_indices=(2,), sys 2 starts a new piece -> TempoTracker resets & injects!
    r_with_sec = ET.fromstring(xml)
    assert map_system_tempos_to_measures(
        r_with_sec,
        [[pt_start], [pt_start], [pt_start]],
        section_system_indices=(2,),
    ) == 2
    ms = r_with_sec.findall("./part/measure")
    assert ms[0].find("./direction/sound").get("tempo") == "72"
    assert ms[1].findall("./direction") == []
    assert ms[2].find("./direction/sound").get("tempo") == "72"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("pizz.", "pizz."),
        ("pizz", "pizz."),
        ("pizz..", "pizz."),
        ("pizzicato", "pizzicato"),
        ("ppizz", "pizz."),
        ("fpizz.", "pizz."),
        ("sempre pizz.", "sempre pizz."),
        ("arco", "arco"),
        ("arco.", "arco"),
        ("arço", "arco"),
    ],
)
def test_parse_techniques_include_flag_and_canonicalization(raw: str, expected: str):
    if raw in ("pizz.", "pizzicato", "arco"):
        assert parse_expression_tokens(raw) == []
        assert parse_band_line_spans(raw) == []

    tokens = parse_expression_tokens(raw, include_techniques=True)
    assert tokens == [(expected, 0, len(raw))]

    spans = parse_band_line_spans(raw, include_techniques=True)
    assert len(spans) == 1
    tm, s, e = spans[0]
    assert (s, e) == (0, len(raw))
    assert tm.text == expected
    assert tm.kind == MarkingKind.TECHNIQUE


def test_apply_tempo_marking_technique_pizz_and_arco():
    xml = """<score-partwise><part id="P1">
      <measure number="1"><note/></measure>
      <measure number="2"><note/></measure>
    </part></score-partwise>"""
    root = ET.fromstring(xml)

    pizz = TempoMarking("pizz.", kind=MarkingKind.TECHNIQUE)
    assert apply_tempo_marking(root, pizz, measure_index=0) is True
    # Idempotent deduplication on second call
    assert apply_tempo_marking(root, pizz, measure_index=0) is False

    arco = TempoMarking("arco", kind=MarkingKind.TECHNIQUE)
    assert apply_tempo_marking(root, arco, measure_index=1) is True

    m1_dirs = root.findall("./part/measure[1]/direction")
    assert len(m1_dirs) == 1
    assert m1_dirs[0].get("placement") == "above"
    w1 = m1_dirs[0].find("./direction-type/words")
    assert w1 is not None and w1.text == "pizz."
    assert w1.get("font-style") is None
    assert m1_dirs[0].find("./sound").get("pizzicato") == "yes"

    m2_dirs = root.findall("./part/measure[2]/direction")
    assert len(m2_dirs) == 1
    w2 = m2_dirs[0].find("./direction-type/words")
    assert w2 is not None and w2.text == "arco"
    assert w2.get("font-style") is None
    assert m2_dirs[0].find("./sound").get("pizzicato") == "no"


def test_extract_system_band_annotations_prev_system_techniques_and_u_norm():
    img = np.full((400, 1200, 3), 255, dtype=np.uint8)

    def _ocr(_crop):
        # Band y_top=100..y_bot=300:
        # - "pizz." at crop y=25..55 (abs y=125..155, center 140 inside [104, 185]), x=420..500 (center=460)
        # - "dolce" at crop y=25..55 (abs y=125..155), x=250..320 (non-technique expression -> ignored)
        # - "Allegro" at crop y=130..160 (abs y=230..260), x=220..320 (above next system)
        return (
            [
                [[420, 25], [500, 25], [500, 55], [420, 55]],
                [[250, 25], [320, 25], [320, 55], [250, 55]],
                [[220, 130], [320, 130], [320, 160], [220, 160]],
            ],
            ["pizz.", "dolce", "Allegro"],
        )

    res = extract_system_band_annotations(
        img,
        100,
        300,
        sys_min_x=200.0,
        sys_max_x=1000.0,
        expr_min_y=210,
        detect_rehearsal=False,
        tempo_ocr_runner=_ocr,
        include_techniques=True,
        prev_sys_bot_y=110,
        prev_sys_min_x=100.0,
        prev_sys_max_x=900.0,
        prev_tech_max_y=185,
    )

    assert len(res.prev_system_techniques) == 1
    pt = res.prev_system_techniques[0]
    assert pt.tempo.text == "pizz."
    assert pt.tempo.kind == MarkingKind.TECHNIQUE
    # u_norm must be normalized against prev_sys_min_x=100..900 -> (460 - 100) / 800 = 0.45
    assert abs(pt.u_norm - 0.45) < 1e-6

    # Not duplicated into next system's tempos, and "dolce" did not leak into prev_system_techniques
    assert [t.tempo.text for t in res.tempos] == ["Allegro"]


def test_extract_techniques_below_system_filters_non_techniques():
    img = np.full((300, 1000, 3), 255, dtype=np.uint8)

    def _ocr(_crop):
        return (
            [
                [[120, 10], [190, 10], [190, 40], [120, 40]],
                [[260, 10], [340, 10], [340, 40], [260, 40]],
                [[420, 10], [500, 10], [500, 40], [420, 40]],
                [[580, 10], [660, 10], [660, 40], [580, 40]],
            ],
            ["pizz.", "dolce", "Allegro", "arco"],
        )

    hits = extract_techniques_below_system(
        img,
        100,
        180,
        sys_min_x=100.0,
        sys_max_x=900.0,
        tempo_ocr_runner=_ocr,
    )
    assert [(h.tempo.text, h.tempo.kind) for h in hits] == [
        ("pizz.", MarkingKind.TECHNIQUE),
        ("arco", MarkingKind.TECHNIQUE),
    ]


def test_parse_pizz_pocco_rit_splits_cleanly():
    raw = "pizz.pocco rit."
    assert parse_expression_tokens(raw, include_techniques=True) == [
        ("pizz.", 0, 4),
        ("poco rit.", 5, 15),
    ]
    spans = parse_band_line_spans(raw, include_techniques=True)
    assert [(tm.text, tm.kind, s, e) for tm, s, e in spans] == [
        ("pizz.", MarkingKind.TECHNIQUE, 0, 4),
        ("poco rit.", MarkingKind.TEMPO_MODIFIER, 5, 15),
    ]


def test_extract_tempo_markings_stacked_expression_and_technique_and_tempo_dedup():
    img = np.full((300, 1000, 3), 255, dtype=np.uint8)

    def _ocr(_crop):
        return (
            [
                # Overlapping X [200..300] at different Y: EXPRESSION + TECHNIQUE must BOTH survive
                [[200, 20], [300, 20], [300, 50], [200, 50]],
                [[200, 60], [300, 60], [300, 90], [200, 90]],
                # Overlapping X [500..650]: two TEMPO boxes must deduplicate to the stronger/lower one
                [[500, 20], [650, 20], [650, 50], [500, 50]],
                [[505, 65], [655, 65], [655, 95], [505, 95]],
            ],
            ["dolce", "pizz.", "Allegro", "Andante = 80"],
        )

    hits = extract_tempo_markings_in_band(
        img,
        100,
        240,
        sys_min_x=100.0,
        sys_max_x=900.0,
        ocr_runner=_ocr,
        include_techniques=True,
    )
    assert [(h.tempo.text, h.tempo.kind) for h in hits] == [
        ("pizz.", MarkingKind.TECHNIQUE),
        ("dolce", MarkingKind.EXPRESSION),
        ("Andante", MarkingKind.TEMPO),
    ]


def test_extract_tempo_markings_tempo_min_y_filters_upper_tempo():
    img = np.full((300, 1000, 3), 255, dtype=np.uint8)

    def _ocr(_crop):
        # y0=100, tempo_min_y=180:
        # - "Presto" bottom = 100 + 45 = 145 < 180 -> filtered out
        # - "Allegro" bottom = 100 + 120 = 220 >= 180 -> kept
        return (
            [
                [[150, 15], [270, 15], [270, 45], [150, 45]],
                [[150, 90], [270, 90], [270, 120], [150, 120]],
            ],
            ["Presto", "Allegro"],
        )

    hits = extract_tempo_markings_in_band(
        img,
        100,
        260,
        sys_min_x=100.0,
        sys_max_x=900.0,
        ocr_runner=_ocr,
        tempo_min_y=180,
    )
    assert [h.tempo.text for h in hits] == ["Allegro"]
