#!/usr/bin/env python3
"""Independent verifier for dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16.

Re-derives every sample from the downloaded .fsa files with its own ABIF
directory walk (struct.unpack_from, per-element big-endian decode and
little-endian re-encode; it does not import scripts/fsa.py), then checks the
sample bytes, every index field, the exclusion policy (zero-length runs and
exact DATA1+DATA4 duplicates only), manifest totals, and rejects constant or
degenerate series.

Run provenance is re-derived independently of the builder (which parses the
RMdX XML with ElementTree): injection_time_s comes from the InSc tag
(elemtype 5, big-endian long), run_time_s and the constant acquisition
parameters from a byte-regex scan of the raw RMdX payload.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16"
SERIES = {"abi3730xl_fsa_sample_dye_data1_i16": 1, "abi3730xl_fsa_rox_ladder_data4_i16": 4}
EXPECTED_FILES = 4416
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")
CONSTANT_PARAMS = {b"Injection_Voltage": b"2.0", b"Run_Voltage": b"15.0", b"DC_Scale_Divisor": b"2.0",
                   b"DC_Down_Sample": b"1", b"DC_Laser_Power_Setting": b"25.0", b"Oven_Temperature": b"63",
                   b"First_ReadOut_Time": b"200", b"Second_ReadOut_Time": b"200", b"DC_Data_Delay": b"650"}
INJECTION_TIMES = {8, 10, 12}
RUN_TIMES = {1350, 1450}
PARAM_RE = re.compile(rb"<Token>([A-Za-z0-9_]+)</Token>\s*<Value>([^<]*)</Value>")
REQUIRED_SERIES = ("role", "representation_class", "natural_record_kind", "source_format", "source_field",
                   "numeric_kind", "bit_width", "endianness", "sample_count", "total_size_bytes", "output_path")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def walk_directory(buf: bytes) -> dict:
    if buf[0:4] != b"ABIF":
        fail("magic")
    n_entries = struct.unpack_from(">i", buf, 18)[0]
    dir_off = struct.unpack_from(">i", buf, 26)[0]
    if struct.unpack_from(">4s", buf, 6)[0] != b"tdir" or struct.unpack_from(">h", buf, 16)[0] != 28:
        fail("root directory")
    out = {}
    for i in range(n_entries):
        base = dir_off + 28 * i
        name = buf[base:base + 4].decode("latin-1")
        num = struct.unpack_from(">i", buf, base + 4)[0]
        etype = struct.unpack_from(">h", buf, base + 8)[0]
        count = struct.unpack_from(">i", buf, base + 12)[0]
        dsize = struct.unpack_from(">i", buf, base + 16)[0]
        if dsize <= 4:
            start = base + 20
        else:
            start = struct.unpack_from(">i", buf, base + 20)[0]
        if start + dsize > len(buf):
            fail(f"entry {name}{num} out of bounds")
        out[(name, num)] = (etype, count, start, dsize)
    return out


def short_array(buf: bytes, ent) -> list:
    etype, count, start, dsize = ent
    if etype != 4 or dsize != 2 * count:
        fail("DATA tag is not a short array")
    return [struct.unpack_from(">h", buf, start + 2 * k)[0] for k in range(count)]


def run_provenance(buf: bytes, d: dict, fn: str) -> tuple:
    """(injection_time_s from InSc, run_time_s from RMdX) with constant-parameter checks."""
    ent = d.get(("InSc", 1))
    if ent is None or ent[0] != 5 or ent[1] != 1 or ent[3] != 4:
        fail(f"{fn} InSc is not a single long")
    injection = struct.unpack_from(">i", buf, ent[2])[0]
    ent = d.get(("InVt", 1))
    if ent is None or ent[0] != 5 or struct.unpack_from(">i", buf, ent[2])[0] != 2000:
        fail(f"{fn} InVt is not 2000 V")
    ent = d.get(("RMdX", 1))
    if ent is None or ent[0] != 2:
        fail(f"{fn} RMdX missing or not char")
    xml = buf[ent[2]:ent[2] + ent[3]]
    params = {}
    for tok, val in PARAM_RE.findall(xml):
        if tok in params:
            fail(f"{fn} RMdX duplicate {tok!r}")
        params[tok] = val.strip()
    for tok, want in CONSTANT_PARAMS.items():
        if params.get(tok) != want:
            fail(f"{fn} RMdX {tok.decode()}={params.get(tok)!r} expected {want!r}")
    try:
        rmdx_injection = int(params[b"DC_Injection_Time"])
        run_time = int(params[b"DC_Run_Time"])
    except (KeyError, ValueError):
        fail(f"{fn} RMdX injection/run time unreadable")
    if rmdx_injection != injection or injection not in INJECTION_TIMES or run_time not in RUN_TIMES:
        fail(f"{fn} injection InSc={injection} RMdX={rmdx_injection} run_time={run_time} outside regime")
    return injection, run_time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")

    sources = []
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            fn, fid, size, md5 = line.rstrip("\n").split("\t")
            sources.append((fn, int(fid), int(size), md5))
    if len(sources) != EXPECTED_FILES:
        fail("sources.tsv row count")

    index = collections.defaultdict(dict)
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            for k in REQUIRED_INDEX:
                if k not in row:
                    fail(f"index row missing {k}")
            if row["series_id"] not in SERIES:
                fail(f"unknown series {row['series_id']}")
            if row["source_file"] in index[row["series_id"]]:
                fail(f"duplicate index row {row['source_file']}")
            index[row["series_id"]][row["source_file"]] = row

    seen_pairs = {}
    kept = 0
    excluded = []
    inj_hist = collections.Counter()
    run_hist = collections.Counter()
    per_series = {sid: {"n": 0, "values": 0, "bytes": 0, "hashes": set(), "constant": 0,
                        "hist": collections.Counter(), "min": 32767, "max": -32768} for sid in SERIES}
    for fn, fid, size, md5 in sources:
        buf = open(os.path.join(root, "downloads", DATASET_ID, "fsa", fn), "rb").read()
        if len(buf) != size or hashlib.md5(buf).hexdigest() != md5:
            fail(f"{fn} size/MD5")
        d = walk_directory(buf)
        chans = {n: short_array(buf, d[("DATA", n)]) for n in (1, 4)}
        lens = {len(chans[1]), len(chans[4])}
        for n in (2, 3):
            etype, count, _start, dsize = d[("DATA", n)]
            if etype != 4 or dsize != 2 * count:
                fail(f"{fn} DATA{n} is not a short array")
            lens.add(count)
        if len(lens) != 1:
            fail(f"{fn} unequal channel lengths")
        n_scans = lens.pop()
        injection_s, run_s = run_provenance(buf, d, fn)
        pair = hashlib.sha256(repr((chans[1], chans[4])).encode()).hexdigest()
        if n_scans == 0 or pair in seen_pairs:
            for sid in SERIES:
                if fn in index[sid]:
                    fail(f"{fn} should have been excluded")
            excluded.append(fn)
            continue
        seen_pairs[pair] = fn
        kept += 1
        inj_hist[str(injection_s)] += 1
        run_hist[str(run_s)] += 1
        stem = fn[:-4]
        for sid, tag in SERIES.items():
            row = index[sid].get(fn)
            if row is None:
                fail(f"{fn} missing from {sid}")
            vals = chans[tag]
            expect = b"".join(struct.pack("<h", v) for v in vals)
            rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            got = open(os.path.join(root, rel), "rb").read()
            if got != expect:
                fail(f"{rel} bytes differ from re-derived DATA{tag}")
            want = {
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel, "numeric_kind": "int",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(expect), "value_count": len(vals), "source_datafile_id": fid,
                "source_md5": md5, "source_field": f"ABIF DATA{tag}", "scan_count": n_scans,
                "injection_time_s": injection_s, "run_time_s": run_s,
                "min": min(vals), "max": max(vals), "saturated_32767_count": vals.count(32767),
                "sha256": hashlib.sha256(expect).hexdigest(),
            }
            for k, v in want.items():
                if row.get(k) != v:
                    fail(f"{fn} {sid} index {k}={row.get(k)!r} expected {v!r}")
            s = per_series[sid]
            s["n"] += 1
            s["values"] += len(vals)
            s["bytes"] += len(expect)
            s["hashes"].add(want["sha256"])
            s["min"] = min(s["min"], want["min"])
            s["max"] = max(s["max"], want["max"])
            if want["min"] == want["max"]:
                s["constant"] += 1
            s["hist"].update(vals)

    for sid in SERIES:
        if len(index[sid]) != kept:
            fail(f"{sid} index has {len(index[sid])} rows, expected {kept}")
        sdir = os.path.join(root, "samples", DATASET_ID, sid)
        if len(os.listdir(sdir)) != kept:
            fail(f"{sdir} holds {len(os.listdir(sdir))} files, expected {kept}")

    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="utf-8"))
    if stats.get("injection_time_histogram") != dict(inj_hist) or stats.get("run_time_histogram") != dict(run_hist):
        fail(f"ingest_stats histograms {stats.get('injection_time_histogram')}/{stats.get('run_time_histogram')}"
             f" != re-derived {dict(inj_hist)}/{dict(run_hist)}")

    mseries = {s["id"]: s for s in manifest.get("series", [])}
    if set(mseries) != set(SERIES):
        fail(f"manifest series {sorted(mseries)}")
    report = {"kept_runs": kept, "excluded": excluded, "series": {},
              "injection_time_histogram": dict(sorted(inj_hist.items())),
              "run_time_histogram": dict(sorted(run_hist.items()))}
    for sid, s in per_series.items():
        ms = mseries[sid]
        for k in REQUIRED_SERIES:
            if k not in ms:
                fail(f"manifest series {sid} missing {k}")
        if ms["role"] != "primary" or ms["bit_width"] != 16 or ms["numeric_kind"] != "int":
            fail(f"manifest series {sid} role/width/kind")
        if ms["sample_count"] != s["n"] or ms["total_size_bytes"] != s["bytes"]:
            fail(f"manifest {sid} sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']}"
                 f" != realized {s['n']}/{s['bytes']}")
        mode_share = s["hist"].most_common(1)[0][1] / s["values"]
        distinct = len(s["hist"])
        if s["min"] == s["max"] or distinct < 256 or mode_share >= 0.8 or len(s["hashes"]) != s["n"] \
                or s["constant"] > s["n"] // 100:
            fail(f"{sid} degenerate: distinct={distinct} mode_share={mode_share:.3f} "
                 f"unique_samples={len(s['hashes'])}/{s['n']} constant={s['constant']}")
        report["series"][sid] = {"samples": s["n"], "values": s["values"], "bytes": s["bytes"],
                                 "min": s["min"], "max": s["max"], "distinct_values": distinct,
                                 "mode_share": round(mode_share, 4), "constant_samples": s["constant"]}
    print(json.dumps(report, sort_keys=True))
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
