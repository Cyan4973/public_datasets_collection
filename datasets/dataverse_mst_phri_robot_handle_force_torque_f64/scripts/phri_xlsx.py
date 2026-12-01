#!/usr/bin/env python3
"""Missouri S&T overground pHRI trials (Harvard Dataverse doi:10.7910/DVN/CC355J).

Pure-stdlib xlsx reader and build tool for the 239 trial workbooks.

Commands:
  selftest                                  synthetic xlsx round-trip and rejection tests
  check-metadata <dataset.json> <sources>   license / version / per-file pins
  check-file <xlsx>                         full structural parse of one workbook
  build <data_root> <sources> <manifest>    emit samples, index, build summary

Each workbook has one worksheet: a header row of 11 shared strings
(Time (mSec), Fx (N), Fy (N), Fz (N), Tx (Nm), Ty (Nm), Tz (Nm), Th1 (rad),
Th2 (rad), Beta (rad), Cases) followed by one row per logger tick with 11
numeric <v> cells. Numeric cell text is the decimal form Excel writes for the
stored IEEE double; float() of that text recovers the double exactly.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

DATASET_ID = "dataverse_mst_phri_robot_handle_force_torque_f64"
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
EXPECTED_HEADER = [
    "Time (mSec)", "Fx (N)", "Fy (N)", "Fz (N)", "Tx (Nm)", "Ty (Nm)", "Tz (Nm)",
    "Th1 (rad)", "Th2 (rad)", "Beta (rad)", "Cases",
]
NCOL = len(EXPECTED_HEADER)
SERIES = [
    ("force_xyz_f64", (1, 2, 3)),
    ("torque_xyz_f64", (4, 5, 6)),
    ("joint_angles_f64", (7, 8, 9)),
]
MIN_ROWS = 1000
MAX_SHEET_BYTES = 200_000_000
EXPECTED_LICENSE_URI = "http://creativecommons.org/publicdomain/zero/1.0"
EXPECTED_VERSION = (1, 0)
CORRUPT_FILE_ID = 4977316  # subject_04/block_01_case_02.xlsx, flagged "Corrupted file - Discard" upstream


class XlsxError(ValueError):
    pass


def col_index(letters: str) -> int:
    value = 0
    for ch in letters:
        if not "A" <= ch <= "Z":
            raise XlsxError(f"bad column letters {letters!r}")
        value = value * 26 + (ord(ch) - 64)
    return value - 1


def split_ref(ref: str) -> tuple[int, int]:
    i = 0
    while i < len(ref) and ref[i].isalpha():
        i += 1
    if i == 0 or i == len(ref) or not ref[i:].isdigit():
        raise XlsxError(f"bad cell reference {ref!r}")
    return col_index(ref[:i]), int(ref[i:])


def resolve_sheet_path(zf: zipfile.ZipFile) -> str:
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    sheets = workbook.findall(f"{{{NS_MAIN}}}sheets/{{{NS_MAIN}}}sheet")
    if len(sheets) != 1:
        raise XlsxError(f"expected exactly one worksheet, found {len(sheets)}")
    rid = sheets[0].get(f"{{{NS_REL}}}id")
    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.findall(f"{{{NS_PKG_REL}}}Relationship"):
        if rel.get("Id") == rid:
            target = rel.get("Target", "")
            if target.startswith("/"):
                return target.lstrip("/")
            return "xl/" + target
    raise XlsxError(f"worksheet relationship {rid!r} not found")


def shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        raw = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(raw)
    out = []
    for si in root.findall(f"{{{NS_MAIN}}}si"):
        # plain <t> or rich-text runs <r><t>; phonetic runs <rPh> are ignored
        parts = []
        for child in si:
            if child.tag == f"{{{NS_MAIN}}}t":
                parts.append(child.text or "")
            elif child.tag == f"{{{NS_MAIN}}}r":
                t = child.find(f"{{{NS_MAIN}}}t")
                parts.append((t.text or "") if t is not None else "")
        out.append("".join(parts))
    return out


def iter_rows(path) -> "tuple[list[str], iter]":
    """Return (header strings, generator of (row_number, [11 numeric cell texts]))."""
    zf = zipfile.ZipFile(path)
    sheet = resolve_sheet_path(zf)
    info = zf.getinfo(sheet)
    if info.file_size > MAX_SHEET_BYTES:
        raise XlsxError(f"worksheet too large: {info.file_size}")
    sst = shared_strings(zf)
    stream = zf.open(sheet)
    events = ET.iterparse(stream, events=("end",))
    row_tag = f"{{{NS_MAIN}}}row"
    c_tag = f"{{{NS_MAIN}}}c"
    v_tag = f"{{{NS_MAIN}}}v"
    is_tag = f"{{{NS_MAIN}}}is"
    t_tag = f"{{{NS_MAIN}}}t"

    def parse_row(elem, expected_rownum):
        r_attr = elem.get("r")
        rownum = int(r_attr) if r_attr is not None else expected_rownum
        cells: dict[int, tuple[str | None, str | None]] = {}
        next_col = 0
        for c in elem.findall(c_tag):
            ref = c.get("r")
            if ref is not None:
                col, crow = split_ref(ref)
                if crow != rownum:
                    raise XlsxError(f"cell {ref} inside row {rownum}")
            else:
                col = next_col
            if col in cells:
                raise XlsxError(f"duplicate cell column {col} in row {rownum}")
            next_col = col + 1
            ctype = c.get("t", "n")
            if ctype == "inlineStr":
                node = c.find(is_tag)
                text = "".join((t.text or "") for t in node.iter(t_tag)) if node is not None else ""
            else:
                v = c.find(v_tag)
                text = v.text if v is not None else None
            cells[col] = (ctype, text)
        return rownum, cells

    def gen_header():
        expected = 1
        for _, elem in events:
            if elem.tag != row_tag:
                continue
            rownum, cells = parse_row(elem, expected)
            elem.clear()
            return rownum, cells
        raise XlsxError("worksheet has no rows")

    rownum, cells = gen_header()
    if rownum != 1:
        raise XlsxError(f"first row is {rownum}, expected 1")
    header = []
    for col in range(NCOL):
        if col not in cells:
            raise XlsxError(f"header cell {col} missing")
        ctype, text = cells[col]
        if ctype == "s":
            idx = int(text)
            if not 0 <= idx < len(sst):
                raise XlsxError(f"shared string index {idx} out of range")
            header.append(sst[idx])
        elif ctype in ("str", "inlineStr"):
            header.append(text or "")
        else:
            raise XlsxError(f"header cell {col} has type {ctype!r}")
    if set(cells) - set(range(NCOL)):
        raise XlsxError(f"header has extra columns {sorted(set(cells) - set(range(NCOL)))}")

    def gen():
        expected = 2
        for _, elem in events:
            if elem.tag != row_tag:
                continue
            rownum, cells = parse_row(elem, expected)
            elem.clear()
            if rownum != expected:
                raise XlsxError(f"row {rownum} where {expected} expected (gap or disorder)")
            if sorted(cells) != list(range(NCOL)):
                raise XlsxError(f"row {rownum}: columns {sorted(cells)} != 0..{NCOL - 1}")
            texts = []
            for col in range(NCOL):
                ctype, text = cells[col]
                if ctype != "n":
                    raise XlsxError(f"row {rownum} col {col}: non-numeric cell type {ctype!r}")
                if text is None or text == "":
                    raise XlsxError(f"row {rownum} col {col}: empty numeric cell")
                texts.append(text)
            yield rownum, texts
            expected += 1

    return header, gen()


def parse_trial(path) -> dict:
    """Parse a trial workbook into typed columns and validate it."""
    header, rows = iter_rows(path)
    if header != EXPECTED_HEADER:
        raise XlsxError(f"header {header!r} != expected")
    cols: list[list[float]] = [[] for _ in range(NCOL)]
    for rownum, texts in rows:
        for col, text in enumerate(texts):
            try:
                value = float(text)
            except ValueError:
                raise XlsxError(f"row {rownum} col {col}: unparsable {text!r}") from None
            if not math.isfinite(value):
                raise XlsxError(f"row {rownum} col {col}: non-finite {text!r}")
            cols[col].append(value)
    n = len(cols[0])
    if n < MIN_ROWS:
        raise XlsxError(f"only {n} data rows (< {MIN_ROWS})")
    time = cols[0]
    for i, t in enumerate(time):
        if t != int(t):
            raise XlsxError(f"row {i + 2}: non-integer time {t}")
    dts = {}
    for a, b in zip(time, time[1:]):
        d = int(b - a)
        dts[d] = dts.get(d, 0) + 1
    if min(dts) <= 0:
        raise XlsxError(f"time not strictly increasing: dt histogram {sorted(dts.items())[:10]}")
    cases = sorted({int(v) for v in cols[10]})
    if any(v != int(v) for v in cols[10]):
        raise XlsxError("non-integer Cases value")
    return {"rows": n, "cols": cols, "dt_hist": dict(sorted(dts.items())), "cases_values": cases,
            "time_first_ms": int(time[0]), "time_last_ms": int(time[-1])}


def series_bytes(cols: list[list[float]], lanes: tuple[int, int, int]) -> bytes:
    a, b, c = (cols[i] for i in lanes)
    out = bytearray()
    pack = struct.Struct("<3d").pack
    for x, y, z in zip(a, b, c):
        out += pack(x, y, z)
    return bytes(out)


def degenerate_reason(cols: list[list[float]], lanes) -> str | None:
    for lane in lanes:
        values = cols[lane]
        distinct = len(set(values))
        if distinct < 50:
            return f"lane {EXPECTED_HEADER[lane]} has only {distinct} distinct values"
    return None


# --------------------------------------------------------------------- selftest

def make_xlsx(rows_xml: str, sst: list[str], extra_sheet: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        sheets = '<sheet name="Sheet1" sheetId="1" r:id="rId1"/>'
        if extra_sheet:
            sheets += '<sheet name="Sheet2" sheetId="2" r:id="rId2"/>'
        zf.writestr("xl/workbook.xml", f'<?xml version="1.0"?><workbook xmlns="{NS_MAIN}" xmlns:r="{NS_REL}"><sheets>{sheets}</sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", f'<?xml version="1.0"?><Relationships xmlns="{NS_PKG_REL}"><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/></Relationships>')
        si = []
        for i, s in enumerate(sst):
            if i == 3:  # exercise rich-text runs
                si.append(f"<si><r><t>{s[:2]}</t></r><r><t>{s[2:]}</t></r></si>")
            else:
                si.append(f"<si><t>{s}</t></si>")
        zf.writestr("xl/sharedStrings.xml", f'<?xml version="1.0"?><sst xmlns="{NS_MAIN}">{"".join(si)}</sst>')
        zf.writestr("xl/worksheets/sheet1.xml", f'<?xml version="1.0"?><worksheet xmlns="{NS_MAIN}"><sheetData>{rows_xml}</sheetData></worksheet>')
    return buf.getvalue()


def header_row_xml(order=None) -> str:
    cells = []
    for i in range(NCOL):
        letter = chr(65 + i)
        cells.append(f'<c r="{letter}1" s="1" t="s"><v>{i}</v></c>')
    return '<row r="1">' + "".join(cells) + "</row>"


def selftest() -> None:
    import random
    rng = random.Random(1234)
    nrows = 1500
    texts = []
    rows_xml = [header_row_xml()]
    t = 0
    for r in range(nrows):
        t += rng.choice((1, 1, 1, 7))
        vals = [str(t)]
        for _ in range(9):
            x = round(rng.uniform(-50, 50), 6)
            vals.append(repr(x) if rng.random() < 0.5 else f"{x:.17G}")
        vals[2] = "-1.9000000000000001E-4" if r == 5 else vals[2]
        vals.append(str(r % 3))
        texts.append(vals)
        rownum = r + 2
        cells = []
        for i, v in enumerate(vals):
            if r == 7 and i == 4:
                cells.append(f"<c><v>{v}</v></c>")  # missing r attribute: implied column
            else:
                cells.append(f'<c r="{chr(65 + i)}{rownum}" s="1"><v>{v}</v></c>')
        if r == 9:
            cells.reverse()  # explicit refs make order irrelevant to placement
            # (only allowed because every cell carries r); keep row valid
        rows_xml.append(f'<row r="{rownum}">' + "".join(cells) + "</row>")
    blob = make_xlsx("".join(rows_xml), EXPECTED_HEADER)
    trial = parse_trial(io.BytesIO(blob))
    assert trial["rows"] == nrows, trial["rows"]
    for r, vals in enumerate(texts):
        for c, v in enumerate(vals):
            got = trial["cols"][c][r]
            assert struct.pack("<d", got) == struct.pack("<d", float(v)), (r, c, v, got)
    raw = series_bytes(trial["cols"], (1, 2, 3))
    assert len(raw) == nrows * 24
    assert struct.unpack_from("<d", raw, 24 * 5 + 8)[0] == float("-1.9000000000000001E-4")
    assert trial["dt_hist"].keys() <= {1, 7}

    def expect_fail(rows_list, label, sst=EXPECTED_HEADER, extra_sheet=False):
        try:
            parse_trial(io.BytesIO(make_xlsx("".join(rows_list), sst, extra_sheet)))
        except XlsxError:
            return
        raise AssertionError(f"selftest: {label} was not rejected")

    base = rows_xml[:]
    bad = base[:]; bad[10] = bad[10].replace('<c r="K11" s="1"><v>', '<c r="K11" s="1" t="s"><v>')
    expect_fail(bad, "string cell in data row")
    bad = base[:]; bad[10] = bad[10].replace(f'<c r="F11" s="1"><v>{texts[9][5]}</v></c>', "")
    expect_fail(bad, "missing cell")
    bad = base[:]; bad[12] = bad[12].replace(f"<v>{texts[11][3]}</v>", "<v>NaN</v>")
    expect_fail(bad, "NaN value")
    bad = base[:]; bad[12] = bad[12].replace(f"<v>{texts[11][3]}</v>", "<v></v>")
    expect_fail(bad, "empty value")
    bad = base[:]; del bad[20]
    expect_fail(bad, "row gap")
    expect_fail(base, "wrong header", sst=EXPECTED_HEADER[:4] + ["Fz"] + EXPECTED_HEADER[5:])
    expect_fail(base, "two worksheets", extra_sheet=True)
    expect_fail(base[:500], "too few rows")
    bad = base[:]; bad[30] = bad[30].replace(f'<v>{texts[29][0]}</v>', f'<v>{texts[27][0]}</v>', 1)
    expect_fail(bad, "non-increasing time")
    print(f"selftest ok rows={nrows}")


# ----------------------------------------------------------------- metadata

def read_sources(path) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    out = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]
    return out


def check_metadata(meta_path, sources_path) -> None:
    data = json.loads(Path(meta_path).read_text(encoding="utf-8"))["data"]
    v = data.get("latestVersion", data)
    lic = v.get("license") or {}
    if lic.get("uri") != EXPECTED_LICENSE_URI or lic.get("name") != "CC0 1.0":
        raise SystemExit(f"FATAL: license changed: {lic!r}")
    if v.get("termsOfUse"):
        raise SystemExit("FATAL: termsOfUse is now non-empty")
    if v.get("versionState") != "RELEASED" or (v.get("versionNumber"), v.get("versionMinorNumber")) != EXPECTED_VERSION:
        raise SystemExit(f"FATAL: version {v.get('versionNumber')}.{v.get('versionMinorNumber')} {v.get('versionState')} != 1.0 RELEASED")
    by_id = {f["dataFile"]["id"]: f for f in v["files"]}
    sources = read_sources(sources_path)
    if len(sources) != 239:
        raise SystemExit(f"FATAL: sources.tsv has {len(sources)} rows, expected 239")
    for s in sources:
        f = by_id.get(int(s["file_id"]))
        if f is None:
            raise SystemExit(f"FATAL: file id {s['file_id']} not in dataset version")
        df = f["dataFile"]
        orig_name = df.get("originalFileName", df["filename"])
        orig_size = df.get("originalFileSize", df["filesize"])
        if (f.get("directoryLabel"), orig_name, int(orig_size), df["md5"], f.get("restricted")) != (
            s["subject"], s["original_name"], int(s["size"]), s["md5"], False
        ):
            raise SystemExit(f"FATAL: pin mismatch for file id {s['file_id']}: {f.get('directoryLabel')} {orig_name} {orig_size} {df['md5']} restricted={f.get('restricted')}")
        if df.get("originalFileFormat", df.get("contentType")) != "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
            raise SystemExit(f"FATAL: file id {s['file_id']} original is not xlsx")
    if CORRUPT_FILE_ID in {int(s["file_id"]) for s in sources}:
        raise SystemExit("FATAL: the upstream-flagged corrupt file must not be pinned")
    print(f"metadata ok version=1.0 license=CC0-1.0 files_in_version={len(by_id)} pinned={len(sources)}")


def check_file(path) -> None:
    trial = parse_trial(path)
    print(f"file ok rows={trial['rows']} dt={trial['dt_hist']} cases={trial['cases_values']}")


# -------------------------------------------------------------------- build

def build(data_root, sources_path) -> None:
    data_root = Path(data_root)
    dl = data_root / "downloads" / DATASET_ID
    samples = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        (samples / sid).mkdir(parents=True, exist_ok=True)
    sources = read_sources(sources_path)
    index_rows = []
    trials = []
    dropped = []
    totals = {sid: [0, 0] for sid, _ in SERIES}
    for s in sources:
        trial_id = f"{s['subject']}_{s['block']}_{s['case']}"
        src = dl / s["subject"] / s["original_name"]
        trial = parse_trial(src)
        cols = trial["cols"]
        record = {"trial_id": trial_id, "file_id": int(s["file_id"]), "rows": trial["rows"],
                  "dt_hist": trial["dt_hist"], "cases_values": trial["cases_values"],
                  "time_first_ms": trial["time_first_ms"], "time_last_ms": trial["time_last_ms"], "series": {}}
        reasons = {sid: degenerate_reason(cols, lanes) for sid, lanes in SERIES}
        if any(reasons.values()):
            # trial-level policy: a trial with any degenerate series is dropped from all series
            record["dropped"] = {k: v for k, v in reasons.items() if v}
            dropped.append(record)
            print(f"drop {trial_id}: {record['dropped']}")
            continue
        for sid, lanes in SERIES:
            raw = series_bytes(cols, lanes)
            rel = f"samples/{DATASET_ID}/{sid}/{trial_id}.f64"
            (data_root / rel).write_bytes(raw)
            values = [cols[i][r] for r in range(trial["rows"]) for i in lanes]
            row = {
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(raw), "value_count": len(raw) // 8,
                "rows": trial["rows"], "channels": 3,
                "channel_names": [EXPECTED_HEADER[i] for i in lanes],
                "subject": s["subject"], "block": s["block"], "case": s["case"],
                "source_file_id": int(s["file_id"]),
                "source_file": f"{s['subject']}/{s['original_name']}",
                "min": min(values), "max": max(values),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            index_rows.append(row)
            totals[sid][0] += 1
            totals[sid][1] += len(raw)
            record["series"][sid] = {"bytes": len(raw), "distinct": len(set(values))}
        trials.append(record)
    (index_dir / "samples.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    summary = {"dataset_id": DATASET_ID, "trials_kept": len(trials), "trials_dropped": len(dropped),
               "dropped": dropped, "series_totals": {k: {"samples": v[0], "bytes": v[1]} for k, v in totals.items()},
               "trials": trials}
    (filtered / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, (n, b) in totals.items():
        print(f"series {sid} samples={n} bytes={b}")
    print(f"build ok trials_kept={len(trials)} dropped={len(dropped)}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    try:
        if cmd == "selftest":
            selftest()
        elif cmd == "check-metadata":
            check_metadata(argv[1], argv[2])
        elif cmd == "check-file":
            check_file(argv[1])
        elif cmd == "build":
            build(argv[1], argv[2])
        else:
            print(__doc__)
            return 2
    except (XlsxError, zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
