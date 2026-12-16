#!/usr/bin/env python3
"""Independent re-derivation and checks of the COS FUVA rawtag TIME samples.

Does not import cos_rawtag.py: it has its own FITS card reader and decodes TIME with
struct.iter_unpack over whole rows (build.py uses byte-lane slicing).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "mast_hst_cos_fuv_rawtag_photon_time_f32"
SERIES_ID = "cos_fuva_rawtag_event_time_f32"
TICK = 0.032
END_SLACK = 1.0  # event clock may run a few ticks past nominal EXPTIME
INDEX_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count", "float_format")
WIDTH = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def header(buf: bytes, off: int) -> tuple[dict, int]:
    cards = {}
    i = off
    while True:
        if i + 80 > len(buf):
            fail(f"no END card in header at {off}")
        c = buf[i:i + 80].decode("ascii")
        i += 80
        if c.startswith("END") and c[3:].strip() == "":
            break
        if c[8:10] == "= ":
            v = c[10:].strip()
            if v.startswith("'"):
                v = v[1:v.index("'", 1)].strip()
            else:
                v = v.split("/")[0].strip()
            cards.setdefault(c[:8].strip(), v)
    return cards, -(-i // 2880) * 2880


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def ulp32(x: float) -> float:
    x = abs(x)
    return 2.0 ** -149 if x < 2.0 ** -126 else 2.0 ** (math.floor(math.log2(x)) - 23)


def rederive(raw: bytes, fn: str) -> tuple[list[float], float, dict]:
    prim, o = header(raw, 0)
    for k, v in (("TELESCOP", "HST"), ("INSTRUME", "COS"), ("DETECTOR", "FUV"), ("SEGMENT", "FUVA"),
                 ("OBSMODE", "TIME-TAG"), ("FILENAME", fn)):
        if prim.get(k) != v:
            fail(f"{fn}: primary {k}={prim.get(k)!r}")
    ev, d = header(raw, o)
    if ev.get("EXTNAME") != "EVENTS" or ev.get("XTENSION") != "BINTABLE" or ev.get("EXPFLAG") != "NORMAL":
        fail(f"{fn}: HDU1 not a NORMAL EVENTS BINTABLE")
    rowlen, nrows = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    toff = None
    pos = 0
    for i in range(1, int(ev["TFIELDS"]) + 1):
        m = re.match(r"(\d*)([A-Z])", ev[f"TFORM{i}"])
        if ev[f"TTYPE{i}"].upper() == "TIME":
            if (m.group(1) or "1") != "1" or m.group(2) != "E":
                fail(f"{fn}: TIME TFORM {ev[f'TFORM{i}']}")
            toff = pos
        pos += int(m.group(1) or 1) * WIDTH[m.group(2)]
    if toff is None or pos != rowlen:
        fail(f"{fn}: TIME column missing or row width mismatch")
    fmt = f">{toff}xf{rowlen - toff - 4}x" if toff else f">f{rowlen - 4}x"
    vals = [t[0] for t in struct.iter_unpack(fmt, raw[d:d + rowlen * nrows])]
    gti, _ = header(raw, d + -(-rowlen * nrows // 2880) * 2880)
    if gti.get("EXTNAME") != "GTI":
        fail(f"{fn}: HDU after EVENTS is {gti.get('EXTNAME')!r}, not GTI")
    return vals, float(ev["EXPTIME"]), ev


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data, recipe = Path(args.data_dir), Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series")
    ms = series[0]
    with open(recipe / "sources.tsv", newline="") as fh:
        sources = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}
    with open(data / "downloads" / DATASET_ID / "download_plan.tsv", newline="") as fh:
        plan = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}
    rows = [json.loads(line) for line in open(data / "index" / DATASET_ID / "samples.jsonl")]
    if len(rows) != len(sources) or len(rows) != ms["sample_count"]:
        fail(f"index rows {len(rows)}, sources {len(sources)}, manifest sample_count {ms['sample_count']}")
    on_disk = sorted(p.name for p in (data / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory content does not match the index")

    total = 0
    seen_src = set()
    sample_hashes = set()
    years, props, counts = Counter(), Counter(), []
    for r in rows:
        for k in INDEX_FIELDS:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["float_format"]) != (DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad index typing in {r['sample_path']}")
        fn = r["source_file"]
        if fn not in sources or fn in seen_src:
            fail(f"unknown or duplicate source {fn}")
        seen_src.add(fn)
        raw = (data / "downloads" / DATASET_ID / "rawtag" / fn).read_bytes()
        if hashlib.sha256(raw).hexdigest() != plan[fn]["sha256"] or len(raw) != int(sources[fn]["size_bytes"]):
            fail(f"{fn}: download no longer matches download_plan.tsv / sources.tsv")
        vals, exptime, _ev = rederive(raw, fn)
        sample = (data / r["sample_path"]).read_bytes()
        if sample != struct.pack(f"<{len(vals)}f", *vals):
            fail(f"{fn}: sample bytes differ from independent re-derivation")
        n = len(vals)
        if n != r["value_count"] or 4 * n != r["sample_size_bytes"] or n != int(sources[fn]["nevents"]):
            fail(f"{fn}: counts disagree (decoded {n})")
        if n < 100_000:
            fail(f"{fn}: only {n} events")
        prev = -1.0
        ticks = Counter()
        worst = 0.0
        for v in vals:
            if not math.isfinite(v) or v < prev:
                fail(f"{fn}: TIME non-finite or decreasing at {v}")
            prev = v
            ref = f32(round(v / TICK) * TICK)
            dev = abs(v - ref) / ulp32(ref or TICK)
            worst = max(worst, dev)
            ticks[v] += 1
        if worst > 2.0:
            fail(f"{fn}: TIME off the 32 ms lattice by {worst:.2f} ulp")
        if vals[0] < 0 or vals[-1] > exptime + END_SLACK:
            fail(f"{fn}: TIME range {vals[0]}..{vals[-1]} outside [0, EXPTIME {exptime} + {END_SLACK} s]")
        mode_share = ticks.most_common(1)[0][1] / n
        if len(ticks) < 500 or mode_share > 0.5:
            fail(f"{fn}: degenerate ({len(ticks)} distinct ticks, mode share {mode_share:.3f})")
        if r["min"] != vals[0] or r["max"] != vals[-1] or len(ticks) != r["distinct_ticks"]:
            fail(f"{fn}: index min/max/distinct_ticks disagree")
        h = hashlib.sha256(sample).hexdigest()
        if h in sample_hashes:
            fail(f"{fn}: duplicate sample stream")
        sample_hashes.add(h)
        total += len(sample)
        years[r["year"]] += 1
        props[r["proposal_id"]] += 1
        counts.append(n)
        print(f"ok {fn} events={n} ticks={len(ticks)} mode_share={mode_share:.4f} lattice_dev_ulp={worst:.2f}")
    if total != ms["total_size_bytes"]:
        fail(f"total bytes {total} != manifest total_size_bytes {ms['total_size_bytes']}")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if max(props.values()) != 1:
        fail("more than one exposure from a proposal")
    if len(years) < 15:
        fail(f"only {len(years)} distinct years")
    med = statistics.median(counts)
    print(f"verify ok samples={len(rows)} bytes={total} values={total // 4} median_events={med} "
          f"proposals={len(props)} years={min(years)}-{max(years)} ({len(years)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
