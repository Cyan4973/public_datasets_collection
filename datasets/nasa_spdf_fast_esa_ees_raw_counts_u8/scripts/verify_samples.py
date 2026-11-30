#!/usr/bin/env python3
"""Independent verifier for nasa_spdf_fast_esa_ees_raw_counts_u8.

It does not import cdfrange.py or fast_ees.py. It walks each pinned CDF with
its own minimal parser (GDR -> zVDR chain by name, recursive VXR traversal,
gzip.decompress of CVVRs or plain VVRs), re-applies the sweep policy
(valid == 1, mode_ind == 2, nbins == 32, nenergy == 96, no FILLVAL 255 in the
32 x 96 block, rows 32-63 all zero), the per-file skip rules (< 1,000 kept
values, zero fraction >= 0.90), then byte-compares every sample and every
index field. It rejects constant, short, partial-sweep, fill-carrying,
zero-dominated, low-diversity and duplicate samples, and checks the manifest
totals. It also re-reads the per-record 'time_delta' (CDF_DOUBLE) and recomputes
the kept-sweep counts with accumulation < 1.5 s and >= 1.5 s.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "nasa_spdf_fast_esa_ees_raw_counts_u8"
SERIES_ID = "fast_eesa_survey_mode2_count_codes_u8"
SOURCES_SHA256 = "0d5da077dc7d63a305aa11dbeaf439d69f68f05a27e1d3dded6a745e37474bc9"
ROWS, COLS, KEEP_ROWS = 64, 96, 32
REC = ROWS * COLS
BLOCK = KEEP_ROWS * COLS
FILL = 255
MIN_VALUES = 1000
MAX_ZERO = 0.90
MIN_DISTINCT = 8
YEARS = {"2003", "2004", "2005", "2006"}


class Mini:
    """Minimal independent CDF v3 zVariable reader (whole file in memory)."""

    def __init__(self, b: bytes):
        self.b = b
        if b[:8] != bytes.fromhex("cdf30001 0000ffff".replace(" ", "")):
            raise ValueError("not an uncompressed CDF v3 file")
        gdr = struct.unpack_from(">q", b, 8 + 12)[0]
        enc, flags = struct.unpack_from(">ii", b, 8 + 12 + 8 + 8)
        if enc != 6 or not (flags & 1):
            raise ValueError(f"encoding {enc} / flags {flags}: need IBMPC row-major")
        if struct.unpack_from(">i", b, gdr + 8)[0] != 2:
            raise ValueError("GDR record type mismatch")
        self.zhead = struct.unpack_from(">q", b, gdr + 12 + 8)[0]

    def zvar(self, name: str) -> dict:
        off, seen = self.zhead, set()
        while off and off not in seen:
            seen.add(off)
            b = self.b
            if struct.unpack_from(">i", b, off + 8)[0] != 8:
                raise ValueError("zVDR type mismatch")
            nxt, dtype, maxrec, vxr = struct.unpack_from(">qiiq", b, off + 12)
            flags = struct.unpack_from(">i", b, off + 12 + 8 + 4 + 4 + 8 + 8)[0]
            nm = b[off + 84:off + 84 + 256].split(b"\0", 1)[0].decode()
            if nm == name:
                nd = struct.unpack_from(">i", b, off + 340)[0]
                dims = list(struct.unpack_from(f">{nd}i", b, off + 344))
                return {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "gzip": bool(flags & 4), "dims": dims}
            off = nxt
        raise ValueError(f"zVariable {name} not found")

    def read(self, name: str, rec_bytes: int) -> bytes:
        v = self.zvar(name)
        leaves = []

        def walk(off: int, depth: int) -> None:
            if depth > 16:
                raise ValueError("VXR depth")
            while off:
                b = self.b
                if struct.unpack_from(">i", b, off + 8)[0] != 6:
                    raise ValueError("expected VXR")
                nxt, n, used = struct.unpack_from(">qii", b, off + 12)
                base = off + 12 + 16
                for k in range(used):
                    first = struct.unpack_from(">i", b, base + 4 * k)[0]
                    last = struct.unpack_from(">i", b, base + 4 * n + 4 * k)[0]
                    child = struct.unpack_from(">q", b, base + 8 * n + 8 * k)[0]
                    rs, rt = struct.unpack_from(">qi", b, child)
                    if rt == 6:
                        walk(child, depth + 1)
                    elif rt == 7:
                        leaves.append((first, last, b[child + 12:child + 12 + (last - first + 1) * rec_bytes]))
                    elif rt == 13:
                        csize = struct.unpack_from(">q", b, child + 16)[0]
                        leaves.append((first, last, gzip.decompress(b[child + 24:child + 24 + csize])))
                    else:
                        raise ValueError(f"leaf type {rt}")
                off = nxt

        walk(v["vxr"], 0)
        leaves.sort(key=lambda x: x[0])
        out, expect = bytearray(), 0
        for first, last, payload in leaves:
            if first != expect or len(payload) != (last - first + 1) * rec_bytes:
                raise ValueError(f"{name}: leaf coverage/size mismatch at {first}")
            out += payload
            expect = last + 1
        n = v["maxrec"] + 1
        if expect < n:
            raise ValueError(f"{name}: leaves cover {expect} < {n} records")
        return bytes(out[:n * rec_bytes])


def derive(path: Path) -> tuple[bytes, dict]:
    m = Mini(path.read_bytes())
    dv = m.zvar("data")
    if dv["dtype"] != 11 or dv["dims"] != [ROWS, COLS]:
        raise ValueError(f"{path.name}: data not CDF_UINT1 [64,96]")
    n = dv["maxrec"] + 1
    data = m.read("data", REC)
    nb, ne, mo = m.read("nbins", 1), m.read("nenergy", 1), m.read("mode_ind", 1)
    va = struct.unpack(f"<{n}h", m.read("valid", 2))
    dq = m.read("data_quality", 1)
    tv = m.zvar("time_delta")
    if tv["dtype"] != 45 or tv["dims"] != [] or tv["maxrec"] != dv["maxrec"]:
        raise ValueError(f"{path.name}: time_delta not a CDF_DOUBLE scalar with data's MaxRec")
    td = struct.unpack(f"<{n}d", m.read("time_delta", 8))
    out = bytearray()
    st = {"source_records": n, "kept_sweeps": 0, "dropped_invalid": 0, "dropped_other_mode": 0,
          "dropped_fill": 0, "kept_data_quality_nonzero": 0,
          "kept_sweeps_dt_lt_1p5s": 0, "kept_sweeps_dt_ge_1p5s": 0}
    for r in range(n):
        if va[r] != 1:
            st["dropped_invalid"] += 1
            continue
        if (mo[r], nb[r], ne[r]) != (2, 32, 96):
            st["dropped_other_mode"] += 1
            continue
        rec = data[r * REC:(r + 1) * REC]
        if any(rec[BLOCK:]):
            raise ValueError(f"{path.name}: record {r} has values outside the 32 angle rows")
        blk = rec[:BLOCK]
        if FILL in blk:
            st["dropped_fill"] += 1
            continue
        st["kept_data_quality_nonzero"] += dq[r] != 0
        st["kept_sweeps_dt_lt_1p5s" if td[r] < 1.5 else "kept_sweeps_dt_ge_1p5s"] += 1
        out += blk
        st["kept_sweeps"] += 1
    return bytes(out), st


def main() -> int:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    raw = (recipe / "sources.tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        raise SystemExit("sources.tsv checksum mismatch")
    srcs = [ln.split("\t") for ln in raw.decode().splitlines()[1:]]
    index = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    skipped_files = {s["file"] for s in stats["skipped"]}
    hashes, seen_paths, years = set(), set(), set()
    total_vals = total_bytes = dt_short = dt_long = 0
    for start, orbit, key, *_ in srcs:
        name = key.rsplit("/", 1)[1]
        sample, st = derive(root / "downloads" / DATASET_ID / "cdf" / name)
        hist = [sample.count(bytes([v])) for v in range(256)]
        zf = round(hist[0] / len(sample), 6) if sample else 1.0
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{start[:4]}/fa_esa_l2_ees_{start}_{orbit}_mode2_counts.bin"
        if len(sample) < MIN_VALUES or zf >= MAX_ZERO:
            if name not in skipped_files or rel in by_path:
                raise SystemExit(f"{name}: should be skipped (values {len(sample)}, zero fraction {zf})")
            print(f"skip ok {name}: values={len(sample)} zero_fraction={zf}")
            continue
        if name in skipped_files or rel not in by_path:
            raise SystemExit(f"{name}: expected sample {rel} missing from index")
        row = by_path[rel]
        got = (root / rel).read_bytes()
        if got != sample:
            raise SystemExit(f"{rel}: bytes differ from independent re-derivation")
        if len(got) % BLOCK:
            raise SystemExit(f"{rel}: partial sweep")
        distinct = sum(1 for h in hist if h)
        if distinct < MIN_DISTINCT or hist[FILL]:
            raise SystemExit(f"{rel}: degenerate (distinct {distinct}, fill {hist[FILL]})")
        nzv = [v for v in range(256) if hist[v]]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(got),
                "value_count": len(got), "sample_shape": [len(got) // BLOCK, KEEP_ROWS, COLS],
                "start": start, "orbit": int(orbit), "source_key": key, "source_variable": "data",
                "zero_fraction": zf, "distinct_values": distinct, "min": nzv[0], "max": nzv[-1],
                "sha256": hashlib.sha256(got).hexdigest(), **st}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index field {k} = {row.get(k)!r}, expected {v!r}")
        if row["kept_sweeps_dt_lt_1p5s"] + row["kept_sweeps_dt_ge_1p5s"] != row["kept_sweeps"]:
            raise SystemExit(f"{rel}: short + long accumulation sweeps != kept_sweeps")
        dt_short += st["kept_sweeps_dt_lt_1p5s"]
        dt_long += st["kept_sweeps_dt_ge_1p5s"]
        if row["sha256"] in hashes:
            raise SystemExit(f"{rel}: duplicate sample")
        hashes.add(row["sha256"])
        seen_paths.add(rel)
        years.add(start[:4])
        total_vals += len(got)
        total_bytes += len(got)
        print(f"ok {rel}: sweeps={st['kept_sweeps']} zero_fraction={zf} distinct={distinct} max={nzv[-1]}")
    if seen_paths != set(by_path):
        raise SystemExit(f"index has unexpected rows: {sorted(set(by_path) - seen_paths)[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*.bin")}
    if on_disk != seen_paths:
        raise SystemExit(f"sample files on disk differ from index ({len(on_disk)} vs {len(seen_paths)})")
    if years != YEARS:
        raise SystemExit(f"years present {sorted(years)} != {sorted(YEARS)}")
    tot = stats["totals"]
    if (tot.get("kept_sweeps_dt_lt_1p5s"), tot.get("kept_sweeps_dt_ge_1p5s")) != (dt_short, dt_long):
        raise SystemExit(f"ingest_stats accumulation totals {tot.get('kept_sweeps_dt_lt_1p5s')}/"
                         f"{tot.get('kept_sweeps_dt_ge_1p5s')} != recomputed {dt_short}/{dt_long}")
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if (ser["sample_count"], ser["total_size_bytes"]) != (len(seen_paths), total_bytes):
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']}"
                         f" != realized {len(seen_paths)}/{total_bytes}")
    print(f"verify ok: {len(seen_paths)} samples, {total_vals} values, {total_bytes} bytes, "
          f"years {sorted(years)}, kept sweeps by accumulation <1.5 s / >=1.5 s: {dt_short} / {dt_long}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
