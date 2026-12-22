#!/usr/bin/env python3
"""Independent verifier for physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16.

Re-decodes every pinned .vital file with its own reader (gzip.open plus
sequential packet reads, no code shared with vital_co2u16.py), re-applies the
documented policy and checks the emitted output:

  * device chosen by name from the devinfo packets (type 9): the single track
    named CO2 whose device label (name, else type name) is MedibusX; its
    trkinfo must read rectype 1, recfmt 6 (u16), 50 Hz, gain 120/4095,
    offset 0, unit mmHg;
  * that track's rec packets ordered by dt ascending, file order among equal
    dt; a packet whose sample bytes equal an already kept packet at the same
    dt is an exact re-emission and is skipped; gaps are not filled; held
    repeats are kept;
  * keep rule: >= 1,500 values, >= 20 distinct codes, >= 5% of codes >= 683
    (20 mmHg), most frequent code below 80% of the sample.

It then checks sample bytes, index rows (min/max from the stored u16 codes),
ingest stats drop counts, the absence of stray files, the median floor and
the manifest sample_count / total_size_bytes, and rejects constant or
degenerate output.
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16"
SERIES_ID = "co2_capnogram_code_u16"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rstr(p: bytes, o: int):
    n = int.from_bytes(p[o:o + 4], "little")
    return p[o + 4:o + 4 + n].decode("utf-8", "replace"), o + 4 + n


def read_co2(path: Path) -> array.array:
    dev_label: dict[int, str] = {}
    trk: dict[int, tuple] = {}
    pk: list[tuple[int, float, bytes]] = []
    with gzip.open(path, "rb") as g:
        if g.read(4) != b"VITA":
            fail(f"{path.name}: no VITA magic")
        _ver, hlen = struct.unpack("<IH", g.read(6))
        g.read(hlen)
        while True:
            h = g.read(5)
            if len(h) < 5:
                break
            typ, ln = struct.unpack("<BI", h)
            p = g.read(ln)
            if len(p) < ln:
                break
            if typ == 9:
                did = int.from_bytes(p[0:4], "little")
                tname, o = rstr(p, 4)
                name = ""
                if o + 4 <= len(p):
                    name, o = rstr(p, o)
                dev_label[did] = name or tname
            elif typ == 0:
                tid = int.from_bytes(p[0:2], "little")
                name, o = rstr(p, 4)
                unit, o = rstr(p, o)
                srate, gain, offset, _mt, did = struct.unpack("<fddBI", p[o + 12:o + 12 + 25])
                trk[tid] = (name, p[2], p[3], unit, srate, gain, offset, did)
            elif typ == 1:
                infolen = int.from_bytes(p[0:2], "little")
                tid = int.from_bytes(p[10:12], "little")
                (dt,) = struct.unpack("<d", p[2:10])
                o = 2 + infolen
                num = int.from_bytes(p[o:o + 4], "little")
                pk.append((tid, dt, p[o + 4:o + 4 + 2 * num], num))
    co2 = [t for t, v in trk.items() if v[0] == "CO2" and dev_label.get(v[7]) == "MedibusX"]
    if len(co2) != 1:
        fail(f"{path.name}: {len(co2)} MedibusX CO2 tracks")
    tid = co2[0]
    name, rectype, recfmt, unit, srate, gain, offset, _ = trk[tid]
    if (rectype, recfmt, unit, srate, offset) != (1, 6, "mmHg", 50.0, 0.0) or abs(gain - 120 / 4095) > 1e-12:
        fail(f"{path.name}: CO2 trkinfo {trk[tid]}")
    by_dt: dict[float, list[bytes]] = {}
    for t, dt, body, num in pk:
        if t != tid:
            continue
        if len(body) != 2 * num:
            fail(f"{path.name}: short CO2 packet")
        lst = by_dt.setdefault(dt, [])
        if body not in lst:
            lst.append(body)
    vals = array.array("H")
    for dt in sorted(by_dt):
        for body in by_dt[dt]:
            vals.frombytes(body)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def keep(vals: array.array) -> tuple[str, dict]:
    n = len(vals)
    cnt = Counter(vals)
    plateau = sum(c for v, c in cnt.items() if v >= 683)
    mode_share = max(cnt.values()) / n if n else 1.0
    st = {"n": n, "distinct": len(cnt), "plateau_share": plateau / n if n else 0.0, "mode_share": mode_share}
    if n < 1500:
        return "fewer_than_1500_values", st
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
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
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
        if src.stat().st_size != int(r["size_bytes"]):
            fail(f"{fn}: size mismatch")
        if hashlib.sha256(src.read_bytes()).hexdigest() != r["sha256"]:
            fail(f"{fn}: sha256 mismatch")
        vals = read_co2(src)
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
        v2 = array.array("H", vals)
        if sys.byteorder != "little":
            v2.byteswap()
        data = v2.tobytes()
        if (root / rel).read_bytes() != data:
            fail(f"{rel}: sample bytes differ from independent decode")
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": len(vals),
            "source_file": f"vital/{fn}", "case_id": r["case_id"],
            "segment_index": int(r["segment_index"]), "segments_in_case": int(r["segments_in_case"]),
            "sampling_rate_hz": 50.0,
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
        print(f"ok {fn}: n={len(vals)} distinct={st['distinct']} plateau={st['plateau_share']:.3f} mode={st['mode_share']:.3f}")

    if sorted(expected_paths) != sorted(by_path):
        fail(f"index rows {len(by_path)} != policy-kept {len(expected_paths)}")
    sdir = root / "samples" / DATASET_ID
    on_disk = sorted(str(p.relative_to(root)) for p in sdir.rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail("stray or missing files in the sample directory")
    if dict(drops) != stats.get("dropped") or stats.get("kept") != len(expected_paths):
        fail(f"ingest_stats drops {stats.get('dropped')} / kept {stats.get('kept')} != {dict(drops)} / {len(expected_paths)}")
    if len(expected_paths) < 20:
        fail(f"only {len(expected_paths)} samples")
    sizes = sorted(r["value_count"] for r in index)
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1,000 values")
    if total_vals < 10_000:
        fail("fewer than 10,000 primary values")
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
