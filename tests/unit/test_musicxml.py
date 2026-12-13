import zipfile
import xml.etree.ElementTree as ET

import pytest

from pdf2musescore.musicxml import (
    MergeError,
    add_courtesy_accidentals,
    apply_clef_override,
    apply_instrument_override,
    apply_score_options,
    is_homr_default_voice,
    merge_files,
    merge_scores,
    normalize_default_instruments,
    read_score,
    reconcile_standard_time_signatures,
    sanitize_dynamics,
    sanitize_score,
    sanitize_slurs,
    set_score_part_instrument,
    strip_layout_breaks,
    sync_part_transpose,
    transpose_score,
    write_musicxml,
)
from pdf2musescore.options import ConversionOptions


def score(n_measures=2, parts=1, mtitle=None, wtitle=None):
    root = ET.Element("score-partwise", version="4.0")
    if wtitle:
        ET.SubElement(ET.SubElement(root, "work"), "work-title").text = wtitle
    if mtitle:
        ET.SubElement(root, "movement-title").text = mtitle
    pl = ET.SubElement(root, "part-list")
    for p in range(parts):
        ET.SubElement(pl, "score-part", id=f"P{p+1}")
        part = ET.SubElement(root, "part", id=f"P{p+1}")
        for i in range(n_measures):
            m = ET.SubElement(part, "measure", number=str(i + 1))
            if i == 0:
                ET.SubElement(m, "attributes")
            ET.SubElement(m, "note")
    return root


def write_mxl(root, path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml",
                   '<container><rootfiles><rootfile full-path="s.xml"/></rootfiles></container>')
        z.writestr("s.xml", ET.tostring(root))
    return path


def test_read_mxl_and_xml(tmp_path):
    assert read_score(write_mxl(score(), tmp_path / "a.mxl")).tag == "score-partwise"
    p = write_musicxml(score(), tmp_path / "a.musicxml")
    assert len(read_score(p).findall(".//measure")) == 2


def test_sanitize_tuplets_and_tremolos():
    xml = """<score-partwise><part id="P1"><measure number="1">
      <note><duration>48</duration><notations><ornaments><tremolo type="start">3</tremolo></ornaments></notations></note>
      <note><duration>8</duration><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification><notations><tuplet type="start"/></notations></note>
      <note><duration>8</duration><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><duration>8</duration><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification><notations/></note>
      <note><duration>12</duration></note>
      <note><duration>8</duration><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><duration>12</duration></note>
      <note><duration>4</duration><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><duration>12</duration></note>
      <note><duration>2</duration><type>16th</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
    </measure></part></score-partwise>"""
    root = sanitize_score(ET.fromstring(xml))
    assert root.find(".//tremolo") is None
    tuplets = [(t.get("type")) for t in root.findall(".//tuplet")]
    assert tuplets == ["start", "stop"]
    notes = root.findall(".//note")
    orphans = [notes[5], notes[7], notes[9]]
    assert all(n.find("time-modification") is None for n in orphans)
    assert [n.findtext("duration") for n in orphans] == ["12", "6", "3"]


def test_transpose_clef_instrument_and_score_options():
    xml = """<score-partwise>
      <part-list><score-part id="P1"><part-name>Music</part-name></score-part></part-list>
      <part id="P1"><measure number="1">
        <attributes>
          <key><fifths>5</fifths></key>
          <clef number="1"><sign>G</sign><line>2</line></clef>
          <clef number="2"><sign>F</sign><line>4</line></clef>
        </attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch></note>
        <note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch></note>
        <note><pitch><step>B</step><octave>3</octave></pitch></note>
        <note><pitch><step>X</step><octave>4</octave></pitch></note>
        <note><pitch><step>C</step></pitch></note>
      </measure></part>
    </score-partwise>"""
    root = ET.fromstring(xml)
    assert transpose_score(root, 0) is root

    # Transpose +2 semitones: C4 -> D4, C#4 -> Eb4 (alter -1), B3 -> C#4 (alter 1), fifths 5+2=7 -> -5
    transpose_score(root, 2)
    pitches = root.findall(".//note/pitch")
    assert (pitches[0].find("step").text, pitches[0].find("octave").text, pitches[0].find("alter")) == ("D", "4", None)
    assert (pitches[1].find("step").text, pitches[1].find("alter").text) == ("E", "-1")
    assert (pitches[2].find("step").text, pitches[2].find("alter").text, pitches[2].find("octave").text) == ("C", "1", "4")
    assert root.find(".//attributes/key/fifths").text == "-5"

    # Transpose -4 semitones so fifths wraps around <-6
    root.find(".//attributes/key/fifths").text = "-5"
    transpose_score(root, 3)  # shift_fifths = -3 -> -8 -> +4
    assert root.find(".//attributes/key/fifths").text == "4"

    # Clef override on existing clef + no-op on auto
    assert apply_clef_override(root, "auto") is root
    apply_clef_override(root, "tenor")
    c1 = root.find(".//attributes/clef[@number='1']")
    assert (c1.find("sign").text, c1.find("line").text) == ("C", "4")

    # Clef override when no <clef> exists yet and when <clef> has empty children
    s_no_clef = score(1)
    apply_clef_override(s_no_clef, "bass")
    assert s_no_clef.find(".//attributes/clef/sign").text == "F"

    s_empty_clef = score(1)
    ET.SubElement(s_empty_clef.find(".//attributes"), "clef")
    apply_clef_override(s_empty_clef, "alto")
    assert s_empty_clef.find(".//attributes/clef/sign").text == "C"

    # Instrument override updates part-name, abbreviation, sound, midi-channel, and midi-program
    assert apply_instrument_override(root, "auto") is root
    apply_instrument_override(root, "Trombone")
    assert root.findtext("./part-list/score-part/part-name") == "Trombone"
    assert root.findtext("./part-list/score-part/part-abbreviation") == "Tbn."
    assert root.findtext("./part-list/score-part/score-instrument/instrument-name") == "Trombone"
    assert root.findtext("./part-list/score-part/score-instrument/instrument-sound") == "brass.trombone"
    assert root.findtext("./part-list/score-part/midi-instrument/midi-program") == "58"
    assert root.findtext("./part-list/score-part/midi-instrument/midi-channel") == "1"

    # apply_score_options end-to-end
    s_opts = score(1)
    assert apply_score_options(s_opts, None) is s_opts
    opts = ConversionOptions(
        transpose_semitones=2,
        clef_override="bass",
        instrument_name="Trombone",
    )
    apply_score_options(s_opts, opts)
    assert s_opts.find("./part-list/score-part/part-name").text == "Trombone"
    assert s_opts.find("./part-list/score-part/score-instrument/instrument-sound").text == "brass.trombone"
    assert s_opts.find("./part-list/score-part/midi-instrument/midi-program").text == "58"
    assert s_opts.find(".//attributes/clef/sign").text == "F"


def test_normalize_default_voice_and_percussion_midi():
    homr_xml = """<score-partwise>
      <part-list>
        <score-part id="P1">
          <part-name>Voice</part-name>
          <score-instrument id="P1-I1">
            <instrument-name>Voice</instrument-name>
            <instrument-sound>voice</instrument-sound>
          </score-instrument>
          <midi-instrument id="P1-I1">
            <midi-channel>1</midi-channel>
            <midi-program>54</midi-program>
          </midi-instrument>
        </score-part>
        <score-part id="P2">
          <part-name>Voice</part-name>
          <score-instrument id="P2-I1">
            <instrument-name>Voice</instrument-name>
            <instrument-sound>voice.vocals</instrument-sound>
          </score-instrument>
          <midi-instrument id="P2-I1">
            <midi-channel>2</midi-channel>
            <midi-program>53</midi-program>
          </midi-instrument>
        </score-part>
      </part-list>
      <part id="P1"><measure number="1"><attributes/><note/></measure></part>
      <part id="P2"><measure number="1"><attributes/><note/></measure></part>
    </score-partwise>"""
    root = ET.fromstring(homr_xml)
    sps = root.findall("./part-list/score-part")
    assert is_homr_default_voice(sps[0]) is True
    assert is_homr_default_voice(sps[1]) is False

    # Normalizing replaces dummy Voice (P1) with Piano, while preserving real Voice (P2)
    assert normalize_default_instruments(root) == 1
    assert sps[0].findtext("part-name") == "Piano"
    assert sps[0].findtext("part-abbreviation") == "Pno."
    assert sps[0].findtext("./score-instrument/instrument-sound") == "keyboard.piano"
    assert sps[0].findtext("./midi-instrument/midi-program") == "1"
    assert sps[1].findtext("part-name") == "Voice"
    assert sps[1].findtext("./score-instrument/instrument-sound") == "voice.vocals"
    assert sps[1].findtext("./midi-instrument/midi-program") == "53"

    # Unpitched percussion removes stale midi-program and assigns channel 10
    set_score_part_instrument(sps[1], "Snare Drum")
    assert sps[1].findtext("part-name") == "Snare Drum"
    assert sps[1].findtext("./score-instrument/instrument-sound") == "drum.snare-drum"
    assert sps[1].findtext("./midi-instrument/midi-channel") == "10"
    assert sps[1].find("./midi-instrument/midi-program") is None

    # merge_scores normalizes dummy Voice automatically
    merged = merge_scores([ET.fromstring(homr_xml)])
    assert merged.findtext("./part-list/score-part[@id='P1']/part-name") == "Piano"


def test_read_errors(tmp_path):
    bad = tmp_path / "b.mxl"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("META-INF/container.xml", "<container/>")
    with pytest.raises(MergeError, match="rootfile"):
        read_score(bad)
    tw = tmp_path / "t.xml"
    tw.write_text("<score-timewise/>")
    with pytest.raises(MergeError, match="unsupported"):
        read_score(tw)


def test_sanitize_slurs():
    xml = """<score-partwise><part id="P1">
      <measure number="1">
        <note><staff>1</staff><voice>1</voice><notations><slur type="stop" number="1"/></notations></note>
        <note><staff>1</staff><voice>1</voice><notations><slur type="start" number="2"/></notations></note>
        <note><staff>1</staff><voice>1</voice><notations><slur type="start" number="3"/></notations></note>
        <note><staff>2</staff><voice>5</voice><notations><slur type="start" number="2"/></notations></note>
        <note><staff>1</staff><voice>1</voice><notations><slur type="start" number="1"/><slur type="stop" number="1"/></notations></note>
        <note><staff>2</staff><voice>5</voice><notations><slur type="stop" number="2"/></notations></note>
        <note><staff>1</staff><voice>1</voice><notations><slur type="stop" number="1"/></notations></note>
        <note><staff>1</staff><voice>1</voice><notations><slur type="other" number="1"/></notations></note>
      </measure>
      <measure number="2">
        <note><staff>1</staff><voice>1</voice><notations><slur type="start" number="1"/></notations></note>
      </measure>
    </part></score-partwise>"""
    root = sanitize_slurs(ET.fromstring(xml))
    notes = root.findall(".//note")
    # Note 0: orphan leading stop removed
    assert notes[0].findall("notations/slur") == []
    # Note 1: unclosed start dropped when Note 2 opens another start
    assert notes[1].findall("notations/slur") == []
    # Note 2: paired start kept with number="1"
    assert [(s.get("type"), s.get("number")) for s in notes[2].findall("notations/slur")] == [("start", "1")]
    # Note 3 (staff 2, voice 5): independent start kept
    assert [(s.get("type"), s.get("number")) for s in notes[3].findall("notations/slur")] == [("start", "1")]
    # Note 4: same-note slurStart_slurStop ordered stop then start cleanly
    assert [(s.get("type"), s.get("number")) for s in notes[4].findall("notations/slur")] == [("stop", "1"), ("start", "1")]
    # Note 5 (staff 2, voice 5): matched stop kept
    assert [(s.get("type"), s.get("number")) for s in notes[5].findall("notations/slur")] == [("stop", "1")]
    # Note 6 (staff 1, voice 1): matched stop kept
    assert [(s.get("type"), s.get("number")) for s in notes[6].findall("notations/slur")] == [("stop", "1")]
    # Note 8 (measure 2): trailing unclosed start at end of part removed
    assert notes[8].findall("notations/slur") == []


def test_strip_layout_breaks():
    xml = """<score-partwise><part id="P1">
      <measure number="1"><print new-system="yes"/></measure>
      <measure number="2"><print new-page="yes" page-number="2"/></measure>
      <measure number="3"><print new-system="yes"><page-layout/></print></measure>
    </part></score-partwise>"""
    root = strip_layout_breaks(ET.fromstring(xml))
    measures = root.findall(".//measure")
    assert measures[0].find("print") is None
    assert measures[1].find("print") is not None
    assert measures[1].find("print").attrib == {"page-number": "2"}
    assert measures[2].find("print") is not None
    assert measures[2].find("print").attrib == {}


def test_merge_basic():
    s1 = score(2, mtitle="Prelude")
    ET.SubElement(s1.findall(".//measure")[1], "print", {"new-system": "yes"})
    merged = merge_scores([s1, score(3, wtitle="W"), score(1)])
    measures = merged.findall("part/measure")
    assert [m.get("number") for m in measures] == [str(i) for i in range(1, 7)]
    words = [w.text for w in merged.iter("words")]
    assert words == ["Prelude", "W", "Page 3"]
    assert len(merged.findall(".//print[@new-page='yes']")) == 0
    assert len(merged.findall(".//print[@new-system='yes']")) == 0
    first = measures[0]
    assert [c.tag for c in first][:2] == ["attributes", "direction"]

    kept = merge_scores(
        [s1, score(3, wtitle="W"), score(1)],
        options=ConversionOptions(keep_line_breaks=True),
    )
    assert len(kept.findall(".//print[@new-page='yes']")) == 2
    assert len(kept.findall(".//print[@new-system='yes']")) == 1


def test_merge_title_replaces_movement_title():
    merged = merge_scores([score(mtitle="x"), score()], title="My Title")
    assert merged.find("movement-title") is None
    assert merged.find("work/work-title").text == "My Title"
    merged2 = merge_scores([score(wtitle="old")], title="New")
    assert merged2.find("work/work-title").text == "New"
    w = score()
    ET.SubElement(w, "work")
    assert merge_scores([w], title="T").find("work/work-title").text == "T"


def test_merge_part_mismatch_warns(caplog):
    with caplog.at_level("WARNING"):
        merged = merge_scores([score(parts=2), score(parts=1), score(parts=3)])
    assert "expected 2" in caplog.text
    assert len(merged.findall("part")) == 2


def test_merge_errors():
    with pytest.raises(MergeError):
        merge_scores([])
    with pytest.raises(MergeError):
        merge_scores([ET.Element("score-partwise")])


def test_merge_movement_without_parts():
    merged = merge_scores([score(), ET.Element("score-partwise")])
    assert len(merged.findall("part/measure")) == 2


def test_merge_files_sorted(tmp_path):
    write_mxl(score(1, mtitle="B"), tmp_path / "x.mvt2.mxl")
    write_mxl(score(1, mtitle="A"), tmp_path / "x.mvt1.mxl")
    out = merge_files(list(tmp_path.glob("*.mxl")), tmp_path / "o" / "x.musicxml")
    assert [w.text for w in read_score(out).iter("words")] == ["A", "B"]


def test_single_page_merge_omits_title_words():
    s = score(2, mtitle="WEST SIDE STORY")
    merged = merge_scores([s], title="west side story")
    assert list(merged.iter("words")) == []

    # Multi-page score with tempo on M1 and running instrument headers suppresses overlapping titles
    p1 = score(1, mtitle="WEST SIDE STORY")
    p1.find("./part-list/score-part").append(ET.fromstring("<part-name>BARITONE</part-name>"))
    d = ET.SubElement(p1.find("./part/measure"), "direction")
    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "Andante maestoso"
    ET.SubElement(d, "sound", tempo="72")
    p2 = score(1, mtitle="BARITONE")
    merged_multi = merge_scores([p1, p2], title="West Side Story", options=ConversionOptions(keep_line_breaks=True))
    assert [w.text for w in merged_multi.iter("words")] == ["Andante maestoso"]
    assert len(merged_multi.findall(".//print[@new-page='yes']")) == 1


def test_reconcile_standard_time_signatures():
    # Empty / single measure -> no-op
    assert reconcile_standard_time_signatures(score(1)) == 0

    def _m(num: int, q_dur: float, *, ts: tuple[str, str] | None = None, rest_meas: bool = False, key: str | None = None, double_bar: bool = False) -> ET.Element:
        m = ET.Element("measure", number=str(num))
        if ts or key or num == 1:
            a = ET.SubElement(m, "attributes")
            if num == 1:
                ET.SubElement(a, "divisions").text = "4"
            if key is not None:
                ET.SubElement(ET.SubElement(a, "key"), "fifths").text = key
            if ts is not None:
                t = ET.SubElement(a, "time")
                ET.SubElement(t, "beats").text = ts[0]
                ET.SubElement(t, "beat-type").text = ts[1]
        n = ET.SubElement(m, "note")
        if rest_meas:
            ET.SubElement(n, "rest", measure="yes")
            ET.SubElement(n, "duration").text = str(int(round(q_dur * 4)))
            ET.SubElement(n, "type").text = "whole"
        else:
            p = ET.SubElement(n, "pitch")
            ET.SubElement(p, "step").text = "C"
            ET.SubElement(p, "octave").text = "4"
            ET.SubElement(n, "duration").text = str(int(round(q_dur * 4)))
        if double_bar:
            ET.SubElement(ET.SubElement(m, "barline", location="right"), "bar-style").text = "light-light"
        return m

    # West Side Story pattern: M1 wrongly labeled 3/4, M1-5 are 4/4 (double bar at M5),
    # M6 is key-change rest bar (3/4), M7-14 are 3/4 (double bar at M14), M15-18 are 4/4.
    root = ET.Element("score-partwise")
    ET.SubElement(ET.SubElement(root, "part-list"), "score-part", id="P1")
    part = ET.SubElement(root, "part", id="P1")
    for i in range(1, 6):
        part.append(_m(i, 4.0, ts=("3", "4") if i == 1 else None, double_bar=(i == 5)))
    part.append(_m(6, 4.0, rest_meas=True, key="-2"))  # stale duration=16 -> should sync to 12 for 3/4
    for i in range(7, 15):
        part.append(_m(i, 3.0, double_bar=(i == 14)))
    for i in range(15, 19):
        part.append(_m(i, 4.0))

    assert reconcile_standard_time_signatures(root) == 1
    ms = part.findall("measure")
    times = [(i + 1, m.findtext("./attributes/time/beats"), m.findtext("./attributes/time/beat-type")) for i, m in enumerate(ms) if m.find("./attributes/time") is not None]
    assert times == [(1, "4", "4"), (6, "3", "4"), (15, "4", "4")]
    assert ms[5].findtext("./note/duration") == "12"
    assert ms[5].find("./note/type") is None

    # Idempotent when re-run
    assert reconcile_standard_time_signatures(root) == 0

    # Preserves 6/8 compound meter and 1-bar pickup without breaking them
    root_68 = ET.Element("score-partwise")
    ET.SubElement(ET.SubElement(root_68, "part-list"), "score-part", id="P1")
    p68 = ET.SubElement(root_68, "part", id="P1")
    p68.append(_m(1, 0.5, ts=("6", "8")))  # 1-eighth pickup
    for i in range(2, 6):
        p68.append(_m(i, 3.0))  # 6/8 = 3 quarters
    assert reconcile_standard_time_signatures(root_68) == 0
    assert (p68.findtext("./measure[@number='1']/attributes/time/beats"), p68.findtext("./measure[@number='1']/attributes/time/beat-type")) == ("6", "8")

    # Standard mode repairs spurious 3:2 tuplets in underfull compound-meter bars (e.g. 6/8 with 6 triplet eighths -> 6 plain eighths)
    from pdf2musescore.musicxml import repair_spurious_tuplets

    root_tup = ET.Element("score-partwise")
    ET.SubElement(ET.SubElement(root_tup, "part-list"), "score-part", id="P1")
    pt = ET.SubElement(root_tup, "part", id="P1")
    for m_no in (1, 2, 3):
        m = ET.SubElement(pt, "measure", number=str(m_no))
        if m_no == 1:
            a = ET.SubElement(m, "attributes")
            ET.SubElement(a, "divisions").text = "12"
            t = ET.SubElement(a, "time")
            ET.SubElement(t, "beats").text = "6"
            ET.SubElement(t, "beat-type").text = "8"
        if m_no in (1, 2):
            for _ in range(6):
                n = ET.SubElement(m, "note")
                ET.SubElement(ET.SubElement(n, "pitch"), "step").text = "C"
                ET.SubElement(n, "duration").text = "6"
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "eighth"
        else:
            # M3 has 6 spurious triplet eighths (dur=4 each -> 24 < 36)
            for idx in range(6):
                n = ET.SubElement(m, "note")
                ET.SubElement(ET.SubElement(n, "pitch"), "step").text = "C"
                ET.SubElement(n, "duration").text = "4"
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "eighth"
                tm = ET.SubElement(n, "time-modification")
                ET.SubElement(tm, "actual-notes").text = "3"
                ET.SubElement(tm, "normal-notes").text = "2"
                if idx in (0, 2, 3, 5):
                    ET.SubElement(ET.SubElement(n, "notations"), "tuplet", type="start" if idx in (0, 3) else "stop")
    reconcile_standard_time_signatures(root_tup)
    m3_notes = pt.find("./measure[@number='3']").findall("note")
    assert [n.findtext("duration") for n in m3_notes] == ["6"] * 6
    assert all(n.find("time-modification") is None and n.find(".//tuplet") is None for n in m3_notes)
    # Multi-voice <backup> alignment when spurious tuplet is repaired
    mv_m = ET.fromstring(
        "<measure number='1'>"
        "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>eighth</type>"
        "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>"
        "<note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>eighth</type>"
        "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>"
        "<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>eighth</type>"
        "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>"
        "<note><pitch><step>F</step><octave>4</octave></pitch><duration>18</duration><voice>1</voice><type>quarter</type><dot/></note>"
        "<backup><duration>30</duration></backup>"
        "<note><pitch><step>C</step><octave>3</octave></pitch><duration>36</duration><voice>2</voice><type>half</type><dot/></note>"
        "</measure>"
    )
    assert repair_spurious_tuplets(mv_m, 36, 12, ("6", "8")) is True
    assert mv_m.findtext("./backup/duration") == "36"


def test_repair_missing_triplets_div6_div4_and_ambiguity_guards():
    # 1) 4/4 with divisions=6: M1 plain 4/4, M2 overfull 9/8 [eighth, eighth, eighth, dotted-half]
    xml_div6 = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
      <measure number="1">
        <attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note>
      </measure>
      <measure number="2">
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>B</step><octave>3</octave></pitch><duration>18</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
    </part></score-partwise>"""
    root6 = ET.fromstring(xml_div6)
    reconcile_standard_time_signatures(root6)
    m2_notes = root6.findall("./part/measure[@number='2']/note")
    assert [n.findtext("duration") for n in m2_notes] == ["2", "2", "2", "18"]
    assert all(n.findtext("./time-modification/actual-notes") == "3" for n in m2_notes[:3])
    assert all(n.findtext("./time-modification/normal-notes") == "2" for n in m2_notes[:3])
    assert m2_notes[3].find("time-modification") is None
    assert m2_notes[0].find("./notations/tuplet").get("type") == "start"
    assert m2_notes[2].find("./notations/tuplet").get("type") == "stop"

    # 2) 4/4 with divisions=4 (not divisible by 3): rescales part divisions x3 -> 12
    xml_div4 = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
      <measure number="1">
        <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
      </measure>
      <measure number="2">
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>B</step><octave>3</octave></pitch><duration>12</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
    </part></score-partwise>"""
    root4 = ET.fromstring(xml_div4)
    reconcile_standard_time_signatures(root4)
    assert root4.findtext("./part/measure[@number='1']/attributes/divisions") == "12"
    assert root4.findtext("./part/measure[@number='1']/note/duration") == "48"
    m2_4 = root4.findall("./part/measure[@number='2']/note")
    assert [n.findtext("duration") for n in m2_4] == ["4", "4", "4", "36"]
    assert all(n.findtext("./time-modification/actual-notes") == "3" for n in m2_4[:3])

    # 3) Ambiguous measure (4 consecutive eighths without unique beam group) and rest-only measure stay untouched
    xml_ambig = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
      <measure number="1">
        <attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note>
      </measure>
      <measure number="2">
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>A</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>B</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>eighth</type></note>
        <note><pitch><step>D</step><octave>4</octave></pitch><duration>15</duration><voice>1</voice><type>half</type></note>
      </measure>
      <measure number="3">
        <note><rest measure="yes"/><duration>24</duration><voice>1</voice></note>
      </measure>
    </part></score-partwise>"""
    root_amb = ET.fromstring(xml_ambig)
    reconcile_standard_time_signatures(root_amb)
    assert [n.findtext("duration") for n in root_amb.findall("./part/measure[@number='2']/note")] == ["3", "3", "3", "3", "15"]
    assert root_amb.find("./part/measure[@number='2']//time-modification") is None


def test_add_courtesy_accidentals_and_transposed():
    xml = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
      <measure number="1">
        <attributes><key><fifths>2</fifths></key></attributes>
        <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><stem>up</stem></note>
        <note><pitch><step>C</step><alter>0</alter><octave>5</octave></pitch><duration>4</duration><stem>down</stem></note>
        <note><rest/><duration>4</duration></note>
      </measure>
      <measure number="2">
        <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>8</duration><stem>up</stem></note>
        <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><stem>up</stem></note>
        <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><tie type="stop"/><stem>down</stem></note>
      </measure>
      <measure number="3">
        <attributes><key><fifths>-1</fifths></key></attributes>
        <note><pitch><step>B</step><alter>0</alter><octave>4</octave></pitch><duration>4</duration><stem>down</stem></note>
      </measure>
      <measure number="4">
        <note><pitch><step>B</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><stem>down</stem></note>
      </measure>
    </part></score-partwise>"""
    root = ET.fromstring(xml)
    # M1 alters F4 (0 vs +1) and C5 (0 vs +1).
    # M2: first F#4 gets cautionary sharp before <stem>; second F#4 does not; tied C#5 stop does not!
    # M3 has key change to -1 (clears prev_altered), alters B4 (natural vs -1).
    # M4: Bb4 gets cautionary flat!
    assert add_courtesy_accidentals(root) == 2

    m2_notes = root.findall("./part/measure[@number='2']/note")
    acc0 = m2_notes[0].find("accidental")
    assert acc0 is not None and acc0.text == "sharp" and acc0.get("cautionary") == "yes"
    assert [c.tag for c in m2_notes[0]].index("accidental") < [c.tag for c in m2_notes[0]].index("stem")
    assert m2_notes[1].find("accidental") is None
    assert m2_notes[2].find("accidental") is None

    m4_note = root.find("./part/measure[@number='4']/note")
    acc_b = m4_note.find("accidental")
    assert acc_b is not None and acc_b.text == "flat" and acc_b.get("cautionary") == "yes"

    # Idempotent
    assert add_courtesy_accidentals(root) == 0


def test_sanitize_dynamics_colliding_and_same_beat_duplicates():
    xml = """<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
      <measure number="1">
        <direction placement="below">
          <direction-type><dynamics><mp/><other-dynamics>più</other-dynamics></dynamics></direction-type>
          <staff>1</staff>
        </direction>
        <direction placement="below">
          <direction-type><dynamics><other-dynamics/></dynamics></direction-type>
          <staff>1</staff>
        </direction>
        <direction placement="below">
          <direction-type><dynamics><other-dynamics>molto</other-dynamics><other-dynamics>p</other-dynamics></dynamics></direction-type>
          <staff>2</staff>
        </direction>
        <note><grace/><pitch><step>C</step><octave>4</octave></pitch></note>
        <direction placement="below">
          <direction-type><dynamics><f/></dynamics></direction-type>
          <staff>2</staff>
        </direction>
        <direction placement="above">
          <direction-type><words>Allegro</words></direction-type>
        </direction>
        <direction placement="below">
          <direction-type><dynamics><other-dynamics>dolce</other-dynamics></dynamics></direction-type>
          <staff>1</staff>
        </direction>
        <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note>
        <direction placement="below">
          <direction-type><dynamics><ff/></dynamics></direction-type>
          <staff>1</staff>
        </direction>
      </measure>
    </part></score-partwise>"""
    root = sanitize_dynamics(ET.fromstring(xml))
    m1 = root.find("./part/measure[@number='1']")
    dyns = m1.findall(".//dynamics")
    # Remaining: staff 1 beat 1 <mp/>, staff 2 beat 1 <f/> (replaces <other-dynamics>molto</other-dynamics>), staff 1 beat 2 <ff/>
    assert len(dyns) == 3
    assert [ch.tag for ch in dyns[0]] == ["mp"]
    assert [ch.tag for ch in dyns[1]] == ["f"]
    assert [ch.tag for ch in dyns[2]] == ["ff"]
    assert root.find(".//other-dynamics") is None

    # Idempotent
    assert len(sanitize_dynamics(root).findall(".//dynamics")) == 3

    # Preserves single valid <other-dynamics> alone on a beat, and removes empty directions cleanly
    xml2 = """<score-partwise><part id="P1"><measure number="1">
      <direction><direction-type/><direction-type><dynamics><other-dynamics>subito</other-dynamics></dynamics></direction-type></direction>
      <direction><direction-type><dynamics><other-dynamics/></dynamics></direction-type></direction>
      <direction><direction-type/></direction>
    </measure></part></score-partwise>"""
    r2 = sanitize_dynamics(ET.fromstring(xml2))
    assert [el.findtext(".//other-dynamics") for el in r2.findall(".//measure/direction")] == ["subito"]


def test_sync_part_transpose_and_multi_page_merge_dedup():
    from pdf2musescore.fullscore.instruments import InstrumentPlaybackProfile

    assert sync_part_transpose(None, InstrumentPlaybackProfile("brass.euphonium", -1, -2, -1, 2, 58)) is False
    empty_part = ET.Element("part", id="P1")
    assert sync_part_transpose(empty_part, InstrumentPlaybackProfile("brass.euphonium", -1, -2, -1, 2, 58)) is False

    # Creates <attributes> after <print> when missing and inserts <transpose> before <directive>
    xml = """<score-partwise>
      <part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>4</divisions><clef><sign>G</sign><line>2</line></clef><directive>Solo</directive></attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration></note>
        </measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(xml)
    apply_instrument_override(root, "BARITONE")
    m1_attrs = root.find("./part/measure[@number='1']/attributes")
    tags = [ch.tag for ch in m1_attrs]
    assert tags.index("transpose") < tags.index("directive")
    assert (
        m1_attrs.findtext("transpose/diatonic"),
        m1_attrs.findtext("transpose/chromatic"),
        m1_attrs.findtext("transpose/octave-change"),
    ) == ("-1", "-2", "-1")

    # Switching back to concert instrument removes <transpose>
    apply_instrument_override(root, "Piano")
    assert root.find(".//transpose") is None

    # Measure without <attributes> still gets <attributes><transpose> after <print>
    no_attr_part = ET.fromstring("<part id='P1'><measure number='1'><print/><note/></measure></part>")
    assert sync_part_transpose(no_attr_part, InstrumentPlaybackProfile("brass.euphonium", -1, -2, -1, 2, 58)) is True
    assert [c.tag for c in no_attr_part.find("measure")] == ["print", "attributes", "note"]

    # Multi-page merge strips duplicate <transpose> from page 2 measure 1
    p1 = copy_score = ET.fromstring(xml)
    p2 = ET.fromstring(xml)
    apply_instrument_override(p1, "BARITONE")
    apply_instrument_override(p2, "BARITONE")
    merged = merge_scores([p1, p2], title="Baritone Part")
    assert len(merged.findall(".//transpose")) == 1
    assert merged.find("./part/measure[@number='1']/attributes/transpose") is not None
    assert merged.find("./part/measure[@number='2']/attributes/transpose") is None

    # Percussion normalization cleans multiple <attributes> inside Measure 1 (e.g. homr split attributes/clef)
    perc_multi_attr = ET.fromstring(
        "<score-partwise><part-list><score-part id='P1'><part-name>Percussion 1</part-name></score-part></part-list>"
        "<part id='P1'><measure number='1'>"
        "<attributes><divisions>4</divisions><key><fifths>-2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
        "<attributes><clef number='1'><sign>F</sign><line>4</line></clef></attributes>"
        "<note><pitch><step>E</step><octave>3</octave></pitch><duration>16</duration></note>"
        "</measure></part></score-partwise>"
    )
    apply_instrument_override(perc_multi_attr, "Percussion 1")
    m1_p = perc_multi_attr.find("./part/measure[@number='1']")
    assert [(c.findtext("sign"), c.findtext("line")) for c in m1_p.findall(".//clef")] == [("percussion", "2")]
    assert [k.findtext("fifths") for k in m1_p.findall(".//key")] == ["0"]
    assert m1_p.findtext("./note/unpitched/display-step") == "C"
    assert m1_p.findtext("./note/unpitched/display-octave") == "5"


def test_merge_files_sort_files_false_preserves_explicit_order(tmp_path):
    def pitched_score(step: str) -> ET.Element:
        s = score(1)
        note = s.find(".//note")
        pitch = ET.SubElement(note, "pitch")
        ET.SubElement(pitch, "step").text = step
        ET.SubElement(pitch, "octave").text = "4"
        return s

    z_first = write_mxl(pitched_score("C"), tmp_path / "z_first.mxl")
    a_second = write_mxl(pitched_score("G"), tmp_path / "a_second.mxl")

    sorted_out = merge_files([z_first, a_second], tmp_path / "sorted.musicxml")
    assert [el.text for el in ET.parse(sorted_out).findall(".//note/pitch/step")] == ["G", "C"]

    ordered_out = merge_files([z_first, a_second], tmp_path / "ordered.musicxml", sort_files=False)
    assert [el.text for el in ET.parse(ordered_out).findall(".//note/pitch/step")] == ["C", "G"]


def test_set_score_part_instrument_section_strings_vs_solo():
    sp_sec = ET.fromstring('<score-part id="P1"><part-name>Part 1</part-name></score-part>')
    prof_sec, is_perc_sec = set_score_part_instrument(sp_sec, "Violin I", section_strings=True)
    assert is_perc_sec is False
    assert prof_sec.sound_id == "strings.group"
    assert prof_sec.midi_program == 49
    assert sp_sec.findtext("part-name") == "Violin I"
    assert sp_sec.findtext("part-abbreviation") == "Vln. I"
    si = sp_sec.find("score-instrument")
    assert [c.tag for c in si] == ["instrument-name", "instrument-sound", "ensemble"]
    assert si.findtext("instrument-name") == "Violins"
    assert si.findtext("instrument-sound") == "strings.group"
    assert sp_sec.findtext("./midi-instrument/midi-program") == "49"

    # Solo override stays strings.violin GM 41 without <ensemble/>
    prof_solo, _ = set_score_part_instrument(sp_sec, "Solo Violin", section_strings=True)
    assert prof_solo.sound_id == "strings.violin"
    assert prof_solo.midi_program == 41
    assert si.find("ensemble") is None
    assert sp_sec.findtext("./midi-instrument/midi-program") == "41"

    # Default section_strings=False stays Solo
    sp_def = ET.fromstring('<score-part id="P2"><part-name>Part 2</part-name></score-part>')
    prof_def, _ = set_score_part_instrument(sp_def, "Violin I")
    assert prof_def.sound_id == "strings.violin"
    assert prof_def.midi_program == 41
    assert sp_def.find("./score-instrument/ensemble") is None


def test_strip_layout_breaks_preserves_section_starts():
    xml = """<score-partwise><part id="P1">
      <measure number="1"><print new-system="yes"/></measure>
      <measure number="2"><print new-system="yes"/></measure>
      <measure number="3"><print new-page="yes" page-number="2"/></measure>
      <measure number="4"><note/></measure>
    </part></score-partwise>"""
    root = strip_layout_breaks(ET.fromstring(xml), preserve_measure_indices={2, 3})
    ms = root.findall("./part/measure")
    # Index 0 stripped, index 1 stripped, index 2 converted from new-page to new-system, index 3 gets new-system inserted
    assert ms[0].find("print") is None
    assert ms[1].find("print") is None
    assert ms[2].find("print").attrib == {"page-number": "2", "new-system": "yes"}
    assert ms[3].find("print").attrib == {"new-system": "yes"}


def test_merge_scores_multi_piece_preserves_breaks_and_suppresses_rehearsal_dup():
    from pdf2musescore.sections import apply_section_heading

    p1 = ET.fromstring("""<score-partwise version="4.0">
      <work><work-title>1. PIECE ONE</work-title></work>
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1"><attributes><divisions>4</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>16</duration></note>
          <barline location="right"><bar-style>light-heavy</bar-style></barline>
        </measure>
        <measure number="2"><print new-system="yes"/>
          <note><pitch><step>F</step><octave>4</octave></pitch><duration>16</duration></note>
          <barline location="right"><bar-style>light-heavy</bar-style></barline>
        </measure>
      </part>
    </score-partwise>""")
    apply_section_heading(p1, "2. PIECE TWO", measure_index=1)

    p2 = ET.fromstring("""<score-partwise version="4.0">
      <work><work-title>40</work-title></work>
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <direction placement="above"><direction-type><rehearsal enclosure="square">40</rehearsal></direction-type></direction>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration></note>
        </measure>
        <measure number="2"><print new-system="yes"/>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>16</duration></note>
        </measure>
      </part>
    </score-partwise>""")
    apply_section_heading(p2, "3. PIECE THREE", measure_index=1)

    p3 = ET.fromstring("""<score-partwise version="4.0">
      <work><work-title>4. PIECE FOUR</work-title></work>
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1"><note><pitch><step>E</step><octave>4</octave></pitch><duration>16</duration></note></measure>
      </part>
    </score-partwise>""")

    merged = merge_scores([p1, p2, p3], title="Chorales", options=ConversionOptions(keep_line_breaks=False))
    ms = merged.findall("./part/measure")
    assert len(ms) == 5

    words_by_m = [[w.text for w in m.findall("./direction/direction-type/words")] for m in ms]
    assert words_by_m == [
        ["1. PIECE ONE"],
        ["2. PIECE TWO"],
        [],  # "40" suppressed because it matches sys0 <rehearsal>40</rehearsal>
        ["3. PIECE THREE"],
        ["4. PIECE FOUR"],
    ]
    # System breaks preserved ONLY on section starts (M2, M4, M5), NOT on continuation page M3
    breaks = [i + 1 for i, m in enumerate(ms) if m.find("./print[@new-system='yes']") is not None]
    assert breaks == [2, 4, 5]
    # Courtesy accidental reset at section boundary M2: F4 after F#4 in M1 does NOT emit cautionary natural
    assert ms[1].find("./note/accidental[@cautionary='yes']") is None


# --- Tuplet sanitizing (#51) -------------------------------------------------
# divisions=12: plain eighth=6, triplet eighth=4, triplet 16th=2, triplet quarter=8.

_TM = "<time-modification><actual-notes>{a}</actual-notes><normal-notes>{n}</normal-notes>{extra}</time-modification>"


def _tn(dur, *, chord=False, voice=1, staff=1, ratio=(3, 2), typ=None, dots=0, grace=False, tm_extra=""):
    parts = ["<note>"]
    if grace:
        parts.append("<grace/>")
    if chord:
        parts.append("<chord/>")
    parts.append("<pitch><step>C</step><octave>4</octave></pitch>")
    if not grace:
        parts.append(f"<duration>{dur}</duration>")
    parts.append(f"<voice>{voice}</voice>")
    if typ:
        parts.append(f"<type>{typ}</type>")
    parts.append("<dot/>" * dots)
    if ratio:
        parts.append(_TM.format(a=ratio[0], n=ratio[1], extra=tm_extra))
    parts.append(f"<staff>{staff}</staff></note>")
    return "".join(parts)


def _plain(dur, **kw):
    return _tn(dur, ratio=None, **kw)


def _score(*measures, beats=4, beat_type=4, divisions=12):
    body = []
    for i, m in enumerate(measures, start=1):
        attrs = (
            f"<attributes><divisions>{divisions}</divisions><time><beats>{beats}</beats>"
            f"<beat-type>{beat_type}</beat-type></time></attributes>"
            if i == 1
            else ""
        )
        body.append(f'<measure number="{i}">{attrs}{m}</measure>')
    return ET.fromstring(f'<score-partwise><part id="P1">{"".join(body)}</part></score-partwise>')


def _tuplet_marks(root):
    out = []
    for i, n in enumerate(root.iter("note")):
        for t in n.iter("tuplet"):
            out.append((i, t.get("type")))
    return out


def _assert_measures_fill_time(root, beats=4, beat_type=4, divisions=12):
    slot = divisions * beats * 4 // beat_type
    for m in root.iter("measure"):
        sums = {}
        for n in m.findall("note"):
            if n.find("chord") is not None or n.find("grace") is not None:
                continue
            k = (n.findtext("voice"), n.findtext("staff"))
            sums[k] = sums.get(k, 0) + int(n.findtext("duration"))
        for k, total in sums.items():
            assert total == slot, f"measure {m.get('number')} voice/staff {k}: {total} != {slot}"


def test_sanitize_triplet_with_chords_marks_main_notes_only():
    m = (
        _tn(4) + _tn(4, chord=True) + _tn(4) + _tn(4, chord=True, ratio=None) + _tn(4)
        + _tn(4) + _tn(4) + _tn(4)
        + _plain(24)
    )
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == [(0, "start"), (4, "stop"), (5, "start"), (7, "stop")]
    notes = list(root.iter("note"))
    assert all(n.find("time-modification") is not None for n in notes[:8])  # chord sibling synced
    assert not any(n.find("chord") is not None and n.find(".//tuplet") is not None for n in notes)
    _assert_measures_fill_time(root)


def test_sanitize_quarter_plus_eighth_and_separate_voice_staff():
    m = _tn(8, typ="quarter") + _tn(4, typ="eighth") + _plain(36)
    m += "<backup><duration>48</duration></backup>"
    m += _tn(8, voice=2, staff=2, typ="quarter") + _tn(4, voice=2, staff=2, typ="eighth") + _plain(36, voice=2, staff=2)
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == [(0, "start"), (1, "stop"), (3, "start"), (4, "stop")]
    _assert_measures_fill_time(root)


def test_sanitize_interleaved_voices_with_backup():
    m = _tn(4) + _tn(4) + "<backup><duration>8</duration></backup>" + _tn(4, voice=2) + _tn(4, voice=2) + _tn(4, voice=2)
    m += "<forward><duration>4</duration><voice>2</voice></forward>"
    root = sanitize_score(_score(m))
    # Voice 1 holds only two triplet eighths (orphaned); voice 2 holds a complete triplet.
    assert _tuplet_marks(root) == [(2, "start"), (4, "stop")]
    notes = list(root.iter("note"))
    assert [n.findtext("duration") for n in notes[:2]] == ["6", "6"]


@pytest.mark.parametrize(
    "durs,types,dots",
    [
        ([6, 2, 4], ["eighth", "16th", "eighth"], [1, 0, 0]),
        ([4, 2, 2, 4], ["eighth", "16th", "16th", "eighth"], [0, 0, 0, 0]),
        ([4, 4, 2, 2], ["eighth", "eighth", "16th", "16th"], [0, 0, 0, 0]),
        ([8, 4], ["quarter", "eighth"], [0, 0]),
    ],
)
def test_sanitize_subdivided_triplet_stays_one_group(durs, types, dots):
    m = "".join(_tn(d, typ=t, dots=k) for d, t, k in zip(durs, types, dots)) + _plain(48 - sum(durs))
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == [(0, "start"), (len(durs) - 1, "stop")]
    _assert_measures_fill_time(root)


def test_sanitize_other_ratios_and_ratio_change_splits_runs():
    # 5:4 quintuplet sixteenths with divisions=20 (plain 16th=5, quintuplet 16th=4).
    m = "".join(_tn(4, ratio=(5, 4), typ="16th") for _ in range(5)) + _plain(60)
    root = sanitize_score(_score(m, divisions=20))
    assert _tuplet_marks(root) == [(0, "start"), (4, "stop")]
    _assert_measures_fill_time(root, divisions=20)

    # 3:2 triplet immediately followed by a 2:3 duplet in 6/8 (divisions=12: duplet eighth = 9).
    m2 = _tn(4) + _tn(4) + _tn(4) + _tn(9, ratio=(2, 3)) + _tn(9, ratio=(2, 3)) + _plain(6)
    root2 = sanitize_score(_score(m2, beats=6, beat_type=8))
    assert _tuplet_marks(root2) == [(0, "start"), (2, "stop"), (3, "start"), (4, "stop")]
    _assert_measures_fill_time(root2, beats=6, beat_type=8)


def test_sanitize_normal_type_is_honored():
    extra = "<normal-type>eighth</normal-type>"
    m = _tn(8, typ="quarter", tm_extra=extra) + _tn(4, typ="eighth", tm_extra=extra) + _plain(36)
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == [(0, "start"), (1, "stop")]


def test_sanitize_grace_inside_tuplet_does_not_split_it():
    m = _tn(4) + _tn(0, grace=True, ratio=None) + _tn(4) + _tn(0, grace=True) + _tn(4) + _plain(36)
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == [(0, "start"), (4, "stop")]
    notes = list(root.iter("note"))
    assert notes[3].find("time-modification") is None
    _assert_measures_fill_time(root)


def test_sanitize_forward_ends_run():
    m = _tn(4) + _tn(4) + "<forward><duration>4</duration><voice>1</voice></forward>" + _tn(4) + _plain(36)
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == []
    assert [n.findtext("duration") for n in list(root.iter("note"))[:3]] == ["6", "6", "6"]


def test_sanitize_incomplete_chorded_tuplet_restores_chord_durations():
    m = _tn(4) + _tn(4, chord=True) + _plain(42)
    root = sanitize_score(_score(m))
    notes = list(root.iter("note"))
    assert _tuplet_marks(root) == []
    assert [n.findtext("duration") for n in notes[:2]] == ["6", "6"]
    assert all(n.find("time-modification") is None for n in notes)


def test_sanitize_invalid_time_modification_removed():
    m = _tn(6, ratio=(0, 2)) + _tn(6, ratio=(1, 1)) + _plain(36)
    root = sanitize_score(_score(m))
    assert all(n.find("time-modification") is None for n in root.iter("note"))
    assert _tuplet_marks(root) == []
    _assert_measures_fill_time(root)


@pytest.mark.parametrize(
    "spec,groups",
    [
        # adjacent dotted-rhythm triplets stay beat-sized
        ([(6, "eighth", 1), (2, "16th", 0), (4, "eighth", 0)] * 2, [(0, 2), (3, 5)]),
        ([(4, "eighth", 0)] * 3 + [(6, "eighth", 1), (2, "16th", 0), (4, "eighth", 0)], [(0, 2), (3, 5)]),
        # eighth triplet then quarter+eighth triplet; two quarter+eighth triplets
        ([(4, "eighth", 0)] * 3 + [(8, "quarter", 0), (4, "eighth", 0)], [(0, 2), (3, 4)]),
        ([(8, "quarter", 0), (4, "eighth", 0)] * 2, [(0, 1), (2, 3)]),
        # genuine two-beat quarter triplet; two half-beat 16th triplets
        ([(8, "quarter", 0)] * 3, [(0, 2)]),
        ([(2, "16th", 0)] * 6, [(0, 2), (3, 5)]),
    ],
)
def test_sanitize_adjacent_triplets_split_by_beat(spec, groups):
    m = "".join(_tn(d, typ=t, dots=k) for d, t, k in spec) + _plain(48 - sum(d for d, _, _ in spec))
    root = sanitize_score(_score(m))
    expected = [x for a, b in groups for x in ((a, "start"), (b, "stop"))]
    assert _tuplet_marks(root) == expected
    _assert_measures_fill_time(root)


def test_sanitize_partial_dotted_triplet_never_marks_single_note():
    m = _tn(6, typ="eighth", dots=1) + _tn(2, typ="16th") + _plain(36)
    root = sanitize_score(_score(m))
    assert _tuplet_marks(root) == []
    notes = list(root.iter("note"))
    assert all(n.find("time-modification") is None for n in notes)
    assert [n.findtext("duration") for n in notes[:2]] == ["9", "3"]


def test_sanitize_chord_after_backup_is_not_attached_to_previous_voice():
    m = _plain(48) + "<backup><duration>48</duration></backup>"
    m += _tn(4, voice=2, chord=True) + _tn(4, voice=2) + _tn(4, voice=2) + _plain(36, voice=2)
    root = sanitize_score(_score(m))
    # The stray chord note after <backup> starts its own event instead of joining voice 1's note.
    assert _tuplet_marks(root) == [(1, "start"), (3, "stop")]


def test_sanitize_strips_stray_time_mod_on_chord_of_plain_note():
    m = _plain(12) + _tn(12, chord=True) + _plain(36)
    root = sanitize_score(_score(m))
    assert all(n.find("time-modification") is None for n in root.iter("note"))
    assert list(root.iter("note"))[1].findtext("duration") == "12"


# --- Orphan grace-note sanitizing (#59) --------------------------------------


def _grace(step="G", octave=4, *, voice=1, staff=1, slur=None, tie=None):
    parts = [f"<note><grace/><pitch><step>{step}</step><octave>{octave}</octave></pitch>"]
    if tie:
        parts.append(f'<tie type="{tie}"/>')
    parts.append(f"<voice>{voice}</voice><type>eighth</type>")
    notations = []
    if slur:
        notations.append(f'<slur type="{slur}" number="1"/>')
    if tie:
        notations.append(f'<tied type="{tie}"/>')
    if notations:
        parts.append(f"<notations>{''.join(notations)}</notations>")
    parts.append(f"<staff>{staff}</staff></note>")
    return "".join(parts)


def _pitched(step="C", octave=4, dur=24, *, voice=1, staff=1, slur=None, tie=None):
    parts = [f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{dur}</duration>"]
    if tie:
        parts.append(f'<tie type="{tie}"/>')
    parts.append(f"<voice>{voice}</voice><type>half</type>")
    notations = []
    if slur:
        notations.append(f'<slur type="{slur}" number="1"/>')
    if tie:
        notations.append(f'<tied type="{tie}"/>')
    if notations:
        parts.append(f"<notations>{''.join(notations)}</notations>")
    parts.append(f"<staff>{staff}</staff></note>")
    return "".join(parts)


def test_sanitize_orphan_grace_only_measure_inserts_rest_and_preserves_valid_graces():
    # divisions=8, 3/4 time -> whole measure duration = 8 * 3 * 4 / 4 = 24
    m1 = _grace("D", 5, slur="start") + _pitched("C", 5, 24, slur="stop")
    m2 = _grace("E", 5, slur="start") + _grace("F", 5, slur="stop")
    m3 = _pitched("C", 5, 24) + _grace("B", 4, slur="start") + _grace("C", 5, slur="stop")
    root = sanitize_score(_score(m1, m2, m3, beats=3, beat_type=4, divisions=8))
    measures = root.findall("./part/measure")

    # M1 pre-grace + slur preserved untouched
    m1_notes = measures[0].findall("note")
    assert len(m1_notes) == 2
    assert m1_notes[0].find("grace") is not None
    assert m1_notes[0].find("./notations/slur").get("type") == "start"
    assert m1_notes[1].find("./notations/slur").get("type") == "stop"

    # M2 orphan graces removed, dangling slurs gone, whole-measure rest inserted with dur=24
    m2_notes = measures[1].findall("note")
    assert len(m2_notes) == 1
    assert m2_notes[0].find("grace") is None
    assert m2_notes[0].find("rest").get("measure") == "yes"
    assert m2_notes[0].findtext("duration") == "24"
    assert m2_notes[0].findtext("voice") == "1"
    assert m2_notes[0].findtext("staff") == "1"
    assert measures[1].find(".//slur") is None

    # M3 post-grace (Nachschlag) preserved untouched
    m3_notes = measures[2].findall("note")
    assert len(m3_notes) == 3
    assert m3_notes[1].find("grace") is not None
    assert m3_notes[2].find("grace") is not None


def test_sanitize_orphan_grace_before_existing_rest_does_not_duplicate_rest():
    m = _grace("A", 4, slur="start") + "<note><rest/><duration>48</duration><voice>1</voice><staff>1</staff></note>"
    root = sanitize_score(_score(m))
    notes = root.findall("./part/measure/note")
    assert len(notes) == 1
    assert notes[0].find("grace") is None
    rest = notes[0].find("rest")
    assert rest is not None and rest.get("measure") is None
    assert notes[0].findtext("duration") == "48"
    assert root.find(".//slur") is None


def test_sanitize_orphan_grace_strips_partner_ties_and_keeps_valid_ties():
    # Voice 1: M1 pitched C4 ties into M2 orphan grace C4; M3 orphan grace F4 ties into M4 pitched F4.
    # Voice 2: M1 pitched G3 has a valid tie into M2 pitched G3 (must remain untouched).
    m1 = (
        _pitched("C", 4, 48, voice=1, tie="start")
        + "<backup><duration>48</duration></backup>"
        + _pitched("G", 3, 48, voice=2, tie="start")
    )
    m2 = (
        _grace("C", 4, voice=1, tie="stop")
        + "<backup><duration>48</duration></backup>"
        + _pitched("G", 3, 48, voice=2, tie="stop")
    )
    m3 = _grace("F", 4, voice=1, tie="start")
    m4 = _pitched("F", 4, 48, voice=1, tie="stop")

    root = sanitize_score(_score(m1, m2, m3, m4))
    measures = root.findall("./part/measure")

    # M1 voice 1 C4 had its dangling start tie stripped
    m1_v1 = [n for n in measures[0].findall("note") if n.findtext("voice") == "1"][0]
    assert m1_v1.find("tie") is None
    assert m1_v1.find("./notations/tied") is None

    # M4 voice 1 F4 had its dangling stop tie stripped
    m4_v1 = measures[3].findall("note")[0]
    assert m4_v1.find("tie") is None
    assert m4_v1.find("./notations/tied") is None

    # M1->M2 voice 2 valid G3 tie remained completely intact
    m1_v2 = [n for n in measures[0].findall("note") if n.findtext("voice") == "2"][0]
    m2_v2 = [n for n in measures[1].findall("note") if n.findtext("voice") == "2"][0]
    assert m1_v2.find("tie").get("type") == "start"
    assert m1_v2.find("./notations/tied").get("type") == "start"
    assert m2_v2.find("tie").get("type") == "stop"
    assert m2_v2.find("./notations/tied").get("type") == "stop"


def test_sanitize_orphan_grace_grand_staff_inserts_backup_and_rest_before_barline():
    m1 = (
        _pitched("C", 5, 48, voice=1, staff=1)
        + _grace("E", 3, voice=5, staff=2)
        + '<barline location="right"><bar-style>light-heavy</bar-style></barline>'
    )
    root = sanitize_score(_score(m1))
    measure = root.find("./part/measure")
    children = list(measure)

    # Orphan grace on staff 2 is gone; staff 1 pitched note remains
    notes = measure.findall("note")
    assert len(notes) == 2
    assert all(n.find("grace") is None for n in notes)

    # Right barline remains the final element, preceded by <backup> and <rest measure="yes"/> on staff 2
    assert children[-1].tag == "barline"
    assert children[-1].get("location") == "right"
    assert children[-3].tag == "backup"
    assert children[-3].findtext("duration") == "48"
    rest_note = children[-2]
    assert rest_note.tag == "note"
    assert rest_note.find("rest").get("measure") == "yes"
    assert rest_note.findtext("duration") == "48"
    assert rest_note.findtext("voice") == "5"
    assert rest_note.findtext("staff") == "2"


def test_sanitize_empty_measure_without_orphan_grace_is_untouched():
    m1 = _pitched("C", 4, 48)
    m2 = '<barline location="right"><bar-style>light-light</bar-style></barline>'
    root = sanitize_score(_score(m1, m2))
    m2_el = root.findall("./part/measure")[1]
    assert [ch.tag for ch in m2_el] == ["barline"]
    assert m2_el.find("note") is None
    assert m2_el.find(".//rest") is None


def test_apply_clef_override_clears_mid_score_cue_clefs_and_preserves_staff2():
    from pdf2musescore.musicxml import apply_clef_override

    xml = """<score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes>
            <divisions>4</divisions>
            <staves>2</staves>
            <clef number="1"><sign>G</sign><line>2</line></clef>
            <clef number="2"><sign>F</sign><line>4</line></clef>
          </attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><staff>1</staff></note>
        </measure>
        <measure number="2">
          <attributes><clef><sign>C</sign><line>3</line></clef></attributes>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>16</duration><staff>1</staff></note>
        </measure>
        <measure number="3">
          <attributes>
            <key><fifths>1</fifths></key>
            <clef number="1"><sign>C</sign><line>4</line></clef>
            <clef number="2"><sign>F</sign><line>4</line></clef>
          </attributes>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>16</duration><staff>1</staff></note>
        </measure>
        <measure number="4">
          <attributes><clef number="1"><sign>F</sign><line>4</line></clef></attributes>
          <note><pitch><step>F</step><octave>4</octave></pitch><duration>16</duration><staff>1</staff></note>
        </measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(xml)
    apply_clef_override(root, "alto")

    measures = root.findall("./part/measure")
    # Measure 1 keeps ONE primary clef set to alto (C/3) and preserves staff 2 bass clef (F/4)
    m1_clefs = measures[0].findall("./attributes/clef")
    assert [(c.get("number"), c.findtext("sign"), c.findtext("line")) for c in m1_clefs] == [
        ("1", "C", "3"),
        ("2", "F", "4"),
    ]
    # Measure 2 & Measure 4 mid-score primary cue clefs removed and empty <attributes> pruned
    assert measures[1].findall("attributes") == []
    assert measures[3].findall("attributes") == []
    # Measure 3 primary C4 cue clef removed while <key> and <clef number="2"> remain intact
    m3_attrs = measures[2].findall("attributes")
    assert len(m3_attrs) == 1
    assert m3_attrs[0].findtext("./key/fifths") == "1"
    m3_clefs = m3_attrs[0].findall("clef")
    assert [(c.get("number"), c.findtext("sign"), c.findtext("line")) for c in m3_clefs] == [
        ("2", "F", "4"),
    ]


def test_sanitize_orphan_grace_grand_staff_cursor_cases():
    # (a) Staff 1 has only orphan grace and Staff 2 has pitched notes before any backup:
    # cursor is +48 after Staff 2's pitched note -> <backup>48</backup> inserted before Staff 1 rest.
    m_staff1_orphan = (
        _grace("C", 5, voice=1, staff=1)
        + _pitched("C", 3, 48, voice=5, staff=2)
        + '<barline location="right"><bar-style>light-heavy</bar-style></barline>'
    )
    root_a = sanitize_score(_score(m_staff1_orphan))
    ch_a = list(root_a.find("./part/measure"))
    # children: attributes, staff2 pitched note, backup(48), staff1 whole-measure rest, barline
    assert ch_a[-3].tag == "backup"
    assert ch_a[-3].findtext("duration") == "48"
    assert ch_a[-2].tag == "note"
    assert ch_a[-2].find("rest").get("measure") == "yes"
    assert ch_a[-2].findtext("staff") == "1"
    assert ch_a[-2].findtext("voice") == "1"
    assert ch_a[-1].tag == "barline"

    # (b) Staff 1 has pitched notes + pre-existing <backup>48</backup> + Staff 2 orphan grace only:
    # cursor is 48 - 48 == 0 -> NO duplicate <backup> emitted before Staff 2 rest.
    m_staff2_with_backup = (
        _pitched("C", 5, 48, voice=1, staff=1)
        + "<backup><duration>48</duration></backup>"
        + _grace("E", 3, voice=5, staff=2)
        + '<barline location="right"><bar-style>light-heavy</bar-style></barline>'
    )
    root_b = sanitize_score(_score(m_staff2_with_backup))
    measure_b = root_b.find("./part/measure")
    assert len(measure_b.findall("backup")) == 1
    ch_b = list(measure_b)
    assert ch_b[-3].tag == "backup"
    assert ch_b[-2].tag == "note"
    assert ch_b[-2].find("rest").get("measure") == "yes"
    assert ch_b[-2].findtext("staff") == "2"
    assert ch_b[-2].findtext("voice") == "5"
    assert ch_b[-1].tag == "barline"


def test_apply_clef_override_prunes_emptied_m1_attributes_and_inserts_before_transpose():
    from pdf2musescore.musicxml import apply_clef_override

    # (a) Emptied second <attributes> in Measure 1 is pruned when duplicate primary clef is removed
    xml_dup_m1 = """<score-partwise version="4.0">
      <part id="P1">
        <measure number="1">
          <attributes><divisions>4</divisions><clef><sign>G</sign><line>2</line></clef></attributes>
          <attributes><clef number="1"><sign>F</sign><line>4</line></clef></attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration></note>
        </measure>
      </part>
    </score-partwise>"""
    r_dup = apply_clef_override(ET.fromstring(xml_dup_m1), "bass")
    m1_attrs = r_dup.findall("./part/measure/attributes")
    assert len(m1_attrs) == 1
    assert m1_attrs[0].findtext("./clef/sign") == "F"
    assert m1_attrs[0].findtext("./clef/line") == "4"

    # (b) Newly created <clef> in Measure 1 is inserted before <transpose>
    xml_no_clef = """<score-partwise version="4.0">
      <part id="P1">
        <measure number="1">
          <attributes>
            <divisions>4</divisions>
            <transpose><chromatic>-2</chromatic></transpose>
          </attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration></note>
        </measure>
      </part>
    </score-partwise>"""
    r_tr = apply_clef_override(ET.fromstring(xml_no_clef), "treble")
    attr_tags = [ch.tag for ch in r_tr.find("./part/measure/attributes")]
    assert attr_tags == ["divisions", "clef", "transpose"]
    assert r_tr.findtext("./part/measure/attributes/clef/sign") == "G"
    assert r_tr.findtext("./part/measure/attributes/clef/line") == "2"


def test_instrument_abbreviation_collapses_double_periods():
    sp_auto = ET.fromstring('<score-part id="P1"><part-name>Part 1</part-name></score-part>')
    set_score_part_instrument(sp_auto, "VIOLINE.")
    assert sp_auto.findtext("part-abbreviation") == "Vln."
    assert ".." not in (sp_auto.findtext("part-abbreviation") or "")

    sp_explicit = ET.fromstring('<score-part id="P1"><part-name>Part 1</part-name></score-part>')
    set_score_part_instrument(sp_explicit, "VIOLINE.", abbreviation="Vln..")
    assert sp_explicit.findtext("part-abbreviation") == "Vln."
    assert ".." not in (sp_explicit.findtext("part-abbreviation") or "")

    root = score(n_measures=1, parts=1)
    apply_instrument_override(root, "VIOLINE.")
    part_abbr = root.findtext("./part-list/score-part/part-abbreviation")
    assert part_abbr == "Vln."
    assert ".." not in (part_abbr or "")
