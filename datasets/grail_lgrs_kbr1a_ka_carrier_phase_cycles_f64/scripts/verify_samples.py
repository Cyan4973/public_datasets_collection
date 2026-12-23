#!/usr/bin/env python3
"""Independent re-derivation and checks of the KBR1A Ka-phase samples.

Does not import the build parser: it locates records with its own reader
(header length from NUMBER OF HEADER RECORDS, flags decoded as a 16-bit
integer mask, phase position computed from the mask) and compares the
re-derived little-endian float64 bytes with every stored sample.
"""
import argparse
import hashlib
import json
import math
import os
import struct
import tomllib

DATASET_ID = "grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64"
SERIES_ID = "kbr1a_ka_phase_cycles_f64"
KEEP_MASKS = {1 << 13, (1 << 13) | (1 << 15)}
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def load_sources(path):
    with open(path, encoding="ascii") as fh:
        lines = fh.read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def rederive(path, spacecraft):
    with open(path, "rb") as fh:
        text = fh.read().decode("ascii")
    lines = text.split("\r\n")
    assert lines[-1] == "", "missing final CRLF"
    lines.pop()
    nhead = None
    for ln in lines[:64]:
        if ln.startswith("NUMBER OF HEADER RECORDS"):
            nhead = int(ln.split(":")[1])
    assert nhead is not None and lines[nhead] == "END OF HEADER", "header terminator"
    ndata = int(next(ln for ln in lines[:nhead] if ln.startswith("NUMBER OF DATA RECORDS")).split(":")[1])
    data = lines[nhead + 1:]
    assert len(data) == ndata, (len(data), ndata)
    out = bytearray()
    kept = excluded = 0
    for ln in data:
        tok = ln.split()
        mask = int(tok[5], 2)
        assert len(tok) == 7 + bin(mask).count("1"), ln
        assert tok[2] == spacecraft.upper(), ln
        if mask in KEEP_MASKS:
            pos = 7 + bin(mask & ((1 << 13) - 1)).count("1")
            v = float(tok[pos])
            assert math.isfinite(v) and abs(v) < 2e8, ln
            out += struct.pack("<d", v)
            kept += 1
        else:
            excluded += 1
    return bytes(out), len(data), kept, excluded


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    sources = load_sources(a.sources)
    with open(a.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(ln) for ln in fh if ln.strip()]
    assert len(index) == len(sources) == 30, (len(index), len(sources))
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    assert on_disk == sorted(os.path.basename(r["sample_path"]) for r in index), "stray or missing sample files"

    total_bytes = total_values = 0
    for src, rec in zip(sources, index):
        for key in INDEX_KEYS:
            assert key in rec, (key, rec["sample_path"])
        assert rec["dataset_id"] == DATASET_ID and rec["series_id"] == SERIES_ID
        assert rec["numeric_kind"] == "float" and rec["bit_width"] == 64 and rec["endianness"] == "little"
        assert rec["element_size_bytes"] == 8
        assert rec["source_file"] == src["file"] and rec["date"] == src["date"]
        asc = os.path.join(root, "downloads", DATASET_ID, src["date"], src["file"])
        assert os.path.getsize(asc) == int(src["http_bytes"]), asc
        h = hashlib.md5()
        with open(asc, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        assert h.hexdigest() == src["asc_md5"], f"MD5 {asc}"
        expect, nrec, kept, excluded = rederive(asc, src["spacecraft"])
        assert nrec == int(src["data_records"]) == rec["record_count"], (nrec, src["data_records"])
        assert excluded == rec["excluded_records"] and excluded <= 0.01 * nrec, (excluded, rec["excluded_records"])
        with open(os.path.join(root, rec["sample_path"]), "rb") as fh:
            got = fh.read()
        assert got == expect, f"sample bytes differ from re-derivation: {rec['sample_path']}"
        assert len(got) == rec["sample_size_bytes"] == 8 * rec["value_count"] == 8 * kept
        assert hashlib.sha256(got).hexdigest() == rec["sample_sha256"]
        vals = struct.unpack(f"<{kept}d", got)
        assert min(vals) == rec["min"] and max(vals) == rec["max"], "min/max"
        distinct = len(set(vals))
        assert distinct >= 1000 and distinct >= 0.5 * kept, f"degenerate sample {rec['sample_path']}: {distinct} distinct"
        f32 = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        assert f32 <= 0.01 * kept, f"float32-representable sample {rec['sample_path']}: {f32}"
        assert rec["value_count"] >= 1000
        steps = [b - c for c, b in zip(vals, vals[1:])]
        assert any(abs(s) > 5e7 for s in steps), f"no phase wraps in {rec['sample_path']}"
        total_bytes += len(got)
        total_values += kept
        print(f"ok {rec['sample_path']} values={kept} excluded={excluded} distinct={distinct}", flush=True)

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    assert len(series) == 1 and series[0]["role"] == "primary"
    assert series[0]["sample_count"] == len(index), (series[0]["sample_count"], len(index))
    assert series[0]["total_size_bytes"] == total_bytes, (series[0]["total_size_bytes"], total_bytes)
    assert total_bytes <= 1_000_000_000
    print(f"verify ok samples={len(index)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
