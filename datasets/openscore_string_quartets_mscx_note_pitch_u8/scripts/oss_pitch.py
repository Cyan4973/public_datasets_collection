#!/usr/bin/env python3
"""OpenScore String Quartets: notated MIDI pitch of every main-score note, uint8.

Subcommands
  validate-file  check one downloaded score file against its pin (download.sh)
  build          decode every pinned score and emit one uint8 sample per score
  verify         independently re-derive every sample with a streaming parser
  selftest       exercise both extractors on synthetic MS3 / MS4 inputs

Pure standard library. Two independent extraction paths:
  build  : xml.etree.ElementTree tree walk, explicit structure
           museScore/Score/Staff/Measure/voice/Chord/Note/pitch
  verify : xml.etree.ElementTree.iterparse with an element stack; every
           <pitch> whose parent is <Note> and whose ancestry starts with
           museScore/Score/Staff (so nested museScore/Score/Score excerpts are
           excluded), irrespective of the intermediate structure.
Their byte-for-byte agreement shows that no main-score note sits outside the
structure the build walks, and that excerpt notes are never counted.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import statistics
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

DATASET_ID = "openscore_string_quartets_mscx_note_pitch_u8"
SERIES_ID = "score_note_pitch_u8"
QUARTET_INSTRUMENTS = ["viola", "violin", "violin", "violoncello"]  # sorted
MIN_SCORES = 150
# Auxiliary (non-performer) staves, by 1-based position among the top-level
# Score/Staff elements, with the Part trackName they must carry. They are
# excluded from the sample in both build and verify. Found during the build of
# commit 2614b0b: Berg Op.3 has two "Klang" staves (sounding pitch of harmonic
# passages, mm. 81-82 and 360-362); Janacek SQ1 has an unnamed fifth
# violoncello ossia staff with 3 notes in m. 5.
AUX_STAVES = {
    "8955300": {1: "Klang", 6: "Klang"},
    "7158117": {5: "Violoncello"},
}
AUX_MAX_NOTES = 50


class DecodeError(Exception):
    pass


# ---------------------------------------------------------------- source I/O

def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def local_name(row: dict) -> str:
    return f"sq{row['score_id']}.mscx.gz" if row["format"] == "mscx" else f"sq{row['score_id']}.mscz"


def read_pins(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8"), delimiter="\t"))
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        if r["format"] not in ("mscx", "mscz"):
            raise DecodeError(f"bad format in pins: {r}")
    return rows


def load_source_blob(row: dict, downloads: Path) -> bytes:
    """Return the exact upstream git blob (raw .mscx text or .mscz zip)."""
    p = downloads / "scores" / local_name(row)
    raw = p.read_bytes()
    if row["format"] == "mscx":
        if raw[:2] != b"\x1f\x8b":
            raise DecodeError(f"{p}: not gzip-stored")
        raw = gzip.decompress(raw)
    if len(raw) != row["size_bytes"]:
        raise DecodeError(f"{p}: size {len(raw)} != pinned {row['size_bytes']}")
    sha = git_blob_sha1(raw)
    if sha != row["git_blob_sha1"]:
        raise DecodeError(f"{p}: git blob sha1 {sha} != pinned {row['git_blob_sha1']}")
    return raw


def main_score_xml(blob: bytes, fmt: str) -> tuple[bytes, dict]:
    """Return the main-score .mscx bytes; for .mscz ignore Excerpts/ members."""
    info: dict = {}
    if fmt == "mscx":
        return blob, info
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise DecodeError(f"bad mscz zip: {exc}") from exc
    names = zf.namelist()
    roots = [n for n in names if n.endswith(".mscx") and "/" not in n]
    if len(roots) != 1:
        raise DecodeError(f"mscz must hold exactly one root .mscx, found {roots}")
    if "META-INF/container.xml" in names:
        cont = ET.fromstring(zf.read("META-INF/container.xml"))
        first = [rf.get("full-path") for rf in cont.iter("rootfile") if str(rf.get("full-path", "")).endswith(".mscx")]
        if first and first[0] != roots[0]:
            raise DecodeError(f"container.xml first .mscx rootfile {first[0]} != {roots[0]}")
    info["mscz_root"] = roots[0]
    info["mscz_excerpt_members_ignored"] = sum(1 for n in names if n.startswith("Excerpts/") and n.endswith(".mscx"))
    return zf.read(roots[0]), info


# ------------------------------------------------------------ build extractor

def check_pitch(text: str | None, where: str) -> int:
    if text is None:
        raise DecodeError(f"{where}: Note without <pitch>")
    try:
        v = int(text.strip())
    except ValueError as exc:
        raise DecodeError(f"{where}: non-integer pitch {text!r}") from exc
    if not 0 <= v <= 127:
        raise DecodeError(f"{where}: pitch {v} outside 0..127")
    return v


def build_extract(xml_bytes: bytes, aux: dict | None = None) -> tuple[list[list[int]], dict]:
    aux = aux or {}
    root = ET.fromstring(xml_bytes)
    if root.tag != "museScore":
        raise DecodeError(f"root element {root.tag!r} is not museScore")
    scores = root.findall("Score")
    if len(scores) != 1:
        raise DecodeError(f"expected one museScore/Score, found {len(scores)}")
    score = scores[0]
    # Score/Staff elements follow the concatenated Part/Staff order (MuseScore
    # semantics; MS 4.6+ omits the id attribute on Part/Staff, so map by position).
    part_staves: list[tuple[str | None, str | None]] = []
    for part in score.findall("Part"):
        inst = part.find("Instrument")
        iid = inst.get("id") if inst is not None else None
        for _ in part.findall("Staff"):
            part_staves.append((iid, part.findtext("trackName")))
    all_staves = score.findall("Staff")
    if len(part_staves) != len(all_staves):
        raise DecodeError(f"{len(part_staves)} Part/Staff entries but {len(all_staves)} Score/Staff elements")
    counters: Counter = Counter()
    staves, instruments = [], []
    for pos, (st, (iid, track)) in enumerate(zip(all_staves, part_staves), 1):
        if pos in aux:
            n_aux = sum(1 for _ in st.iter("Note"))
            if track != aux[pos] or n_aux > AUX_MAX_NOTES:
                raise DecodeError(f"aux staff {pos}: track {track!r} (want {aux[pos]!r}), {n_aux} notes")
            counters["aux_staves_skipped"] += 1
            counters["aux_staff_notes_skipped"] += n_aux
            continue
        staves.append(st)
        instruments.append(iid)
    if len(aux) and counters["aux_staves_skipped"] != len(aux):
        raise DecodeError(f"declared aux staves {sorted(aux)} not all present")
    if instruments != ["violin", "violin", "viola", "violoncello"]:
        raise DecodeError(f"not a 4-staff string quartet: staves={len(all_staves)} instruments={instruments}")
    counters["nested_score_elements_skipped"] = len(score.findall("Score"))
    per_staff: list[list[int]] = []

    def walk_chord(chord: ET.Element, out: list[int], where: str) -> None:
        for child in chord:
            if child.tag == "Note":
                out.append(check_pitch(child.findtext("pitch"), where))
            elif child.tag == "Chord":  # defensive: nested grace chords
                counters["nested_chords"] += 1
                walk_chord(child, out, where)

    for si, staff in enumerate(staves):
        out: list[int] = []
        for measure in staff:
            if measure.tag != "Measure":
                counters[f"staff_child_{measure.tag}"] += 1
                continue
            counters["measures"] += 1
            for voice in measure.findall("voice"):
                for el in voice:
                    if el.tag == "Chord":
                        counters["chords"] += 1
                        walk_chord(el, out, f"staff{si + 1}")
                    elif el.tag == "Rest":
                        counters["rests"] += 1
        per_staff.append(out)
    info = {
        "program_version": root.findtext("programVersion"),
        "staff_instruments": instruments,
        "counters": dict(counters),
    }
    return per_staff, info


# ----------------------------------------------------------- verify extractor

def stream_extract(xml_bytes: bytes) -> list[list[int]]:
    stack: list[str] = []
    staff_index = -1
    per_staff: list[list[int]] = []
    n_scores = 0
    for event, el in ET.iterparse(io.BytesIO(xml_bytes), events=("start", "end")):
        if event == "start":
            stack.append(el.tag)
            if len(stack) == 2 and stack == ["museScore", "Score"]:
                n_scores += 1
            if len(stack) == 3 and stack[1] == "Score" and el.tag == "Staff":
                staff_index += 1
                per_staff.append([])
            continue
        # end event
        if (
            el.tag == "pitch"
            and len(stack) >= 5
            and stack[0] == "museScore"
            and stack[1] == "Score"
            and stack[2] == "Staff"
            and stack[-2] == "Note"
        ):
            per_staff[staff_index].append(check_pitch(el.text, f"stream staff{staff_index + 1}"))
        stack.pop()
        if len(stack) >= 2 and stack[1] == "Score" and len(stack) <= 3:
            el.clear()  # drop finished top-level subtrees (Staff, Part, nested Score)
    if n_scores != 1:
        raise DecodeError(f"stream: expected one museScore/Score, found {n_scores}")
    return per_staff


# ------------------------------------------------------------------ helpers

def interval_stats(per_staff: list[list[int]]) -> dict:
    hist: Counter = Counter()
    for seq in per_staff:
        for a, b in zip(seq, seq[1:]):
            hist[abs(b - a)] += 1
    total = sum(hist.values()) or 1
    return {
        "steps": sum(hist.values()),
        "abs_interval_le2_share": round(sum(v for k, v in hist.items() if k <= 2) / total, 4),
        "abs_interval_ge12_share": round(sum(v for k, v in hist.items() if k >= 12) / total, 4),
    }


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# --------------------------------------------------------------- subcommands

def cmd_validate_file(args) -> int:
    pins = {r["score_id"]: r for r in read_pins(Path(args.pins))}
    row = pins[args.score_id]
    blob = load_source_blob(row, Path(args.downloads))
    xml_bytes, _ = main_score_xml(blob, row["format"])
    head = xml_bytes[:400].lstrip(b"\xef\xbb\xbf").lstrip()
    if not head.startswith(b"<?xml") or b"<museScore" not in head:
        raise DecodeError(f"sq{row['score_id']}: main score is not museScore XML")
    stored = (Path(args.downloads) / "scores" / local_name(row)).read_bytes()
    print(f"{row['score_id']}\t{local_name(row)}\t{len(stored)}\t{hashlib.sha256(stored).hexdigest()}"
          f"\t{row['size_bytes']}\t{hashlib.sha256(blob).hexdigest()}")
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    pins = read_pins(Path(args.pins))
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    global_hist: Counter = Counter()
    agg_counters: Counter = Counter()
    staff_note_totals = [0, 0, 0, 0]
    versions: Counter = Counter()
    for i, row in enumerate(pins, 1):
        blob = load_source_blob(row, downloads)
        xml_bytes, zinfo = main_score_xml(blob, row["format"])
        per_staff, info = build_extract(xml_bytes, AUX_STAVES.get(row["score_id"]))
        values = [v for seq in per_staff for v in seq]
        if len(set(values)) < 2:
            raise DecodeError(f"sq{row['score_id']}: constant or empty pitch stream")
        payload = bytes(values)
        sample = out_dir / f"sq{row['score_id']}.bin"
        sample.write_bytes(payload)
        for k, v in info["counters"].items():
            agg_counters[k] += v
        agg_counters["mscz_excerpt_members_ignored"] += zinfo.get("mscz_excerpt_members_ignored", 0)
        for s in range(4):
            staff_note_totals[s] += len(per_staff[s])
        global_hist.update(values)
        versions[str(info["program_version"])] += 1
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "min": min(values),
            "max": max(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "score_id": row["score_id"],
            "source_path": row["path"],
            "source_format": row["format"],
            "source_git_blob_sha1": row["git_blob_sha1"],
            "musescore_program_version": info["program_version"],
            "staff_instruments": info["staff_instruments"],
            "staff_note_counts": [len(s) for s in per_staff],
        })
        if i % 20 == 0 or i == len(pins):
            print(f"built {i}/{len(pins)} last=sq{row['score_id']} notes={len(values)}", flush=True)
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in index_rows]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_scores": len(pins),
        "samples": len(index_rows),
        "total_values": sum(counts),
        "total_bytes": sum(counts),
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "staff_note_totals": staff_note_totals,
        "distinct_pitches": len(global_hist),
        "pitch_min": min(global_hist),
        "pitch_max": max(global_hist),
        "program_versions": dict(versions),
        "counters": dict(agg_counters),
        "pitch_histogram": {str(k): global_hist[k] for k in sorted(global_hist)},
    }
    write_json(Path(args.stats), stats)
    print(json.dumps({k: v for k, v in stats.items() if k != "pitch_histogram"}, ensure_ascii=False))
    return 0


def cmd_verify(args) -> int:
    import tomllib

    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    pins = read_pins(Path(args.pins))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    excl = {r["score_id"] for r in csv.DictReader(Path(args.exclusions).open(encoding="utf-8"), delimiter="\t")}
    errors: list[str] = []
    pin_ids = [r["score_id"] for r in pins]
    if len(set(pin_ids)) != len(pin_ids):
        errors.append("duplicate score ids in pins")
    if excl & set(pin_ids):
        errors.append(f"rights-excluded scores present in pins: {sorted(excl & set(pin_ids))}")
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_id = {r["score_id"]: r for r in rows}
    if len(rows) != len(pins) or set(by_id) != set(pin_ids):
        errors.append(f"index rows {len(rows)} do not match pinned scores {len(pins)}")
    sample_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    expected_files = sorted(f"sq{s}.bin" for s in pin_ids)
    if on_disk != expected_files:
        errors.append("sample directory contents differ from pinned score list")
    total_bytes = 0
    counts = []
    global_hist: Counter = Counter()
    for i, row in enumerate(pins, 1):
        sid = row["score_id"]
        r = by_id.get(sid)
        if r is None:
            continue
        try:
            blob = load_source_blob(row, downloads)
            xml_bytes, _ = main_score_xml(blob, row["format"])
            all_staff = stream_extract(xml_bytes)
        except (DecodeError, ET.ParseError) as exc:
            errors.append(f"sq{sid}: {exc}")
            continue
        aux = AUX_STAVES.get(sid, {})
        if any(len(all_staff[p - 1]) > AUX_MAX_NOTES for p in aux if p <= len(all_staff)):
            errors.append(f"sq{sid}: a declared auxiliary staff holds more than {AUX_MAX_NOTES} notes")
        per_staff = [seq for pos, seq in enumerate(all_staff, 1) if pos not in aux]
        if len(per_staff) != 4:
            errors.append(f"sq{sid}: stream found {len(per_staff)} performer staves (of {len(all_staff)})")
        expect = bytes(v for seq in per_staff for v in seq)
        path = data_root / r["sample_path"]
        got = path.read_bytes()
        if got != expect:
            errors.append(f"sq{sid}: sample bytes differ from independent re-derivation")
        if r["staff_note_counts"] != [len(s) for s in per_staff]:
            errors.append(f"sq{sid}: staff_note_counts mismatch")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                 "endianness": "little", "element_size_bytes": 1}
        for k, v in fixed.items():
            if r.get(k) != v:
                errors.append(f"sq{sid}: index {k}={r.get(k)!r} != {v!r}")
        if r["sample_size_bytes"] != len(got) or r["value_count"] != len(got):
            errors.append(f"sq{sid}: index size/count mismatch")
        if r["sha256"] != hashlib.sha256(got).hexdigest():
            errors.append(f"sq{sid}: sha256 mismatch")
        if got and (r["min"] != min(got) or r["max"] != max(got)):
            errors.append(f"sq{sid}: min/max mismatch")
        if len(set(got)) < 2:
            errors.append(f"sq{sid}: constant or empty sample")
        if any(len(set(seq)) < 2 for seq in per_staff):
            errors.append(f"sq{sid}: a staff is empty or constant")
        if got and max(got) > 127:
            errors.append(f"sq{sid}: value above 127")
        total_bytes += len(got)
        counts.append(len(got))
        global_hist.update(got)
        if i % 20 == 0 or i == len(pins):
            print(f"verified {i}/{len(pins)}", flush=True)
    if len(counts) < MIN_SCORES:
        errors.append(f"only {len(counts)} samples (< {MIN_SCORES})")
    if counts:
        med = statistics.median(counts)
        if med < 1000:
            errors.append(f"median sample {med} values < 1000")
    if total_bytes < 100_000:
        errors.append(f"total primary bytes {total_bytes} < 100 KB")
    if len(global_hist) < 36:
        errors.append(f"only {len(global_hist)} distinct pitches overall")
    top_share = max(global_hist.values()) / max(1, sum(global_hist.values())) if global_hist else 1.0
    if top_share >= 0.8:
        errors.append(f"one pitch holds {top_share:.2%} of values")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest must declare exactly one series with the series id")
    else:
        s = series[0]
        if s.get("sample_count") != len(counts) or s.get("total_size_bytes") != total_bytes:
            errors.append(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')}"
                          f" != realized {len(counts)}/{total_bytes}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if stats.get("total_values") != total_bytes or stats.get("samples") != len(counts):
        errors.append("build stats disagree with verified totals")
    summary = {
        "samples": len(counts), "total_bytes": total_bytes,
        "median_values": statistics.median(counts) if counts else 0,
        "distinct_pitches": len(global_hist), "top_pitch_share": round(top_share, 4),
        "errors": len(errors),
    }
    print(json.dumps(summary))
    if errors:
        for e in errors[:50]:
            print("ERROR:", e, file=sys.stderr)
        return 1
    print("verify_ok=1")
    return 0


# ------------------------------------------------------------------ selftest

def _chord(pitches, grace=False):
    g = "<acciaccatura/>" if grace else ""
    notes = "".join(f"<Note><pitch>{p}</pitch><tpc>14</tpc></Note>" for p in pitches)
    return f"<Chord>{g}<durationType>quarter</durationType>{notes}</Chord>"


def _staff(sid, measures):
    body = "".join(f"<Measure>{''.join('<voice>' + v + '</voice>' for v in m)}</Measure>" for m in measures)
    return f'<Staff id="{sid}"><VBox><height>10</height></VBox>{body}</Staff>'


def _parts():
    out = []
    for sid, inst in ((1, "violin"), (2, "violin"), (3, "viola"), (4, "violoncello")):
        out.append(f'<Part><Staff id="{sid}"><StaffType group="pitched"/></Staff><trackName>x</trackName>'
                   f'<Instrument id="{inst}"><longName>x</longName></Instrument></Part>')
    return "".join(out)


def _synthetic(excerpt_inline: bool, version: str):
    staves_main = [
        _staff(1, [[_chord([76]) + "<Rest><durationType>quarter</durationType></Rest>" + _chord([74, 79], grace=True) + _chord([72])],
                   [_chord([71]) + '<Tuplet><normalNotes>2</normalNotes></Tuplet>' + _chord([69]) + _chord([67]) + "<endTuplet/>",
                    _chord([60, 64])]]),
        _staff(2, [[_chord([67]) + _chord([65])], [_chord([64, 67])]]),
        _staff(3, [[_chord([60]) + "<Rest/>"], [_chord([55]) + _chord([57])]]),
        _staff(4, [[_chord([48]) + _chord([43])], [_chord([36])]]),
    ]
    expected = [[76, 74, 79, 72, 71, 69, 67, 60, 64], [67, 65, 64, 67], [60, 55, 57], [48, 43, 36]]
    excerpt = ""
    if excerpt_inline:
        # MS3 style: each linked part repeated as a nested Score with different notes
        excerpt = "".join(
            f"<Score><Part><Staff id=\"1\"/><Instrument id=\"violin\"/></Part>{_staff(1, [[_chord([100 + k, 101])]])}</Score>"
            for k in range(4))
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<museScore version="{version}"><programVersion>x</programVersion>'
           f"<Score><Division>480</Division>{_parts()}{''.join(staves_main)}{excerpt}</Score></museScore>")
    return xml.encode("utf-8"), expected


def cmd_selftest(args) -> int:
    # 1) MS3 inline excerpts
    xml, expected = _synthetic(True, "3.02")
    a, info = build_extract(xml)
    b = stream_extract(xml)
    assert a == expected, (a, expected)
    assert b == expected, (b, expected)
    assert info["counters"]["nested_score_elements_skipped"] == 4
    # 2) MS4 mscz with Excerpts/ members that must be ignored
    xml4, expected4 = _synthetic(False, "4.50")
    ex_xml, _ = _synthetic(True, "4.50")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml",
                    '<container><rootfiles><rootfile full-path="score_style.mss"/>'
                    '<rootfile full-path="score-abc.mscx"/><rootfile full-path="Excerpts/0_V/0_V.mscx"/></rootfiles></container>')
        zf.writestr("score_style.mss", "<museScore/>")
        zf.writestr("score-abc.mscx", xml4)
        zf.writestr("Excerpts/0_V/0_V.mscx", b"<museScore><Score><Staff id='1'><Measure><voice>"
                    + _chord([120]).encode() + b"</voice></Measure></Staff></Score></museScore>")
    main_xml, zinfo = main_score_xml(buf.getvalue(), "mscz")
    assert zinfo["mscz_excerpt_members_ignored"] == 1
    assert build_extract(main_xml)[0] == expected4
    assert stream_extract(main_xml) == expected4
    # 3) out-of-range pitch must fail in both paths
    bad = xml.replace(b"<pitch>36</pitch>", b"<pitch>128</pitch>")
    for fn in (build_extract, stream_extract):
        try:
            fn(bad)
        except DecodeError:
            pass
        else:
            raise AssertionError(f"{fn.__name__} accepted pitch 128")
    # 4) a 5-staff score must be rejected by build
    five = xml.replace(b"</Score></museScore>", b'<Staff id="5"></Staff></Score></museScore>', 1)
    try:
        build_extract(five)
    except DecodeError:
        pass
    else:
        raise AssertionError("build accepted a 5-staff score")
    # 5) an auxiliary staff (declared by position and part name) is skipped;
    #    Part/Staff without id attributes (MS 4.6+) map by position
    klang_part = '<Part><Staff/><trackName>Klang</trackName><Instrument id="violin"/></Part>'
    aux_xml = xml.replace(b"<Part>", klang_part.encode() + b"<Part>", 1).replace(
        b'<Staff id="1"><VBox>', _staff(9, [[_chord([90, 91])]]).encode() + b'<Staff id="1"><VBox>', 1)
    aux_xml = aux_xml.replace(b'<Staff id="1"><StaffType', b"<Staff><StaffType")
    assert build_extract(aux_xml, {1: "Klang"})[0] == expected
    assert stream_extract(aux_xml)[1:] == expected and stream_extract(aux_xml)[0] == [90, 91]
    for bad_aux in (None, {1: "Violin"}, {1: "Klang", 6: "Klang"}):
        try:
            build_extract(aux_xml, bad_aux)
        except DecodeError:
            pass
        else:
            raise AssertionError(f"build accepted aux spec {bad_aux}")
    # 6) git blob sha1 matches git's definition
    assert git_blob_sha1(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_sha1(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"
    print("selftest_ok=1")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-file")
    v.add_argument("--pins", required=True)
    v.add_argument("--downloads", required=True)
    v.add_argument("--score-id", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--pins", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
            p.add_argument("--exclusions", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        return {"validate-file": cmd_validate_file, "build": cmd_build, "verify": cmd_verify,
                "selftest": cmd_selftest}[args.cmd](args)
    except DecodeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
