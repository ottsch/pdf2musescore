"""Integration: Bach PDF -> homr AI -> combined MusicXML -> .mscz (real tools)."""

import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from pdf2musescore.deps import MUSESCORE, find_tool
from pdf2musescore.engines.homr_engine import HomrEngine
from pdf2musescore.exporters.musescore import MuseScoreExporter
from pdf2musescore.musicxml import (
    apply_clef_override,
    merge_files,
    read_score,
    sanitize_score,
    set_score_part_instrument,
    write_musicxml,
)
from pdf2musescore.tempo import MarkingKind, TempoMarking, apply_tempo_marking

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "bach_cello_suite_2.pdf"
OUT = ROOT / "tmp" / "integration" / "e2e_combined"

pytestmark = pytest.mark.integration


def test_pdf_to_combined_mscz():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")
    pages = HomrEngine(dpi=200).recognize(FIXTURE, OUT / "omr")
    xml = merge_files(pages, OUT / "bach.musicxml", title="Bach - Cello Suite No. 2")
    root = read_score(xml)
    assert len(root.findall(".//measure")) > 50
    assert len(list(root.iter("words"))) >= len(pages)
    assert root.findall(".//rehearsal") == []
    assert len(root.findall(".//slur")) > 0, "Expected homr 0.7+ to preserve slurs"
    assert root.findall(".//print[@new-system]") == []
    assert root.findall(".//print[@new-page]") == []
    assert root.findtext("./part-list/score-part/part-name") == "Piano"
    assert root.findtext("./part-list/score-part/score-instrument/instrument-sound") == "keyboard.piano"
    assert root.findtext("./part-list/score-part/midi-instrument/midi-program") == "1"

    mscz = MuseScoreExporter(ms).export(xml, OUT / "bach.mscz")
    assert zipfile.is_zipfile(mscz)
    with zipfile.ZipFile(mscz) as z:
        mscx_files = [n for n in z.namelist() if n.endswith(".mscx")]
        assert mscx_files
        mscx_txt = z.read(mscx_files[0]).decode("utf-8", errors="replace")
        assert mscx_txt.count("<Slur") > 50, "Expected slurs to survive MuseScore 4 import"
        assert mscx_txt.count("<LayoutBreak") == 0, "Expected zero forced system/page breaks in .mscx"
        assert "<trackName>Voice</trackName>" not in mscx_txt
        assert "voice.vocals" not in mscx_txt
        assert "<trackName>Piano</trackName>" in mscx_txt


def test_musescore_instrument_mixer_names():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    raw_xml = """<score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Voice</part-name><score-instrument id="P1-I1"><instrument-name>Voice</instrument-name><instrument-sound>voice</instrument-sound></score-instrument><midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>54</midi-program></midi-instrument></score-part>
        <score-part id="P2"><part-name>Voice</part-name><score-instrument id="P2-I1"><instrument-name>Voice</instrument-name><instrument-sound>voice</instrument-sound></score-instrument><midi-instrument id="P2-I1"><midi-channel>2</midi-channel><midi-program>54</midi-program></midi-instrument></score-part>
        <score-part id="P3"><part-name>Voice</part-name><score-instrument id="P3-I1"><instrument-name>Voice</instrument-name><instrument-sound>voice</instrument-sound></score-instrument><midi-instrument id="P3-I1"><midi-channel>3</midi-channel><midi-program>54</midi-program></midi-instrument></score-part>
      </part-list>
      <part id="P1"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure></part>
      <part id="P2"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure></part>
      <part id="P3"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure></part>
    </score-partwise>"""
    root = ET.fromstring(raw_xml)
    for idx, (sp, inst) in enumerate(zip(root.findall("./part-list/score-part"), ("Violin I", "Viola", "Violoncello"))):
        set_score_part_instrument(sp, inst, pitched_channel_index=idx)

    xml_path = write_musicxml(root, OUT / "strings_mixer.musicxml")
    mscz = MuseScoreExporter(ms).export(xml_path, OUT / "strings_mixer.mscz")
    with zipfile.ZipFile(mscz) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    track_names = [p.findtext("trackName") for p in mscx_root.findall("./Score/Part")]
    inst_ids = [p.findtext("./Instrument/instrumentId") for p in mscx_root.findall("./Score/Part")]
    assert track_names == ["Violin I", "Viola", "Violoncello"]
    assert inst_ids == ["strings.violin", "strings.viola", "strings.cello"]
    assert all("voice" not in (t or "").lower() for t in track_names + inst_ids)


def test_musescore_tempo_import():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    raw_xml = """<score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Piano</part-name><score-instrument id="P1-I1"><instrument-name>Piano</instrument-name><instrument-sound>keyboard.piano</instrument-sound></score-instrument><midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>1</midi-program></midi-instrument></score-part>
      </part-list>
      <part id="P1"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <direction placement="below"><direction-type><dynamics><mp/><other-dynamics>più</other-dynamics></dynamics></direction-type><staff>1</staff></direction>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
      </measure></part>
    </score-partwise>"""
    from pdf2musescore.musicxml import sanitize_dynamics

    root = sanitize_dynamics(ET.fromstring(raw_xml))
    assert apply_tempo_marking(root, TempoMarking(text="Adagio affetuoso", bpm=72)) is True
    assert apply_tempo_marking(root, TempoMarking(text="tranq.", is_expression=True)) is True

    xml_path = write_musicxml(root, OUT / "tempo_import.musicxml")
    mscz = MuseScoreExporter(ms).export(xml_path, OUT / "tempo_import.mscz")
    with zipfile.ZipFile(mscz) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    tempos = mscx_root.findall(".//Tempo")
    assert tempos, "Expected MuseScore 4 to import <Tempo> element"
    assert abs(float(tempos[0].findtext("tempo") or "0") - 1.2) < 0.05
    tempo_xml = ET.tostring(tempos[0], encoding="unicode")
    assert "Adagio affetuoso " in tempo_xml
    assert "tranq." in "".join("".join(st.itertext()) for st in mscx_root.findall(".//StaffText/text"))
    dyn_subtypes = [d.findtext("subtype") for d in mscx_root.findall(".//Dynamic")]
    assert dyn_subtypes == ["mp"]


def test_musescore_courtesy_accidental_import():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    from pdf2musescore.musicxml import add_courtesy_accidentals

    raw_xml = """<score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>4</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>F</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(raw_xml)
    assert add_courtesy_accidentals(root) == 1
    xml_path = write_musicxml(root, OUT / "courtesy_acc.musicxml")
    mscz = MuseScoreExporter(ms).export(xml_path, OUT / "courtesy_acc.mscz")
    with zipfile.ZipFile(mscz) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    m2_note = mscx_root.findall("./Score/Staff/Measure")[1].find(".//Note")
    assert m2_note is not None
    assert m2_note.findtext("./Accidental/subtype") == "accidentalSharp"


def test_chamber_quartet_post_repair_labels_and_midpage_tempo():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    e2e_dir = OUT / "chamber_quartet_37"
    e2e_dir.mkdir(parents=True, exist_ok=True)
    src_xml = e2e_dir / "quartet_src.musicxml"
    src_pdf = e2e_dir / "quartet_src.pdf"

    def _measure(num: int, clef_sign: str, clef_line: str, step: str, octave: int, *,
                 staves: int = 1, new_sys: bool = False, tempo: tuple[str, int] | None = None) -> str:
        attrs = ""
        if num == 1:
            st_el = f"<staves>{staves}</staves><part-symbol>brace</part-symbol>" if staves == 2 else ""
            c2 = "<clef number='2'><sign>F</sign><line>4</line></clef>" if staves == 2 else ""
            c1_num = " number='1'" if staves == 2 else ""
            attrs = (
                f"<attributes><divisions>4</divisions><key><fifths>0</fifths></key>"
                f"<time><beats>4</beats><beat-type>4</beat-type></time>{st_el}"
                f"<clef{c1_num}><sign>{clef_sign}</sign><line>{clef_line}</line></clef>{c2}</attributes>"
            )
        pr = "<print new-system='yes'/>" if new_sys else ""
        tdir = ""
        if tempo is not None:
            word, bpm = tempo
            tdir = (
                f"<direction placement='above'><direction-type><words>{word}</words>"
                f"<metronome><beat-unit>quarter</beat-unit><per-minute>{bpm}</per-minute></metronome>"
                f"</direction-type><sound tempo='{bpm}'/></direction>"
            )
        notes = "".join(
            f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>4</duration><voice>1</voice><type>quarter</type>"
            f"{'<staff>1</staff>' if staves == 2 else ''}</note>"
            for _ in range(4)
        )
        if staves == 2:
            notes += "<backup><duration>16</duration></backup>" + "".join(
                f"<note><pitch><step>C</step><octave>3</octave></pitch>"
                f"<duration>4</duration><voice>2</voice><type>quarter</type><staff>2</staff></note>"
                for _ in range(4)
            )
        return f"<measure number='{num}'>{pr}{attrs}{tdir}{notes}</measure>"

    specs = [
        ("P1", "Violin", "Vln.", "strings.violin", 41, "G", "2", "G", 4, 1),
        ("P2", "Viola", "Vla.", "strings.viola", 42, "C", "3", "C", 4, 1),
        ("P3", "Violoncello", "Vc.", "strings.cello", 43, "F", "4", "C", 3, 1),
        ("P4", "Piano", "Pno.", "keyboard.piano", 1, "G", "2", "E", 4, 2),
    ]
    plist = [
        "<part-group number='1' type='start'><group-symbol>bracket</group-symbol><group-barline>yes</group-barline></part-group>"
    ]
    parts_xml = []
    for pid, name, abbr, sound, prog, c_sign, c_line, step, octv, staves in specs:
        plist.append(
            f"<score-part id='{pid}'><part-name>{name}</part-name><part-abbreviation>{abbr}</part-abbreviation>"
            f"<score-instrument id='{pid}-I1'><instrument-name>{name}</instrument-name>"
            f"<instrument-sound>{sound}</instrument-sound></score-instrument>"
            f"<midi-instrument id='{pid}-I1'><midi-channel>{int(pid[1:])}</midi-channel>"
            f"<midi-program>{prog}</midi-program></midi-instrument></score-part>"
        )
        if pid == "P3":
            plist.append("<part-group number='1' type='stop'/>")
        ms_xml = [
            _measure(
                m,
                c_sign,
                c_line,
                step,
                octv,
                staves=staves,
                new_sys=(m == 5),
                tempo=("Allegro", 120) if (pid == "P1" and m == 1) else (("Moderato", 88) if (pid == "P1" and m == 5) else None),
            )
            for m in range(1, 9)
        ]
        parts_xml.append(f"<part id='{pid}'>{''.join(ms_xml)}</part>")

    src_xml.write_text(
        f"<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
        f"<defaults><scaling><millimeters>5.0</millimeters><tenths>40</tenths></scaling></defaults>"
        f"<part-list>{''.join(plist)}</part-list>{''.join(parts_xml)}</score-partwise>",
        encoding="utf-8",
    )
    subprocess.run([str(ms), "-o", str(src_pdf), str(src_xml)], check=True, timeout=60)
    assert src_pdf.is_file()

    pages = HomrEngine(dpi=400).recognize(src_pdf, e2e_dir / "omr")
    merged_xml = merge_files(pages, e2e_dir / "quartet_out.musicxml", title="Chamber Quartet #37 E2E")
    root = read_score(merged_xml)
    assert [sp.findtext("./score-instrument/instrument-sound") for sp in root.findall("./part-list/score-part")] == [
        "strings.violin",
        "strings.viola",
        "strings.cello",
        "keyboard.piano",
    ]
    assert root.findtext("./part[@id='P4']/measure/attributes/staves") == "2"

    mscz = MuseScoreExporter(ms).export(merged_xml, e2e_dir / "quartet_out.mscz")
    assert zipfile.is_zipfile(mscz)
    with zipfile.ZipFile(mscz) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    assert [p.findtext("./Instrument/instrumentId") for p in mscx_root.findall("./Score/Part")] == [
        "strings.violin",
        "strings.viola",
        "strings.cello",
        "keyboard.piano",
    ]
    staff1_ms = mscx_root.findall("./Score/Staff")[0].findall("Measure")
    tempo_by_bar = {
        idx + 1: float(m.findtext("./voice/Tempo/tempo"))
        for idx, m in enumerate(staff1_ms)
        if m.find("./voice/Tempo/tempo") is not None
    }
    assert 1 in tempo_by_bar and abs(tempo_by_bar[1] - 2.0) < 0.05
    assert 5 in tempo_by_bar and abs(tempo_by_bar[5] - (88.0 / 60.0)) < 0.05


def test_musescore_rehearsal_mark_import():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    from pdf2musescore.rehearsal import RehearsalMark, apply_rehearsal_mark

    raw_xml = """<score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Baritone</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(raw_xml)
    assert apply_rehearsal_mark(root, RehearsalMark("1", enclosure="square"), measure_index=0) is True
    assert apply_rehearsal_mark(root, RehearsalMark("A", enclosure="none"), measure_index=1) is True

    xml_path = write_musicxml(root, OUT / "rehearsal_import.musicxml")
    mscz = MuseScoreExporter(ms).export(xml_path, OUT / "rehearsal_import.mscz")
    with zipfile.ZipFile(mscz) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    reh_texts = ["".join(r.itertext()).strip() for r in mscx_root.findall(".//RehearsalMark/text")]
    assert reh_texts == ["1", "A"]


def test_fullscore_repeated_tempo_after_rit_musescore_e2e(shared_rapidocr_reader):
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    from pdf2musescore.fullscore.align import PageSidecar, merge_fullscore_pages
    from pdf2musescore.fullscore.instruments import InstrumentLabel
    from pdf2musescore.fullscore.runner import extract_page_header_markings

    ocr_reader, ocr_ver_dir = shared_rapidocr_reader
    e2e_dir = OUT / "repeated_tempo_e2e"
    e2e_dir.mkdir(parents=True, exist_ok=True)

    font_path = next(
        (Path(p) for p in (r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\arial.ttf") if Path(p).is_file()),
        None,
    )
    font = ImageFont.truetype(str(font_path), 40) if font_path is not None else ImageFont.load_default()

    labels = [InstrumentLabel("Flute", "Fl."), InstrumentLabel("Horn in F", "Hn.")]

    def _build_score_page(m_count: int) -> ET.Element:
        root = ET.Element("score-partwise", version="4.0")
        ET.SubElement(root, "identification")
        pl = ET.SubElement(root, "part-list")
        for idx, lbl in enumerate(labels):
            pid = f"P{idx + 1}"
            sp = ET.SubElement(pl, "score-part", id=pid)
            ET.SubElement(sp, "part-name").text = lbl.full_name
            part = ET.SubElement(root, "part", id=pid)
            for mi in range(m_count):
                m = ET.SubElement(part, "measure", number=str(mi + 1))
                if mi == 0:
                    a = ET.SubElement(m, "attributes")
                    ET.SubElement(a, "divisions").text = "4"
                    ET.SubElement(ET.SubElement(a, "key"), "fifths").text = "0"
                    t = ET.SubElement(a, "time")
                    ET.SubElement(t, "beats").text = "4"
                    ET.SubElement(t, "beat-type").text = "4"
                    c = ET.SubElement(a, "clef", number="1")
                    ET.SubElement(c, "sign").text = "G"
                    ET.SubElement(c, "line").text = "2"
                n = ET.SubElement(m, "note")
                ET.SubElement(n, "rest", measure="yes")
                ET.SubElement(n, "duration").text = "16"
                ET.SubElement(n, "voice").text = "1"
        return root

    specs = [
        (1, 5, (200, 640, 1080, 1520, 1960, 2300), [(220, "d = 60"), (760, "rit._"), (1640, "rit._")]),
        (2, 6, (200, 560, 920, 1280, 1640, 2000, 2300), [(640, "rit._"), (1660, "d = 60"), (2060, "rit.")]),
        (3, 6, (200, 760, 1080, 1400, 1720, 2020, 2300), [(820, "rit."), (1095, "d = 60"), (1270, "rit.")]),
        (4, 3, (200, 900, 1600, 2300), [(220, "d. = 65")]),
    ]

    pages = []
    for pno, m_count, bar_xs, markings in specs:
        pil_img = Image.new("RGB", (2400, 420), (255, 255, 255))
        draw = ImageDraw.Draw(pil_img)
        draw.line((200, 260, 2300, 260), fill=(0, 0, 0), width=2)
        for x, text in markings:
            draw.text((x, 160), text, fill=(0, 0, 0), font=font)
        png_path = e2e_dir / f"page_{pno:03d}.png"
        cv2.imwrite(str(png_path), cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR))
        primary_t, pos_ts, rehs = extract_page_header_markings(
            png_path,
            top_staff_y=260.0,
            median_gap=90.0,
            sys_min_x=200.0,
            sys_max_x=2300.0,
            ocr_reader=ocr_reader,
            ocr_dir=ocr_ver_dir,
        )
        sc = PageSidecar(
            page_number=pno,
            staff_count=len(labels),
            staff_cys=[280.0, 360.0],
            staff_y_norms=[0.0, 1.0],
            labels=labels,
            sys_min_x=200,
            sys_max_x=2300,
            crop_x=190,
            tempo=primary_t,
            positioned_tempos=tuple(pos_ts),
            rehearsal_marks=tuple(rehs),
            barline_xs=bar_xs,
        )
        pages.append((pno, _build_score_page(m_count), sc))

    merged = merge_fullscore_pages(pages, title="Sibelius Repeated Tempo E2E")
    xml_path = write_musicxml(merged, e2e_dir / "repeated_tempo.musicxml")
    mscz_path = MuseScoreExporter(ms).export(xml_path, e2e_dir / "repeated_tempo.mscz")
    assert zipfile.is_zipfile(mscz_path)

    with zipfile.ZipFile(mscz_path) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_root = ET.fromstring(z.read(mscx_name))

    staff1_ms = mscx_root.findall("./Score/Staff")[0].findall("Measure")
    assert len(staff1_ms) == 20
    tempo_by_bar = {
        idx + 1: float(m.findtext("./voice/Tempo/tempo"))
        for idx, m in enumerate(staff1_ms)
        if m.find("./voice/Tempo/tempo") is not None
    }
    assert set(tempo_by_bar.keys()) == {1, 10, 14, 18}, f"Unexpected MuseScore <Tempo> bars: {tempo_by_bar}"
    assert abs(tempo_by_bar[1] - 1.0) < 0.02
    assert abs(tempo_by_bar[10] - 1.0) < 0.02
    assert abs(tempo_by_bar[14] - 1.0) < 0.02
    assert abs(tempo_by_bar[18] - 1.633333) < 0.03

    rit_bars = {
        idx + 1
        for idx, m in enumerate(staff1_ms)
        if any("rit." in "".join(st.itertext()).lower() for st in m.findall("./voice/StaffText/text"))
    }
    assert {2, 4, 7, 11, 13, 14}.issubset(rit_bars), f"Missing rit. bars in MuseScore: {sorted(rit_bars)}"


def test_musescore_issue59_orphan_grace_pizz_and_clef_override():
    ms = find_tool(MUSESCORE)
    if not ms:
        pytest.skip("MuseScore required")

    raw_xml = """<score-partwise version="4.0">
      <part-list>
        <score-part id="P1">
          <part-name>Violin</part-name>
          <score-instrument id="P1-I1">
            <instrument-name>Violin</instrument-name>
            <instrument-sound>strings.violin</instrument-sound>
          </score-instrument>
          <midi-instrument id="P1-I1">
            <midi-channel>1</midi-channel>
            <midi-program>41</midi-program>
          </midi-instrument>
        </score-part>
      </part-list>
      <part id="P1">
        <measure number="1">
          <attributes>
            <divisions>4</divisions>
            <time><beats>4</beats><beat-type>4</beat-type></time>
            <clef><sign>G</sign><line>2</line></clef>
          </attributes>
          <note>
            <grace/>
            <pitch><step>B</step><octave>4</octave></pitch>
            <voice>1</voice>
            <type>eighth</type>
            <notations><slur type="start" number="1"/></notations>
          </note>
          <note>
            <pitch><step>C</step><octave>5</octave></pitch>
            <duration>16</duration>
            <voice>1</voice>
            <type>whole</type>
            <notations><slur type="stop" number="1"/></notations>
          </note>
        </measure>
        <measure number="2">
          <attributes>
            <clef><sign>C</sign><line>3</line></clef>
          </attributes>
          <note>
            <grace/>
            <pitch><step>D</step><octave>5</octave></pitch>
            <tie type="start"/>
            <voice>1</voice>
            <type>eighth</type>
            <notations>
              <slur type="start" number="1"/>
              <tied type="start"/>
            </notations>
          </note>
        </measure>
        <measure number="3">
          <note>
            <pitch><step>D</step><octave>5</octave></pitch>
            <duration>16</duration>
            <tie type="stop"/>
            <voice>1</voice>
            <type>whole</type>
            <notations>
              <slur type="stop" number="1"/>
              <tied type="stop"/>
            </notations>
          </note>
        </measure>
      </part>
    </score-partwise>"""
    root = ET.fromstring(raw_xml)
    assert apply_tempo_marking(root, TempoMarking(text="pizz.", kind=MarkingKind.TECHNIQUE), measure_index=0) is True
    assert apply_tempo_marking(root, TempoMarking(text="arco", kind=MarkingKind.TECHNIQUE), measure_index=2) is True

    sanitize_score(root)
    apply_clef_override(root, "treble")

    xml_path = write_musicxml(root, OUT / "issue59_repro.musicxml")
    mscz_path = MuseScoreExporter(ms).export(xml_path, OUT / "issue59_repro.mscz")
    assert zipfile.is_zipfile(mscz_path)

    with zipfile.ZipFile(mscz_path) as z:
        mscx_name = next(n for n in z.namelist() if n.endswith(".mscx"))
        mscx_txt = z.read(mscx_name).decode("utf-8", errors="replace")
        mscx_root = ET.fromstring(mscx_txt)

    staff_ms = mscx_root.findall("./Score/Staff")[0].findall("Measure")
    assert len(staff_ms) == 3
    assert "pizz." in mscx_txt
    assert "arco" in mscx_txt
    assert any("pizz." in "".join(el.itertext()) for el in staff_ms[0].findall(".//text"))
    assert any("arco" in "".join(el.itertext()) for el in staff_ms[2].findall(".//text"))
    assert staff_ms[1].findall(".//Clef") == []
    assert staff_ms[2].findall(".//Clef") == []
