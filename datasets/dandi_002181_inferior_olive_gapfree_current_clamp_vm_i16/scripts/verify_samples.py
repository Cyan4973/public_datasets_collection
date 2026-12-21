#!/usr/bin/env python3
"""Independent verifier for dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16.

Does not import the build code: re-reads each pinned .abf with its own minimal
ABF2 header decoding, re-derives the Vm channel (every second int16 of the
data section) and compares it byte-for-byte with the emitted sample, re-applies
the same full-trace quality rules as build (short / constant / railed / few
distinct codes / dominant code / median Vm outside -85..-25 mV), and checks the
index rows and manifest totals.
"""
import argparse
import array
import collections
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16"
SERIES_ID = "current_clamp_vm_i16"
MV_PER_CODE = 10.0 / 32768 / 0.01
MIN_VM_VALUES = 1_000_000
RAIL_CODE = 32700
MAX_RAIL_FRACTION = 0.001
MIN_DISTINCT = 50
MAX_MODE_SHARE = 0.5
VM_BAND_MV = (-85.0, -25.0)
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_selection(path):
    with open(path) as f:
        cols = f.readline().rstrip("\n").split("\t")
        return [dict(zip(cols, l.rstrip("\n").split("\t"))) for l in f if l.strip()]


def abf_facts(path):
    with open(path, "rb") as f:
        head = f.read(65536)
    if head[:4] != b"ABF2":
        fail("not ABF2: " + path)
    fmt, = struct.unpack("<h", head[30:32])
    sec = {}
    for i, name in enumerate(["proto", "adc", "dac", "epoch", "adcperdac", "epochperdac", "userlist",
                              "statsregion", "math", "strings", "data"]):
        sec[name] = struct.unpack("<IIq", head[76 + 16 * i:92 + 16 * i])
    pb = sec["proto"][0] * 512
    mode, interval = struct.unpack("<hf", head[pb:pb + 6])
    adc_range, = struct.unpack("<f", head[pb + 110:pb + 114])
    adc_res, = struct.unpack("<i", head[pb + 118:pb + 122])
    sb, sbytes, _ = sec["strings"]
    sraw = head[sb * 512:sb * 512 + sbytes]
    if sraw[:4] != b"SSCH":
        fail("Strings section magic missing: " + path)
    strings = [b""] + sraw[44:].split(b"\x00")
    ab, abytes, an = sec["adc"]
    adcs = []
    for k in range(an):
        e = head[ab * 512 + k * abytes: ab * 512 + (k + 1) * abytes]
        addit, = struct.unpack("<f", e[6:10])
        pgain, = struct.unpack("<f", e[28:32])
        scale, = struct.unpack("<f", e[40:44])
        sgain, = struct.unpack("<f", e[48:52])
        ni, ui = struct.unpack("<ii", e[74:82])
        adcs.append({"name": strings[ni].decode("latin-1").strip(),
                     "units": strings[ui].decode("latin-1").strip(),
                     "lsb_mv": adc_range / adc_res / (scale * sgain * pgain * addit)})
    proto_idx, = struct.unpack("<I", head[72:76])
    db, dbytes, dn = sec["data"]
    return {"fmt": fmt, "mode": mode, "interval": interval, "adcs": adcs,
            "protocol": strings[proto_idx].decode("latin-1"),
            "data_offset": db * 512, "elem": dbytes, "count": dn}


def trace_rules(vm):
    n = len(vm)
    counts = collections.Counter(vm)
    ordered = sorted(counts)
    acc = 0
    med = None
    for k in ordered:
        acc += counts[k]
        if 2 * acc >= n:
            med = k
            break
    rail = sum(c for k, c in counts.items() if abs(k) >= RAIL_CODE)
    mode_n = max(counts.values())
    problems = []
    if n < MIN_VM_VALUES:
        problems.append("short")
    if len(counts) == 1:
        problems.append("constant")
    if rail > MAX_RAIL_FRACTION * n:
        problems.append("railed")
    if len(counts) < MIN_DISTINCT:
        problems.append("too_few_distinct_codes")
    if mode_n > MAX_MODE_SHARE * n:
        problems.append("dominant_code")
    if not (VM_BAND_MV[0] <= med * MV_PER_CODE <= VM_BAND_MV[1]):
        problems.append("median_vm_out_of_band")
    return problems, ordered[0], ordered[-1], med


def manifest_totals(path):
    text = open(path).read()
    m = re.search(r'\[\[series\]\]\s*\nid = "%s"(.*?)(\n\[\[|\Z)' % SERIES_ID, text, re.S)
    if not m:
        fail("series %s not in manifest" % SERIES_ID)
    body = m.group(1)
    sc = int(re.search(r"\nsample_count = (\d+)", body).group(1))
    tb = int(re.search(r"\ntotal_size_bytes = (\d+)", body).group(1))
    return sc, tb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("verifier assumes a little-endian host (array('h') byte order)")
    sel = read_selection(os.path.join(a.recipe_dir, "selection.tsv"))
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    if len(rows) != len(sel):
        fail("index has %d rows, selection %d" % (len(rows), len(sel)))
    sample_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if len(on_disk) != len(sel):
        fail("sample dir has %d files, expected %d" % (len(on_disk), len(sel)))
    subjects = set()
    hashes = set()
    total_bytes = 0
    total_vals = 0
    for s, row in zip(sel, rows):
        for k in REQUIRED_INDEX:
            if k not in row:
                fail("index row lacks %s" % k)
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail("index type fields wrong: %r" % row)
        if row["source_path"] != s["path"]:
            fail("index order differs from selection at %s" % s["path"])
        src = os.path.join(a.data_root, "downloads", DATASET_ID, "abf", s["path"].replace("/", "__"))
        if os.path.getsize(src) != int(s["size_bytes"]):
            fail("download size drift " + src)
        h = hashlib.sha256()
        with open(src, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                h.update(chunk)
        if h.hexdigest() != s["sha256"]:
            fail("sha256 drift " + src)
        fx = abf_facts(src)
        names = [(x["name"], x["units"]) for x in fx["adcs"]]
        ch = s["vm_channel"][3]
        if not (fx["fmt"] == 0 and fx["mode"] == 3 and abs(fx["interval"] - 50.0) < 1e-6
                and fx["elem"] == 2 and fx["count"] % 2 == 0
                and names == [("Vm_%s_prim" % ch, "mV"), ("Im_%s_sec" % ch, "pA")]
                and fx["protocol"].endswith("dumperModeRecording_ch%s_currentClamp.pro" % ch)
                and abs(fx["adcs"][0]["lsb_mv"] - MV_PER_CODE) < 1e-6):
            fail("header filter fails for %s: %r" % (s["path"], fx))
        with open(src, "rb") as f:
            f.seek(fx["data_offset"])
            data = f.read(2 * fx["count"])
        if len(data) != 2 * fx["count"]:
            fail("truncated data section " + src)
        n = fx["count"] // 2
        allv = array.array("h")
        allv.frombytes(data)
        del data
        vm = allv[0::2]
        del allv
        if len(vm) != n:
            fail("de-interleave length mismatch " + src)
        expect = vm.tobytes()
        sp = os.path.join(a.data_root, row["sample_path"])
        got = open(sp, "rb").read()
        if got != expect:
            fail("sample bytes differ from re-derived Vm channel: " + sp)
        if row["value_count"] != n or row["sample_size_bytes"] != 2 * n or len(got) != 2 * n:
            fail("index counts wrong for " + sp)
        problems, lo, hi, med = trace_rules(vm)
        if problems:
            fail("%s fails rules %s" % (s["path"], problems))
        if row.get("min_value") != lo or row.get("max_value") != hi:
            fail("index min/max wrong for " + sp)
        d = hashlib.sha256(got).hexdigest()
        if d in hashes:
            fail("duplicate sample " + sp)
        hashes.add(d)
        subjects.add(s["subject"])
        total_bytes += len(got)
        total_vals += n
        print("ok %s values=%d median_mv=%.2f range=[%d,%d]" % (s["path"], n, med * MV_PER_CODE, lo, hi))
    if len(subjects) != len(sel):
        fail("expected one sample per subject")
    sc, tb = manifest_totals(os.path.join(a.recipe_dir, "manifest.toml"))
    if sc != len(rows) or tb != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (sc, tb, len(rows), total_bytes))
    vals = sorted(r["value_count"] for r in rows)
    print("verify_summary samples=%d subjects=%d values=%d bytes=%d median_values=%d"
          % (len(rows), len(subjects), total_vals, total_bytes, vals[len(vals) // 2]))


if __name__ == "__main__":
    main()
