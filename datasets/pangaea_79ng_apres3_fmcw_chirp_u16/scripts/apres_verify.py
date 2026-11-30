#!/usr/bin/env python3
"""Independent verifier for pangaea_79ng_apres3_fmcw_chirp_u16.

Usage: apres_verify.py DATA_ROOT RECIPE_DIR

Re-derives every expected sample from the fetched ZIP member ranges with its own
local-header parser, one-shot raw inflate and a regex-based burst splitter
(no code shared with build), applies the same keep/skip policy, and requires:
the index rows to equal the re-derived set in order; every sample file to be
byte-identical to the re-derived burst body; index fields (sizes, counts,
min/max, distinct, sha256) to match; no constant or degenerate sample; and
manifest sample_count / total_size_bytes to match the realized output.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "pangaea_79ng_apres3_fmcw_chirp_u16"
SERIES_ID = "apres3_deramped_chirp_adc_u16"
HDR_RE = re.compile(rb"\r\n\*\*\* Burst Header \*\*\*\r\n(.*?)\*\*\* End Header \*\*\*\r\n", re.S)
REQUIRED = {
    "NSubBursts": "20", "N_ADC_SAMPLES": "40000", "Average": "0", "nAttenuators": "1",
    "Attenuator1": "27,0,0,0", "AFGain": "-14,-4,-4,-4", "StartFreq": "200000000", "StopFreq": "400000000",
    "SW_Issue": "102.7", "TxAnt": "1,0,0,0,0,0,0,0", "RxAnt": "1,0,0,0,0,0,0,0",
    "Triples": "100,20,240,240,10,340,340,20,400,0,0,0", "InterChirpDelay": "50", "SamplingFreqMode": "0",
    "Ramp": "1", "NoDwell": "1", "FreqStepUp": "5000", "FreqStepDn": "5000",
    "TStepUp": "2.50000e-05", "TStepDn": "2.50000e-05",
    "Reg00": '"00000008"', "Reg01": '"000C0820"', "Reg02": '"0D1F41C8"', "Reg0B": '"6666666633333333"',
    "Reg0C": '"000053E3000053E3"', "Reg0D": '"186A186A"', "Reg0E": '"08B5000000000000"',
}
CHIRPS, ADC = 20, 40000
EXPECTED_MEMBERS = 189


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def member_bytes(path: Path, name: str, cs: int, us: int, crc: str) -> bytes:
    blob = path.read_bytes()
    sig, nl, el = blob[:4], *struct.unpack_from("<HH", blob, 26)
    if sig != b"PK\x03\x04" or blob[30:30 + nl].decode() != name:
        fail(f"{path.name}: bad local header")
    raw = zlib.decompress(blob[30 + nl + el:30 + nl + el + cs], -15)
    if len(raw) != us or format(zlib.crc32(raw), "08x") != crc:
        fail(f"{path.name}: size/CRC mismatch")
    return raw


def bursts(raw: bytes):
    pos, k = 0, 0
    while pos < len(raw):
        if raw[pos:] == b"\r\n":
            return
        m = HDR_RE.match(raw, pos)
        if not m:
            fail(f"burst {k}: no header at offset {pos}")
        hdr = {}
        for line in m.group(1).decode("latin-1").splitlines():
            key, sep, val = line.partition("=")
            if sep:
                hdr[key.strip()] = val.strip()
        size = 2 * int(hdr["NSubBursts"]) * int(hdr["nAttenuators"]) * int(hdr["N_ADC_SAMPLES"])
        if int(hdr["Average"]) != 0:
            fail(f"burst {k}: Average != 0")
        body = raw[m.end():m.end() + size]
        yield k, hdr, body if len(body) == size else None
        if len(body) != size:
            return
        pos = m.end() + size
        k += 1


def degenerate(vals: array) -> bool:
    if len(set(vals)) < 1000:
        return True
    if (vals.count(0) + vals.count(0xFFFF)) > 0.01 * len(vals):
        return True
    return any(len(set(vals[c * ADC:(c + 1) * ADC])) < 100 for c in range(CHIRPS))


def main(data_root: Path, recipe_dir: Path) -> None:
    lines = (recipe_dir / "members.tsv").read_text().splitlines()
    cols = lines[0].split("\t")
    members = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:]]
    if len(members) != EXPECTED_MEMBERS:
        fail(f"{len(members)} pinned members, expected {EXPECTED_MEMBERS}")
    rdir = data_root / "downloads" / DATASET_ID / "ranges"
    expected = []
    skipped = 0
    for mem in members:
        stem = mem["member"].rsplit("/", 1)[1][:-4]
        raw = member_bytes(rdir / f"{stem}.zipmember", mem["member"], int(mem["compressed_size"]),
                           int(mem["uncompressed_size"]), mem["crc32"])
        for k, hdr, body in bursts(raw):
            if body is None or any(hdr.get(a) != b for a, b in REQUIRED.items()):
                skipped += 1
                continue
            vals = array("H")
            vals.frombytes(body)
            if sys.byteorder != "little":
                vals.byteswap()
            if degenerate(vals):
                skipped += 1
                continue
            expected.append((f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_b{k}.bin", body, vals, mem["member"], k))
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if [r["sample_path"] for r in rows] != [e[0] for e in expected]:
        fail(f"index lists {len(rows)} samples, re-derivation expects {len(expected)} (or order differs)")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(Path(e[0]).name for e in expected):
        fail("sample directory contents differ from the index")
    total = 0
    digests = set()
    for row, (path, body, vals, member, k) in zip(rows, expected):
        data = (data_root / path).read_bytes()
        if data != body:
            fail(f"{path}: bytes differ from the re-derived burst body")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(body),
            "value_count": len(vals), "source_member": member, "burst_index": k, "min": min(vals),
            "max": max(vals), "distinct_values": len(set(vals)), "sha256": hashlib.sha256(body).hexdigest(),
            "shape": [CHIRPS, ADC],
        }
        for key, val in want.items():
            if row.get(key) != val:
                fail(f"{path}: index {key}={row.get(key)!r}, expected {val!r}")
        if len(vals) != CHIRPS * ADC or min(vals) == max(vals):
            fail(f"{path}: wrong length or constant")
        digests.add(want["sha256"])
        total += len(body)
    if len(digests) != len(rows):
        fail("duplicate sample payloads")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    if len(rows) < 100:
        fail(f"only {len(rows)} samples survived validation")
    print(f"verify=ok samples={len(rows)} skipped_bursts={skipped} bytes={total} values={total // 2}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
