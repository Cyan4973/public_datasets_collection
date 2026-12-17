#!/usr/bin/env python3
"""MESSENGER MLA science RDR (MESSMLA_2101, MLASCIRDR.FMT V8.2) helper.

Subcommands:
  self-test                      parser self-test on a synthetic table
  check-fmt   --fmt F            check the column layout the parser relies on
  check-label --sources S --stem X --label L
  check-tab   --sources S --stem X --tab T   size, MD5 and semantic validation
  build       --sources S --downloads D --data-root R

Record layout: one 230-byte header row, then ROWS fixed 230-byte ASCII rows
(228 characters + CRLF) of 24 comma-separated columns. Column 3 RADIUS
(F9.4, km), column 7 CHANID (I2 or A/B/C), column 15 TIME_OF_FLIGHT (F11.1,
ET ns), column 24 STARTPLS_WIDTH (F4.1, 99.9 = invalid).

Ground-return policy (rdr_ds.cat: "A Boolean value consists of CHANID/5,
where 1=noise and 0=ground"): keep a row iff CHANID is one of 0,1,2,3,4 and
STARTPLS_WIDTH != 99.9. Noise triggers (5..9) and ground triggers with an
invalid transmit pulse width (A, B, C; "highly degraded range accuracy")
are dropped. Undocumented single letters D..Z are dropped and counted
(undocumented_chanid_dropped); any other CHANID token is fatal. Tables
keeping fewer than MIN_KEPT rows are skipped.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_messenger_mla_rdr_ground_radius_tof_f64"
ROW_BYTES = 230
NCOLS = 24
HEADER = (b"Longitude,  Latitude,   Radius,    EphemerisTime,  MET, Frm, Chn, Pulswd,  Thrsh, Gain,"
          b"      Range, Emiss, TXmJ,             UTC,          TOF_ns_ET,  Sat_long,   Sat_lat,"
          b"   Sat_alt,  Offnad,  Phase, Sol_inc, SCRNGE, Seqid, Pwtx\r\n")
GROUND = {b"0", b"1", b"2", b"3", b"4"}
NOISE = {b"5", b"6", b"7", b"8", b"9"}
INVALID_PW = {b"A", b"B", b"C"}
# Undocumented single-hex-digit codes seen in the served tables (e.g. 'E' in
# mlascirdr1105051925 row 57224, with STARTPLS_WIDTH 99.9 among noise rows).
# Never ground (not in 0..4): any single uppercase letter D..Z is dropped and
# counted; any other token (empty, lowercase, multi-character) is fatal.
UNDOCUMENTED = {bytes([c]) for c in range(ord("D"), ord("Z") + 1)}
RADIUS_MIN, RADIUS_MAX = 2380.0, 2480.0   # km, fatal sanity band for kept rows
TOF_MIN, TOF_MAX = 1.0e3, 2.0e7           # ns (0.15 km .. 3000 km one-way range), fatal band;
# the 2015 low-altitude campaign reaches ranges below 15 km (mlascirdr1503010457
# row 20979: TOF 99931.6 ns, ~15 km), so the floor only rejects zero/garbage values.
MIN_KEPT = 1000
SERIES = ("ground_radius_km_f64", "ground_tof_ns_f64")
# Column (1-based START_BYTE, BYTES) as declared by MLASCIRDR.FMT V8.2
FMT_EXPECT = {
    "RADIUS": (3, 22, 9, "ASCII_REAL", "F9.4", "KM"),
    "CHANID": (7, 64, 2, "ASCII_INTEGER", "I2", None),
    "TIME_OF_FLIGHT": (15, 139, 11, "ASCII_REAL", "F11.1", "NANOSECOND"),
    "STARTPLS_WIDTH": (24, 225, 4, "ASCII_REAL", "F4.1", "nanosecond"),
}


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_sources(path):
    rows = {}
    order = []
    with open(path, encoding="ascii") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            r["tab_bytes"] = int(r["tab_bytes"])
            r["rows"] = int(r["rows"])
            rows[r["stem"]] = r
            order.append(r["stem"])
    return rows, order


def parse_table(data, expected_rows=None):
    """Return (radius_list, tof_list, stats). Raises ValueError on structural problems."""
    if len(data) % ROW_BYTES:
        raise ValueError(f"size {len(data)} is not a multiple of {ROW_BYTES}")
    if data[:ROW_BYTES] != HEADER:
        raise ValueError(f"unexpected header {data[:ROW_BYTES]!r}")
    n = len(data) // ROW_BYTES - 1
    if expected_rows is not None and n != expected_rows:
        raise ValueError(f"{n} rows, expected {expected_rows}")
    radius = []
    tof = []
    st = {"rows": n, "ground_kept": 0, "noise_dropped": 0, "invalid_pulse_width_dropped": 0,
          "ground_pw999_dropped": 0, "undocumented_chanid_dropped": 0}
    for i in range(1, n + 1):
        row = data[i * ROW_BYTES:(i + 1) * ROW_BYTES]
        if row[-2:] != b"\r\n":
            raise ValueError(f"row {i} does not end in CRLF")
        f = row[:-2].split(b",")
        if len(f) != NCOLS:
            raise ValueError(f"row {i} has {len(f)} columns")
        ch = f[6].strip()
        if ch in GROUND:
            if f[23].strip() == b"99.9":
                st["ground_pw999_dropped"] += 1
                continue
            r = float(f[2])
            t = float(f[14])
            if not (RADIUS_MIN <= r <= RADIUS_MAX):
                raise ValueError(f"row {i}: ground radius {r} outside {RADIUS_MIN}..{RADIUS_MAX} km")
            if not (TOF_MIN <= t <= TOF_MAX):
                raise ValueError(f"row {i}: ground TOF {t} outside {TOF_MIN}..{TOF_MAX} ns")
            radius.append(r)
            tof.append(t)
            st["ground_kept"] += 1
        elif ch in NOISE:
            st["noise_dropped"] += 1
        elif ch in INVALID_PW:
            st["invalid_pulse_width_dropped"] += 1
        elif ch in UNDOCUMENTED:
            st["undocumented_chanid_dropped"] += 1
        else:
            raise ValueError(f"row {i}: unknown CHANID {ch!r}")
    return radius, tof, st


def synth_row(lon, lat, rad, chan, tof, pw):
    parts = [f"{lon:9.5f}", f"{lat:10.5f}", f"{rad:9.4f}", f"{386579832.870533:17.6f}", f"{241795232:10d}",
             f"{0:2d}", f"{chan:>2}", f"{298.5:6.1f}", f"{0.0977:7.4f}", f"{9.993:6.3f}", f"{1153.0008:10.4f}",
             f"{33.4:6.2f}", f"{15.7:5.1f}", "2012-04-01T19:16:06.6838", f"{tof:11.1f}", f"{276.45688:10.5f}",
             f"{43.57406:10.5f}", f"{1023.3062:10.5f}", f"{22.839:8.3f}", f"{102.173:8.3f}", f"{44.43:7.2f}",
             f"{38589:6d}", f"{195:6d}", f"{pw:4.1f}"]
    widths = (9, 10, 9, 17, 10, 2, 2, 6, 7, 6, 10, 6, 5, 25, 11, 10, 10, 10, 8, 8, 7, 6, 6, 5)  # as served
    row = ",".join(p.rjust(w) for p, w in zip(parts, widths)).encode() + b"\r\n"
    assert len(row) == ROW_BYTES, len(row)
    return row


def self_test():
    rows = [
        synth_row(286.12544, 36.04799, 2442.0552, "0", 7692498.2, 16.6),
        synth_row(286.32281, 35.86778, 2426.6078, "6", 7816110.3, 16.6),
        synth_row(286.37916, 35.81612, 2441.9999, "1", 7851216.4, 16.6),
        synth_row(286.37916, 35.81612, 2441.0001, "B", 7851216.4, 99.9),
        synth_row(286.37916, 35.81612, 2440.5, "4", 7851216.5, 99.9),
        synth_row(286.37916, 35.81612, 2439.1234, "3", 99931.6, 16.4),
        synth_row(286.37916, 35.81612, 2440.7356, "E", 4470886.7, 99.9),
    ]
    data = HEADER + b"".join(rows)
    r, t, st = parse_table(data, expected_rows=7)
    assert r == [2442.0552, 2441.9999, 2439.1234], r
    assert t == [7692498.2, 7851216.4, 99931.6], t
    assert st == {"rows": 7, "ground_kept": 3, "noise_dropped": 1, "invalid_pulse_width_dropped": 1,
                  "ground_pw999_dropped": 1, "undocumented_chanid_dropped": 1}, st
    packed = struct.pack(f"<{len(r)}d", *r)
    assert len(packed) == 24 and struct.unpack("<3d", packed) == tuple(r)
    assert all(f"{v:9.4f}" == s for v, s in zip(r, ("2442.0552", "2441.9999", "2439.1234")))
    for bad in (data[:-1], data.replace(b"Radius", b"Radiux"), HEADER + rows[0][:-2] + b"\n\n",
                HEADER + synth_row(1, 1, 2300.0, "0", 7e6, 16.0), HEADER + synth_row(1, 1, 2440.0, "", 7e6, 16.0),
                HEADER + synth_row(1, 1, 2440.0, "x", 7e6, 16.0),
                HEADER + synth_row(1, 1, 2440.0, "EE", 7e6, 16.0),
                HEADER + synth_row(1, 1, 2440.0, "1", 5e2, 16.0)):
        try:
            parse_table(bad)
        except ValueError:
            continue
        die("self-test: malformed table accepted")
    print("self-test ok")


def parse_fmt(text):
    cols = {}
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT", text, re.S):
        kv = dict((k, v.strip().strip('"')) for k, v in re.findall(r"^\s*(\w+)\s*=\s*([^\n]*)$", block, re.M))
        cols[kv["NAME"]] = kv
    return cols


def check_fmt(path):
    cols = parse_fmt(open(path, encoding="latin-1").read())
    if len(cols) != NCOLS:
        die(f"fmt declares {len(cols)} columns")
    for name, (num, start, nbytes, dtype, fmtstr, unit) in FMT_EXPECT.items():
        c = cols.get(name)
        if not c or int(c["COLUMN_NUMBER"]) != num or int(c["START_BYTE"]) != start or int(c["BYTES"]) != nbytes \
                or c["DATA_TYPE"] != dtype or c["FORMAT"] != fmtstr or (unit and c.get("UNIT") != unit):
            die(f"fmt column {name} differs from the expected layout: {c}")
    print("fmt ok")


def check_label(sources, stem, label):
    src, _ = load_sources(sources)
    r = src[stem]
    text = open(label, encoding="latin-1").read()

    def val(key):
        m = re.search(rf"^\s*{key}\s*=\s*(.+?)\s*$", text, re.M)
        if not m:
            die(f"{stem}.lbl lacks {key}")
        return m.group(1).strip().strip('"')

    want_md5 = r["lbl_md5"]
    got_md5 = hashlib.md5(open(label, "rb").read()).hexdigest()
    if got_md5 != want_md5:
        die(f"{stem}.lbl MD5 {got_md5} != {want_md5}")
    checks = {
        "FILE_RECORDS": str(r["rows"] + 1), "RECORD_BYTES": "230", "ROW_BYTES": "230", "ROWS": str(r["rows"]),
        "COLUMNS": "24", "PRODUCT_ID": f"{stem.upper()}.TAB", "TARGET_NAME": "MERCURY",
        "DATA_SET_ID": "MESS-E/V/H-MLA-3/4-CDR/RDR-DATA-V2.0", "INSTRUMENT_ID": "MLA",
        "MISSION_PHASE_NAME": r["mission_phase"].replace("_", " "), "^STRUCTURE": "MLASCIRDR.FMT",
    }
    for k, v in checks.items():
        got = val(re.escape(k))
        if got != v:
            die(f"{stem}.lbl {k}={got!r}, expected {v!r}")
    print(f"label ok {stem} rows={r['rows']} orbit={val('ORBIT_NUMBER')}")


def check_tab(sources, stem, tab):
    src, _ = load_sources(sources)
    r = src[stem]
    data = open(tab, "rb").read()
    if len(data) != r["tab_bytes"]:
        die(f"{stem}.tab is {len(data)} bytes, expected {r['tab_bytes']}")
    md5 = hashlib.md5(data).hexdigest()
    if md5 != r["tab_md5"]:
        die(f"{stem}.tab MD5 {md5} != {r['tab_md5']}")
    try:
        _, _, st = parse_table(data, expected_rows=r["rows"])
    except ValueError as e:
        die(f"{stem}.tab: {e}")
    print(f"tab ok {stem} " + " ".join(f"{k}={v}" for k, v in st.items()))


def label_meta(path):
    text = open(path, encoding="latin-1").read()
    out = {}
    for key in ("ORBIT_NUMBER", "START_TIME", "STOP_TIME", "PRODUCT_VERSION_ID", "MISSION_PHASE_NAME"):
        m = re.search(rf"^\s*{key}\s*=\s*(.+?)\s*$", text, re.M)
        out[key.lower()] = m.group(1).strip().strip('"') if m else None
    return out


def build(sources, downloads, data_root):
    src, order = load_sources(sources)
    sample_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in [os.path.join(sample_root, s) for s in SERIES] + [index_dir, filt_dir]:
        os.makedirs(d, exist_ok=True)
        if d.startswith(sample_root):
            for old in os.listdir(d):
                if old.endswith(".f64"):
                    os.remove(os.path.join(d, old))
    index_rows = []
    stats = {"tables": len(order), "emitted": 0, "skipped_below_min_kept": [], "totals": {}}
    for n, stem in enumerate(order, 1):
        r = src[stem]
        base = os.path.join(downloads, r["year"], r["month"], stem)
        data = open(base + ".tab", "rb").read()
        if len(data) != r["tab_bytes"]:
            die(f"{stem}.tab size {len(data)} != {r['tab_bytes']}")
        try:
            radius, tof, st = parse_table(data, expected_rows=r["rows"])
        except ValueError as e:
            die(f"{stem}: {e}")
        for k, v in st.items():
            stats["totals"][k] = stats["totals"].get(k, 0) + v
        if st["ground_kept"] < MIN_KEPT:
            stats["skipped_below_min_kept"].append({"stem": stem, **st})
            print(f"skip {n}/{len(order)} {stem} ground_kept={st['ground_kept']} < {MIN_KEPT}")
            continue
        meta = label_meta(base + ".lbl")
        for sid, vals in zip(SERIES, (radius, tof)):
            payload = struct.pack(f"<{len(vals)}d", *vals)
            rel = os.path.join("samples", DATASET_ID, sid, stem + ".f64")
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            stored = struct.unpack(f"<{len(vals)}d", payload)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "endianness": "little", "float_format": "ieee754",
                "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": len(vals),
                "source_file": f"rdr_radr/{r['year']}/{r['month']}/{stem}.tab", "source_md5": r["tab_md5"],
                "orbit_number": meta["orbit_number"], "mission_phase": meta["mission_phase_name"],
                "start_time": meta["start_time"], "stop_time": meta["stop_time"],
                "product_version": meta["product_version_id"], **st,
                "min": min(stored), "max": max(stored), "distinct_values": len(set(stored)),
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
            })
        stats["emitted"] += 1
        print(f"built {n}/{len(order)} {stem} rows={st['rows']} kept={st['ground_kept']} "
              f"radius={min(radius):.4f}..{max(radius):.4f} tof={min(tof):.1f}..{max(tof):.1f}")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    for sid in SERIES:
        rows = [x for x in index_rows if x["series_id"] == sid]
        stats[sid] = {"samples": len(rows), "values": sum(x["value_count"] for x in rows),
                      "bytes": sum(x["sample_size_bytes"] for x in rows),
                      "min": min(x["min"] for x in rows), "max": max(x["max"] for x in rows),
                      "median_values": sorted(x["value_count"] for x in rows)[len(rows) // 2]}
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="ascii") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "skipped_below_min_kept"}, indent=1))
    print(f"skipped_below_min_kept={len(stats['skipped_below_min_kept'])}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("check-fmt"); p.add_argument("--fmt", required=True)
    p = sub.add_parser("check-label"); p.add_argument("--sources", required=True); p.add_argument("--stem", required=True); p.add_argument("--label", required=True)
    p = sub.add_parser("check-tab"); p.add_argument("--sources", required=True); p.add_argument("--stem", required=True); p.add_argument("--tab", required=True)
    p = sub.add_parser("build"); p.add_argument("--sources", required=True); p.add_argument("--downloads", required=True); p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    if a.cmd == "self-test":
        self_test()
    elif a.cmd == "check-fmt":
        check_fmt(a.fmt)
    elif a.cmd == "check-label":
        check_label(a.sources, a.stem, a.label)
    elif a.cmd == "check-tab":
        check_tab(a.sources, a.stem, a.tab)
    else:
        build(a.sources, a.downloads, a.data_root)


if __name__ == "__main__":
    main()
