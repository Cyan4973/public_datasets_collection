#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_chemin_eea_energy_histogram_counts_u32.

Does not import eea.py. For every pinned product it re-reads the detached
PDS3 label with a separate flat keyword scanner, derives the histogram offset
as RECORD_BYTES - HISTOGRAM BYTES (the label's ^HISTOGRAM pointer holds the
histogram size, 16384, instead of the start byte, a known label quirk) and
cross-checks it against the HOUSEKEEPING_TABLE ROW_BYTES, decodes the
histogram with array('I') + byteswap (not struct), re-applies the same
quality/regime policy and duplicate rules (identical payload, or identical
housekeeping (TIME, RAW_FRAME_NUMBER) acquisition key; first kept occurrence
wins), byte-compares with the emitted sample, and checks the index rows and
manifest totals. Rejects constant or degenerate samples.
"""
import argparse
import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_eea_energy_histogram_counts_u32"
SERIES_ID = "chemin_eea_all_event_energy_histogram_u32"
MIN_TOTAL = 1_000_000
MIN_DISTINCT = 3
PEDESTAL_CHANNELS = 128
MIN_PEDESTAL_SHARE = 0.5
MIN_LAST_NONZERO = 2048


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_facts(text):
    body = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    body = re.split(r"(?m)^END\s*$", body)[0]

    def key(name, src=body):
        m = re.search(r"(?m)^\s*" + re.escape(name) + r"\s*=\s*(.+?)\s*$", src)
        if not m:
            fail(f"label lacks {name}")
        return m.group(1).strip().strip('"').strip()

    def block(name):
        m = re.search(r"(?ms)^\s*OBJECT\s*=\s*" + name + r"\s*$(.*?)^\s*END_OBJECT\s*=\s*" + name + r"\s*$", body)
        if not m:
            fail(f"label lacks {name} object")
        return m.group(1)

    hist, hk = block("HISTOGRAM"), block("HOUSEKEEPING_TABLE")
    ptr = re.search(r'\^HISTOGRAM\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*<BYTES>\s*\)', body)
    if not ptr:
        fail("label lacks ^HISTOGRAM pointer")
    return {
        "record_bytes": int(key("RECORD_BYTES")),
        "product_type": key("PRODUCT_TYPE"),
        "apid": key("APPLICATION_PROCESS_ID"),
        "apid_name": key("APPLICATION_PROCESS_NAME"),
        "status": key("MSL:PRODUCT_COMPLETION_STATUS"),
        "sol": int(key("PLANET_DAY_NUMBER")),
        "hist_file": ptr.group(1),
        "hist_pointer": int(ptr.group(2)),
        "items": int(key("ITEMS", hist)),
        "item_bytes": int(key("ITEM_BYTES", hist)),
        "hist_bytes": int(key("BYTES", hist)),
        "data_type": key("DATA_TYPE", hist),
        "hk_row_bytes": int(key("ROW_BYTES", hk)),
        "hk_rows": int(key("ROWS", hk)),
        "objects": sorted(re.findall(r"(?m)^\s*OBJECT\s*=\s*(\w+)", body)),
    }


def decode_be_u32(buf):
    a = array.array("I")
    if a.itemsize != 4:
        fail("platform array('I') is not 4 bytes")
    a.frombytes(buf)
    if sys.byteorder == "little":
        a.byteswap()
    return a


def to_le_bytes(a):
    b = array.array("I", a)
    if sys.byteorder == "big":
        b.byteswap()
    return b.tobytes()


def be16(raw, off):
    return raw[off] << 8 | raw[off + 1]


def be32(raw, off):
    return raw[off] << 24 | raw[off + 1] << 16 | raw[off + 2] << 8 | raw[off + 3]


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

    expected, dropped, first_seen, first_key = [], [], set(), set()
    for r in rows:
        pid = r["product_id"]
        lraw = (ddir / (pid + ".lbl")).read_bytes()
        draw = (ddir / (pid + ".dat")).read_bytes()
        if hashlib.md5(lraw).hexdigest() != r["lbl_md5"] or hashlib.md5(draw).hexdigest() != r["dat_md5"]:
            fail(f"{pid}: MD5 differs from volume manifest pin")
        f = label_facts(lraw.decode("ascii"))
        if (f["product_type"], f["apid"], f["apid_name"], f["status"]) != ("CHEMIN_EEA", "153", "ChmnEnergyAll", "COMPLETE_CHECKSUM_PASS"):
            fail(f"{pid}: label identity {f}")
        if f["hist_file"].lower() != pid + ".dat" or f["sol"] != int(r["sol"]):
            fail(f"{pid}: label pointer file/sol mismatch")
        if (f["data_type"], f["item_bytes"], f["items"]) != ("MSB_UNSIGNED_INTEGER", 4, 4096):
            fail(f"{pid}: histogram layout {f}")
        if f["objects"] != ["HISTOGRAM", "HOUSEKEEPING_TABLE"] or f["hk_rows"] != 1:
            fail(f"{pid}: objects {f['objects']}")
        off = f["record_bytes"] - f["hist_bytes"]
        if f["hist_bytes"] != f["items"] * f["item_bytes"] or off != f["hk_row_bytes"] or off != 300:
            fail(f"{pid}: histogram does not follow the housekeeping row and end the record")
        if f["hist_pointer"] not in (f["hist_bytes"], off + 1):
            fail(f"{pid}: unexpected ^HISTOGRAM pointer {f['hist_pointer']}")
        if len(draw) != f["record_bytes"]:
            fail(f"{pid}: file size {len(draw)} != RECORD_BYTES")
        h = decode_be_u32(draw[off:off + f["hist_bytes"]])
        total = sum(h)
        nzs = [i for i in range(len(h)) if h[i] != 0]
        distinct = len(set(h))
        ped = sum(h[:PEDESTAL_CHANNELS]) / total if total else 0.0
        last_nz = nzs[-1] if nzs else -1
        if total < MIN_TOTAL or distinct < MIN_DISTINCT or round(ped, 6) < MIN_PEDESTAL_SHARE or last_nz < MIN_LAST_NONZERO:
            dropped.append(pid.upper())
            continue
        payload = to_le_bytes(h)
        dg = hashlib.sha256(payload).digest()
        if dg in first_seen:
            dropped.append(pid.upper())
            continue
        acq = (be32(draw, 192), be16(draw, 218))  # housekeeping TIME, RAW_FRAME_NUMBER
        if acq in first_key:
            dropped.append(pid.upper())
            continue
        first_seen.add(dg)
        first_key.add(acq)
        expected.append((r, payload, h, acq))

    if sorted(d["product_id"].upper() for d in summary["dropped"]) != sorted(dropped):
        fail(f"dropped set differs: build={[d['product_id'] for d in summary['dropped']]} verify={dropped}")
    if len(index) != len(expected):
        fail(f"index rows {len(index)} != expected samples {len(expected)}")
    entries = list(sdir.iterdir())
    if len(entries) != len(expected) or any(p.suffix != ".u32" for p in entries):
        fail(f"sample directory holds {len(entries)} entries, expected {len(expected)} .u32 files")

    sols, total_bytes, digests, keys = set(), 0, set(), set()
    above_u16 = 0
    for row, (r, payload, h, acq) in zip(index, expected):
        name = f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product_id']}.u32"
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_path,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(h),
            "shape": [4096], "product_id": r["product_id"].upper(), "sol": int(r["sol"]),
            "min": min(h), "max": max(h), "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} expected {v!r}")
        data = (root / want_path).read_bytes()
        if data != payload:
            fail(f"{name}: sample bytes differ from independent decode")
        if min(h) == max(h) or len(set(h)) < MIN_DISTINCT:
            fail(f"{name}: degenerate sample")
        if acq in keys:
            fail(f"{name}: housekeeping key {acq} shared with an earlier emitted sample")
        keys.add(acq)
        digests.add(checks["sha256"])
        sols.add(int(r["sol"]))
        total_bytes += len(data)
        above_u16 += max(h) > 0xFFFF
    if len(digests) != len(expected):
        fail("duplicate sample payloads")

    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    if prim[0]["sample_count"] != len(expected) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(expected)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB cap")
    print(f"verify_ok samples={len(expected)} dropped={len(dropped)} bytes={total_bytes} sols={len(sols)} "
          f"sol_range={min(sols)}-{max(sols)} samples_with_max_above_u16={above_u16}")


if __name__ == "__main__":
    main()
