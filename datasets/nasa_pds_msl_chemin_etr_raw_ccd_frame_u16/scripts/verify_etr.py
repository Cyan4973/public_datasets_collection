#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_chemin_etr_raw_ccd_frame_u16.

Does not import etr.py. For every pinned frame it re-reads the detached PDS3
label with a separate regex scanner (ROWS, ROW_BYTES, RECORD_BYTES, product
identity), re-reads the downloaded 698,716-byte row, checks the pinned header
SHA-256 and checksum word, re-parses the frame header and housekeeping with
its own offsets, decodes SCIENCE_DATA with struct ('>349200H', not array
byteswap), re-applies the same pixel policy (median via sorted list), the
eligibility rule (nominal parameters, instrument status bits) and the
duplicate rules (housekeeping acquisition key, identical payload), and
byte-compares with the emitted little-endian sample. Then checks the index
rows, the drop set and the manifest totals; rejects constant or degenerate
samples.
"""
import argparse
import csv
import hashlib
import json
import re
import struct
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_etr_raw_ccd_frame_u16"
SERIES_ID = "chemin_etr_raw_ccd_dn_u16"
ROW = 698716
N = 582 * 600
MEDIAN_MAX = 1000
MIN_DISTINCT = 100
SAT_MAX = 0.01 * N
STATUS_BITS = 0x01E0


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_facts(text):
    body = re.split(r"(?m)^END\s*$", re.sub(r"/\*.*?\*/", "", text, flags=re.S))[0]

    def key(name):
        m = re.search(r"(?m)^\s*" + re.escape(name) + r"\s*=\s*(.+?)\s*$", body)
        if not m:
            fail(f"label lacks {name}")
        return m.group(1).strip().strip('"').strip()

    obj = re.search(r"(?ms)^\s*OBJECT\s*=\s*TRANSMIT_RAW_TABLE\s*$(.*?)^\s*END_OBJECT\s*=\s*TRANSMIT_RAW_TABLE", body)
    if not obj:
        fail("label lacks TRANSMIT_RAW_TABLE")
    tb = obj.group(1)
    ptr = re.search(r'\^TRANSMIT_RAW_TABLE\s*=\s*\(\s*"([^"]+)"\s*,\s*1\s*\)', body)
    if not ptr:
        fail("label lacks ^TRANSMIT_RAW_TABLE pointer")
    return {
        "rows": int(re.search(r"(?m)^\s*ROWS\s*=\s*(\d+)", tb).group(1)),
        "row_bytes": int(re.search(r"(?m)^\s*ROW_BYTES\s*=\s*(\d+)", tb).group(1)),
        "record_bytes": int(key("RECORD_BYTES")),
        "product_type": key("PRODUCT_TYPE"),
        "apid_name": key("APPLICATION_PROCESS_NAME"),
        "status": key("MSL:PRODUCT_COMPLETION_STATUS"),
        "sol": int(key("PLANET_DAY_NUMBER")),
        "file": ptr.group(1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root).resolve()
    ddir = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    index = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))

    labels, expected, dropped, keys, payloads = {}, [], [], set(), set()
    for r in rows:
        pid = r["product_id"]
        if pid not in labels:
            lraw = (ddir / "labels" / (pid + ".lbl")).read_bytes()
            if hashlib.md5(lraw).hexdigest() != r["lbl_md5"]:
                fail(f"{pid}: label MD5 differs from volume manifest pin")
            labels[pid] = label_facts(lraw.decode("ascii"))
        f = labels[pid]
        if (f["product_type"], f["apid_name"], f["status"]) != ("CHEMIN_ETR", "ChmnTransmitRaw", "COMPLETE_CHECKSUM_PASS"):
            fail(f"{pid}: label identity {f}")
        if f["file"].lower() != pid + ".dat" or f["sol"] != int(r["sol"]):
            fail(f"{pid}: label pointer/sol mismatch")
        if f["row_bytes"] != ROW or f["record_bytes"] != f["rows"] * ROW or not 0 <= int(r["row"]) < f["rows"]:
            fail(f"{pid}: table layout {f} row {r['row']}")
        raw = (ddir / "frames" / f"{pid}_r{int(r['row']):02d}.row").read_bytes()
        if len(raw) != ROW:
            fail(f"{pid} row {r['row']}: size {len(raw)}")
        if hashlib.sha256(raw[:312]).hexdigest() != r["header_sha256"]:
            fail(f"{pid} row {r['row']}: header SHA-256")
        flen, ctl, dlen = struct.unpack(">III", raw[:12])
        if (flen, ctl, dlen) != (ROW - 4, 0x4FA00001, ROW - 16):
            fail(f"{pid} row {r['row']}: frame header {flen, ctl, dlen}")
        if int(r["checksum_word"], 16) != struct.unpack(">I", raw[ROW - 4:])[0]:
            fail(f"{pid} row {r['row']}: checksum word")
        hk = raw[12:312]
        p26, p28 = struct.unpack(">H", hk[52:54])[0], struct.unpack(">H", hk[56:58])[0]
        p36, p37 = struct.unpack(">HH", hk[72:76])
        status = struct.unpack(">I", hk[196:200])[0]
        if (p26, p28, p36, p37) != (582, 10, 0, 4095) or status & STATUS_BITS != STATUS_BITS:
            fail(f"{pid} row {r['row']}: ineligible housekeeping {p26, p28, p36, p37, hex(status)}")
        key = (struct.unpack(">I", hk[192:196])[0], struct.unpack(">H", hk[218:220])[0])
        if key != (int(r["hk_time"]), int(r["hk_raw_frame_number"])):
            fail(f"{pid} row {r['row']}: housekeeping key")
        if key in keys:
            fail(f"{pid} row {r['row']}: acquisition key {key} pinned twice")
        keys.add(key)
        vals = struct.unpack(f">{N}H", raw[312:312 + 2 * N])
        s = sorted(vals)
        if s[-1] > 4095:
            fail(f"{pid} row {r['row']}: value {s[-1]} beyond 12 bits")
        median = s[N // 2]
        distinct = len(set(s))
        sat = vals.count(4095)
        le = struct.pack(f"<{N}H", *vals)
        tag = f"{pid.upper()}_r{int(r['row']):02d}"
        if median > MEDIAN_MAX or distinct < MIN_DISTINCT or sat > SAT_MAX:
            dropped.append(tag)
            continue
        h = hashlib.sha256(le).hexdigest()
        if h in payloads:
            dropped.append(tag)
            continue
        payloads.add(h)
        expected.append((r, le, h, s[0], s[-1], distinct))

    if len(index) != len(expected):
        fail(f"index rows {len(index)} != expected samples {len(expected)}")
    if sorted(d["product_id"] + f"_r{d['row']:02d}" for d in summary["dropped"]) != sorted(dropped):
        fail("drop set differs from build_summary.json")
    names = set()
    for (r, le, h, vmin, vmax, distinct), row in zip(expected, index):
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": 2 * N, "value_count": N, "min": vmin, "max": vmax, "sha256": h}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"index {row.get('sample_path')}: {k}={row.get(k)!r} expected {v!r}")
        if row["product_id"] != r["product_id"].upper() or row["row"] != int(r["row"]):
            fail(f"index order differs at {row['sample_path']}")
        path = root / row["sample_path"]
        if path.parent.resolve() != sdir.resolve():
            fail(f"sample outside series dir: {path}")
        data = path.read_bytes()
        if data != le:
            fail(f"{path.name}: bytes differ from independent decode")
        if vmin == vmax or distinct < MIN_DISTINCT:
            fail(f"{path.name}: constant or degenerate")
        names.add(path.name)
    on_disk = {p.name for p in sdir.glob("*")}
    if on_disk != names:
        fail(f"sample dir has {len(on_disk)} files, index lists {len(names)}")

    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(expected) or ser[0]["total_size_bytes"] != len(expected) * 2 * N:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != "
             f"{len(expected)}/{len(expected) * 2 * N}")
    sols = {int(r["sol"]) for r, *_ in expected}
    if len(expected) < 100 or len(sols) < 100:
        fail(f"scope too thin: {len(expected)} frames over {len(sols)} sols")
    print(f"verified samples={len(expected)} dropped={len(dropped)} sols={len(sols)} "
          f"bytes={len(expected) * 2 * N} labels={len(labels)}")


if __name__ == "__main__":
    main()
