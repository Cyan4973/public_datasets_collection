#!/usr/bin/env python3
"""Independent verifier for physionet_bcn_sicu_intellivue_capnogram_co2_f32.

Re-decodes every pinned .vital file with its own reader (gzip.open with
sequential packet reads, no code shared with vital_co2.py), re-applies the
documented policy and checks the emitted output:

  * only rec packets of the file's single CO2 track (rectype 1, recfmt 1,
    62.5 Hz, gain 1, offset 0, unit mmHg, tid as pinned in sources.tsv);
  * packets ordered by dt ascending, file order among equal dt; a packet
    whose sample bytes equal an already kept packet at the same dt is an
    exact re-emission and is skipped; nothing is gap-filled or resampled;
  * a trailing incomplete packet is ignored;
  * keep rule: no non-finite values, >= 112,500 values (30 min), >= 20
    distinct values, >= 5% of values >= 20 mmHg, and the most frequent value
    below 80% of the sample.

It then checks sample bytes, index rows (incl. min/max from the stored
float32), ingest stats drop counts, the absence of stray files and the
manifest sample_count / total_size_bytes, and rejects constant or degenerate
output.
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_bcn_sicu_intellivue_capnogram_co2_f32"
SERIES_ID = "co2_capnogram_mmhg_f32"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def read_vital_co2(path: Path, pinned_tid: int) -> tuple[array.array, int]:
    by_dt: dict[float, list[bytes]] = {}
    co2 = None
    tail = 0
    with gzip.open(path, "rb") as g:
        if g.read(4) != b"VITA":
            fail(f"{path.name}: no VITA magic")
        _ver, hlen = struct.unpack("<IH", g.read(6))
        if len(g.read(hlen)) != hlen:
            fail(f"{path.name}: short header")
        while True:
            h = g.read(5)
            if len(h) < 5:
                tail = len(h)
                break
            typ, ln = struct.unpack("<BI", h)
            p = g.read(ln)
            if len(p) < ln:
                tail = 5 + len(p)
                break
            if typ == 0:
                tid, rectype, recfmt = p[0] | (p[1] << 8), p[2], p[3]
                nlen = int.from_bytes(p[4:8], "little")
                name = p[8:8 + nlen].decode("utf-8", "replace")
                if name != "CO2":
                    continue
                o = 8 + nlen
                ulen = int.from_bytes(p[o:o + 4], "little")
                unit = p[o + 4:o + 4 + ulen].decode("utf-8", "replace")
                o += 4 + ulen + 12  # skip mindisp, maxdisp, color
                srate, gain, offset = struct.unpack("<fdd", p[o:o + 20])
                info = (tid, rectype, recfmt, unit, srate, gain, offset)
                if info != (pinned_tid, 1, 1, "mmHg", 62.5, 1.0, 0.0):
                    fail(f"{path.name}: CO2 track info {info}")
                if co2 is not None and co2 != info:
                    fail(f"{path.name}: conflicting CO2 track info")
                co2 = info
            elif typ == 1:
                if co2 is None:
                    continue
                infolen = p[0] | (p[1] << 8)
                tid = p[10] | (p[11] << 8)
                if tid != pinned_tid:
                    continue
                (dt,) = struct.unpack("<d", p[2:10])
                o = 2 + infolen
                num = int.from_bytes(p[o:o + 4], "little")
                body = p[o + 4:o + 4 + 4 * num]
                if len(body) != 4 * num:
                    fail(f"{path.name}: short CO2 packet")
                lst = by_dt.setdefault(dt, [])
                if body not in lst:
                    lst.append(body)
    if co2 is None:
        fail(f"{path.name}: no CO2 track")
    vals = array.array("f")
    for dt in sorted(by_dt):
        for body in by_dt[dt]:
            vals.frombytes(body)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals, tail


def keep(vals: array.array) -> tuple[str, dict]:
    n = len(vals)
    cnt = Counter(vals)
    nonfinite = sum(c for v, c in cnt.items() if not math.isfinite(v))
    plateau = sum(c for v, c in cnt.items() if v >= 20.0)
    mode_share = max(cnt.values()) / n if n else 1.0
    st = {"n": n, "distinct": len(cnt), "plateau_share": plateau / n if n else 0.0, "mode_share": mode_share}
    if nonfinite:
        return "nonfinite_values", st
    if n < 112_500:
        return "shorter_than_30min", st
    if len(cnt) < 20:
        return "fewer_than_20_distinct", st
    if plateau < 0.05 * n:
        return "no_plateau_above_20mmHg", st
    if mode_share >= 0.80:
        return "mode_fills_80pct", st
    return "keep", st


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    lines = Path(a.sources).read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())

    expected_paths = []
    drops = Counter()
    total_vals = total_bytes = 0
    for r in rows:
        fn = r["filename"]
        src = Path(a.download_dir) / fn
        raw_size = src.stat().st_size
        if raw_size != int(r["size_bytes"]):
            fail(f"{fn}: size {raw_size} != pinned")
        h = hashlib.sha256()
        with open(src, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != r["sha256"]:
            fail(f"{fn}: sha256 mismatch")
        vals, tail = read_vital_co2(src, int(r["co2_tid"]))
        reason, st = keep(vals)
        if reason != "keep":
            drops[reason] += 1
            print(f"dropped {fn}: {reason} {st}")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fn[:-6]}_co2.bin"
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"{fn}: kept by policy but missing from index")
        data = vals.tobytes() if sys.byteorder == "little" else None
        if data is None:
            v2 = array.array("f", vals); v2.byteswap(); data = v2.tobytes()
        disk = (root / rel).read_bytes()
        if disk != data:
            fail(f"{rel}: sample bytes differ from independent decode")
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(vals),
            "source_file": f"vitals/{fn}", "co2_tid": int(r["co2_tid"]),
            "min": min(vals), "max": max(vals), "distinct_values": st["distinct"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        if not (st["distinct"] >= 20 and max(vals) > min(vals)):
            fail(f"{rel}: degenerate")
        total_vals += len(vals)
        total_bytes += len(data)
        print(f"ok {fn}: n={len(vals)} distinct={st['distinct']} plateau={st['plateau_share']:.3f} mode={st['mode_share']:.3f} tail={tail}")

    if sorted(expected_paths) != sorted(by_path):
        fail(f"index rows {len(by_path)} != policy-kept {len(expected_paths)}")
    on_disk = sorted(f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(expected_paths):
        fail("stray or missing files in the sample directory")
    if dict(drops) != stats.get("dropped") or stats.get("kept") != len(expected_paths):
        fail(f"ingest_stats drops {stats.get('dropped')} / kept {stats.get('kept')} != {dict(drops)} / {len(expected_paths)}")
    if len(expected_paths) < 20:
        fail(f"only {len(expected_paths)} samples")
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2]
    if median < 1000:
        fail("median sample below 1,000 values")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(expected_paths) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {len(expected_paths)}/{total_bytes}")
    print(f"verify ok: {len(expected_paths)} samples, {total_vals} values, {total_bytes} bytes, drops={dict(drops)}")


if __name__ == "__main__":
    main()
