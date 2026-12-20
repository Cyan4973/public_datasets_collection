#!/usr/bin/env python3
"""Independent verification of the built EMU positron-count samples.

For every index row:
  * index fields, sample size = 96 * 2048 * 2 bytes, sha256, min/max recomputed
    from the stored uint16 bytes;
  * the source run (pinned in pins.tsv, present under downloads, SHA-256 equal
    to the one recorded at download time) is decoded again at chunk level with
    this script's own chunk placement and int32 -> uint16 narrowing, and must
    be byte-identical to the sample; beamline, single period, spectrum_index
    1..96 and the 0, 16, ..., 32768 ns bin-edge axis are re-checked with this
    script's own float parsing;
  * physics: the detector-summed histogram must peak in the first 64 bins
    (1 us) and fall by about e over one muon lifetime (137 bins of 16 ns):
    sum(next 137 bins) / sum(first 137 bins after the peak) in [0.28, 0.46];
  * width honesty and non-degeneracy: max >= 1024, >= 200 distinct values,
    zero fraction < 0.80, at least 48 of 96 detectors with counts.
Collection-level: <= 2 runs per investigation, distinct runs, kept runs of one
investigation >= 3 run numbers apart, every present-but-unused downloaded
candidate is explained by the selection rule, >= 100 samples, and manifest
sample_count / total_size_bytes equal to the realized output.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import isis_h5  # noqa: E402

DATASET_ID = "isis_emu_musr_positron_histogram_counts_u16"
SERIES_ID = "positron_counts_u16"
N_DET, N_BIN = 96, 2048
TAU = 137
MIN_SAMPLES = 100
DET = "/raw_data_1/detector_1"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def key_of(rb: str, visit: str) -> str:
    return f"{rb}_{re.sub(r'[^A-Za-z0-9]', '', visit)}"


def decode_counts(h5: isis_h5.H5File) -> bytes:
    """Re-decode detector_1/counts chunk by chunk with our own placement and
    return little-endian uint16 bytes (spectrum-major), or fail."""
    path = f"{DET}/counts"
    info = h5.info(path)
    dims = info["dims"]
    dt = info["dtype"]
    if dims != [1, N_DET, N_BIN] or dt["class"] != 0 or dt["size"] != 4:
        fail(f"counts dims/dtype {dims} {dt}")
    fmt = (">" if dt["big_endian"] else "<") + ("i" if dt["signed"] else "I")
    out = array.array("i", [-1]) * (N_DET * N_BIN)
    filled = 0
    for offs, cshape, data in h5.iter_chunks(path, info):
        vals = struct.unpack(f"{fmt[0]}{len(data) // 4}{fmt[1]}", data)
        c0, c1, c2 = cshape
        for i in range(c0):
            if offs[0] + i >= 1:
                continue
            for j in range(c1):
                s = offs[1] + j
                if s >= N_DET:
                    continue
                t0 = offs[2]
                n = min(c2, N_BIN - t0)
                src = (i * c1 + j) * c2
                out[s * N_BIN + t0:s * N_BIN + t0 + n] = array.array("i", vals[src:src + n])
                filled += n
    if filled != N_DET * N_BIN:
        fail(f"chunks filled {filled} of {N_DET * N_BIN} values")
    lo, hi = min(out), max(out)
    if lo < 0 or hi > 65535:
        fail(f"source counts [{lo},{hi}] outside uint16")
    u = array.array("H", out)
    if sys.byteorder != "little":
        u.byteswap()
    return u.tobytes()


def floats(h5: isis_h5.H5File, path: str) -> list[float]:
    info, raw = h5.read_raw(path)
    dt = info["dtype"]
    if dt["class"] != 1:
        fail(f"{path} is not float")
    c = {4: "f", 8: "d"}[dt["size"]]
    return list(struct.unpack(f"{'>' if dt['big_endian'] else '<'}{len(raw) // dt['size']}{c}", raw))


def check_layout(h5: isis_h5.H5File) -> str:
    _, bl = h5.read_raw("/raw_data_1/beamline")
    if bl.split(b"\0")[0].strip() != b"EMU":
        fail(f"beamline {bl[:20]!r}")
    if h5.read_ints(f"{DET}/spectrum_index") != list(range(1, N_DET + 1)):
        fail("spectrum_index")
    if h5.exists("/raw_data_1/periods/number") and h5.read_ints("/raw_data_1/periods/number") != [1]:
        fail("multi-period run")
    for name, scale in (("time_of_flight", None), ("raw_time", None)):
        p = f"{DET}/{name}"
        if h5.exists(p):
            e = floats(h5, p)
            if len(e) != N_BIN + 1:
                fail(f"{name}: {len(e)} edges")
            sc = 1.0 if e[-1] > 1000 else 1000.0
            worst = max(abs(v * sc - 16.0 * k) for k, v in enumerate(e))
            if worst > 0.05:
                fail(f"{name}: off the 16 ns lattice by {worst} ns")
            return name
    fail("no bin-edge axis")
    return ""


def physics(u: array.array) -> tuple[int, float, int]:
    tot = [sum(u[t::N_BIN]) for t in range(N_BIN)]
    pk = tot.index(max(tot))
    a = sum(tot[pk:pk + TAU])
    b = sum(tot[pk + TAU:pk + 2 * TAU])
    live = sum(1 for s in range(N_DET) if any(u[s * N_BIN:(s + 1) * N_BIN]))
    return pk, (b / a if a else 0.0), live


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    man = tomllib.loads(a.manifest.read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series")
    ser = ser[0]
    dl = root / "downloads" / DATASET_ID
    pins = list(csv.DictReader(open(HERE / "pins.tsv", newline=""), delimiter="\t"))
    pin_by_name = {p["name"]: p for p in pins}
    by_inv: dict[str, list[dict]] = collections.defaultdict(list)
    for p in pins:
        by_inv[key_of(p["investigation"], p["visit"])].append(p)
    rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    if len(rows) < MIN_SAMPLES:
        fail(f"only {len(rows)} samples")
    total = 0
    kept: dict[str, list[dict]] = collections.defaultdict(list)
    seen_runs = set()
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                     ("value_count", N_DET * N_BIN), ("sample_size_bytes", N_DET * N_BIN * 2)):
            if r.get(k) != v:
                fail(f"{r.get('sample_path')}: {k}={r.get(k)!r} != {v!r}")
        sp = root / r["sample_path"]
        data = sp.read_bytes()
        if len(data) != r["sample_size_bytes"]:
            fail(f"{sp}: size {len(data)}")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            fail(f"{sp}: sha256")
        u = array.array("H")
        u.frombytes(data)
        if sys.byteorder != "little":
            u.byteswap()
        if min(u) != r["min"] or max(u) != r["max"]:
            fail(f"{sp}: min/max {min(u)},{max(u)} != index {r['min']},{r['max']}")
        if max(u) < 1024:
            fail(f"{sp}: max {max(u)} < 1024")
        if len(set(u)) < 200:
            fail(f"{sp}: only {len(set(u))} distinct values")
        zf = u.count(0) / len(u)
        if zf >= 0.80:
            fail(f"{sp}: zero fraction {zf:.3f}")
        pk, ratio, live = physics(u)
        if pk >= 64 or not (0.28 <= ratio <= 0.46):
            fail(f"{sp}: no muon-decay profile (peak bin {pk}, ratio {ratio:.3f})")
        if live < N_DET // 2:
            fail(f"{sp}: only {live} live detectors")
        name = r["source_run"]
        p = pin_by_name.get(name)
        if p is None or int(p["datafile_id"]) != r["icat_datafile_id"] or p["doi"] != r["doi"] \
                or int(p["rank"]) != r["pin_rank"] or p["investigation"] != r["investigation"]:
            fail(f"{name}: not matching its pin")
        src = dl / "runs" / name
        buf = src.read_bytes()
        if len(buf) != int(p["size_bytes"]):
            fail(f"{name}: size {len(buf)} != pinned {p['size_bytes']}")
        okf = dl / "ok" / f"{name}.ok"
        if not okf.exists() or okf.read_text().split()[1] != hashlib.sha256(buf).hexdigest():
            fail(f"{name}: sha256 differs from the download-time record")
        h5 = isis_h5.H5File(buf)
        axis = check_layout(h5)
        if axis != r["time_axis"]:
            fail(f"{name}: time axis {axis} != index {r['time_axis']}")
        if decode_counts(h5) != data:
            fail(f"{name}: re-decoded counts differ from {sp.name}")
        if name in seen_runs:
            fail(f"duplicate run {name}")
        seen_runs.add(name)
        kept[key_of(r["investigation"], r["visit"])].append(p)
        total += len(data)
    # selection rule
    present = {f.name for f in (dl / "runs").iterdir() if f.name.endswith(".nxs_v2")}
    for key, ks in kept.items():
        if len(ks) > 2:
            fail(f"{key}: {len(ks)} runs")
        runs = sorted(int(k["run"]) for k in ks)
        if len(runs) == 2 and runs[1] - runs[0] < 3:
            fail(f"{key}: kept runs {runs} closer than 3")
    for key, cands in by_inv.items():
        cands = sorted(cands, key=lambda c: int(c["rank"]))
        ks = kept.get(key, [])
        kept_names = {k["name"] for k in ks}
        last_rank = max((int(k["rank"]) for k in ks), default=-1) if len(ks) == 2 else 10 ** 9
        for c in cands:
            if c["name"] in kept_names or c["name"] not in present or int(c["rank"]) > last_rank:
                continue
            if any(abs(int(c["run"]) - int(k["run"])) < 3 and int(k["rank"]) < int(c["rank"]) for k in ks):
                continue
            fail(f"{key}: downloaded candidate {c['name']} (rank {c['rank']}) unexplained by the selection rule")
    if ser["sample_count"] != len(rows):
        fail(f"manifest sample_count {ser['sample_count']} != {len(rows)}")
    if ser["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {ser['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    n2 = sum(1 for v in kept.values() if len(v) == 2)
    print(f"verify OK: {len(rows)} samples, {total} bytes, {len(kept)} investigations ({n2} with 2 runs), "
          f"all re-decoded byte-identical")


if __name__ == "__main__":
    main()
