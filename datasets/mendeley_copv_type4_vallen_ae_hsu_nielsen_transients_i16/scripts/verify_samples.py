#!/usr/bin/env python3
"""Independent verification of the COPV AE hit samples.

Re-derives everything from local files: re-inflates the pinned .tradb members
from the downloaded zip span (SHA-256 against members.tsv), checks the
extracted copies are identical, reads every hit through the database's own
view_tr_data (which joins TR_mV from tr_params, a different query path than
build), FLAC-decodes the BLOB again and requires the sample file to be
byte-identical. Also checks index fields, file inventory, manifest counts and
rejects constant or degenerate hits / series.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sqlite3
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flacfull  # noqa: E402

DATASET_ID = "mendeley_copv_type4_vallen_ae_hsu_nielsen_transients_i16"
SERIES_ID = "ae_hit_voltage_adc_i16"
SPAN_FIRST = 109693621
SPAN_NAME = "ndwr9vb53p-2_bytes_109693621-160972159.bin"
TR_MV = 0.003044528653845191
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def members() -> list[dict]:
    lines = (HERE.parent / "members.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:]]


def reinflate(span: bytes, m: dict) -> bytes:
    off = int(m["local_header_offset"]) - SPAN_FIRST
    nlen, elen = struct.unpack_from("<HH", span, off + 26)
    start = off + 30 + nlen + elen
    raw = zlib.decompress(span[start:start + int(m["compressed_size"])], -15)
    if zlib.crc32(raw) != int(m["crc32"], 16) or hashlib.sha256(raw).hexdigest() != m["sha256"]:
        fail(f"{m['area']}: re-inflated member does not match pin")
    return raw


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    mf = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    prim = [s for s in mf["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series ae_hit_voltage_adc_i16")
    ser = prim[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("int", 16, "little"):
        fail("manifest numeric type mismatch")

    span = (root / "downloads" / DATASET_ID / SPAN_NAME).read_bytes()
    ext = root / "extracted" / DATASET_ID / "tradb"
    mem = sorted(members(), key=lambda m: m["area"])
    if len(mem) != 40:
        fail("members.tsv must list 40 areas")
    for m in mem:
        raw = reinflate(span, m)
        if (ext / f"{m['area']}.tradb").read_bytes() != raw:
            fail(f"{m['area']}: extracted .tradb differs from re-inflated member")
    del span

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {}
    for r in rows:
        if not REQUIRED <= r.keys():
            fail(f"index row missing fields: {sorted(REQUIRED - r.keys())}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "int", 16, "little", 2, 4096, 8192):
            fail(f"index row fields wrong: {r['sample_path']}")
        if "float_format" in r:
            fail("float_format must not appear on an int series")
        key = (r["area"], r["trai"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r

    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(root)) for p in series_dir.rglob("*") if p.is_file()}
    if on_disk != {r["sample_path"] for r in rows}:
        fail(f"sample files on disk ({len(on_disk)}) differ from index rows ({len(rows)})")

    n = 0
    total_bytes = 0
    gmin, gmax = 32767, -32768
    hist = collections.Counter()
    chans = {}
    rail_hits = 0
    areas_seen = set()
    for m in mem:
        area = m["area"]
        con = sqlite3.connect(f"file:{ext / (area + '.tradb')}?mode=ro&immutable=1", uri=True)
        hits = con.execute("select SetID, TRAI, Chan, Pretrigger, SampleRate, Samples, DataFormat, TR_mV, Data, Time"
                           " from view_tr_data order by TRAI").fetchall()
        con.close()
        if len(hits) != int(m["tr_rows"]):
            fail(f"{area}: {len(hits)} hits, expected {m['tr_rows']}")
        for set_id, trai, chan, pre, rate, ns, fmt, trmv, data, t in hits:
            if (pre, rate, ns, fmt) != (500, 2_000_000, 4096, 2) or trmv != TR_MV:
                fail(f"{area} TRAI {trai}: acquisition parameters differ")
            r = by_key.get((area, trai))
            if r is None:
                fail(f"{area} TRAI {trai}: no index row")
            if (r["set_id"], r["chan"], r["pretrigger_samples"], r["sample_rate_hz"]) != (set_id, chan, pre, rate) \
                    or abs(r["time_s"] - t) > 1e-9:
                fail(f"{area} TRAI {trai}: auxiliary metadata mismatch")
            try:
                info, _c, _o, _st, pcm = flacfull.decode(data, want_pcm=True)
            except flacfull.DecodeError as exc:
                fail(f"{area} TRAI {trai}: decode error {exc}")
            if len(pcm) != 4096 or info["total_samples"] != 4096:
                fail(f"{area} TRAI {trai}: sample count")
            if sys.byteorder != "little":
                pcm.byteswap()
            blob = pcm.tobytes()
            disk = (root / r["sample_path"]).read_bytes()
            if disk != blob:
                fail(f"{r['sample_path']}: bytes differ from re-decoded BLOB")
            if hashlib.sha256(disk).hexdigest() != r["sha256"]:
                fail(f"{r['sample_path']}: sha256 mismatch")
            v = array("h")
            v.frombytes(disk)
            if sys.byteorder != "little":
                v.byteswap()
            vmin, vmax = min(v), max(v)
            if (vmin, vmax) != (r["min"], r["max"]):
                fail(f"{r['sample_path']}: index min/max wrong")
            if vmin == vmax or len(set(v)) < 8:
                fail(f"{r['sample_path']}: constant/degenerate hit")
            if v.count(32767) + v.count(-32768) != r["rail_values"]:
                fail(f"{r['sample_path']}: rail_values wrong")
            rail_hits += bool(r["rail_values"])
            hist.update(v)
            gmin, gmax = min(gmin, vmin), max(gmax, vmax)
            chans[chan] = chans.get(chan, 0) + 1
            total_bytes += len(disk)
            n += 1
        areas_seen.add(area)
    if n != len(rows):
        fail(f"verified {n} hits but index has {len(rows)} rows")
    if n != ser["sample_count"] or total_bytes != ser["total_size_bytes"]:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {n}/{total_bytes}")
    top = max(hist.values()) / (total_bytes // 2)
    if len(areas_seen) != 40 or set(chans) != {2, 4, 5, 6} or len(hist) < 1000 or top >= 0.8:
        fail(f"series degenerate: areas={len(areas_seen)} chans={sorted(chans)} distinct={len(hist)} top={top:.3f}")
    print(json.dumps({"verified_samples": n, "total_size_bytes": total_bytes, "values": total_bytes // 2,
                      "min": gmin, "max": gmax, "distinct_values": len(hist), "most_common_fraction": round(top, 4),
                      "hits_touching_adc_rail": rail_hits, "chan_counts": {str(k): chans[k] for k in sorted(chans)}},
                     sort_keys=True))
    print("verify ok")


if __name__ == "__main__":
    main()
