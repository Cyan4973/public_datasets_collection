#!/usr/bin/env python3
"""Independent verifier for umich_nclt_hokuyo_utm30lx_range_scans_u16.

Re-derives every sample from the local gzip prefixes with a separate code path
(gzip + tarfile.TarInfo.frombuf + array) and checks the samples, the index, the
receipts and the manifest totals. Same missing-value policy as build: code
20000 (no return / zero range) is kept unchanged; codes outside 20000..40000
are fatal.
"""
from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import os
import sys
import tarfile
import tomllib

BEAMS = 1081
REC = 2170
WINDOW = 16000
PRIMARY = "hokuyo_utm30lx_range_code_u16"
AUX = "hokuyo_scan_utime_u64"

errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)
    print(f"FAIL: {msg}")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", a.dataset_id)
    manifest = tomllib.loads(open(os.path.join(a.recipe, "manifest.toml"), "rb").read().decode())
    series = {s["id"]: s for s in manifest["series"]}
    with open(os.path.join(a.recipe, "sessions.tsv")) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sessions = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    if len(sessions) != 27 or len({s["session"] for s in sessions}) != 27:
        fail("sessions.tsv must list 27 distinct sessions")
    rows = [json.loads(l) for l in open(os.path.join(a.data_root, "index", a.dataset_id, "samples.jsonl"))]
    by = {(r["series_id"], r["session"]): r for r in rows}
    if len(by) != len(rows):
        fail("duplicate index rows")
    fills = []
    digests = set()
    for s in sessions:
        d = s["session"]
        member_bytes = int(s["member_bytes"])
        prefix = os.path.join(dl, f"{d}_hokuyo.prefix.tar.gz")
        receipt = json.load(open(os.path.join(dl, f"{d}_hokuyo.receipt.json")))
        pbytes = open(prefix, "rb").read()
        if len(pbytes) != receipt["prefix_bytes"] or sha(pbytes) != receipt["prefix_sha256"]:
            fail(f"{d}: prefix does not match receipt")
        if s.get("prefix_sha256") and s["prefix_sha256"] != sha(pbytes):
            fail(f"{d}: prefix sha256 differs from sessions.tsv pin")
        if s.get("prefix_bytes") and int(s["prefix_bytes"]) != len(pbytes):
            fail(f"{d}: prefix size differs from sessions.tsv pin")
        if receipt.get("etag") != s["etag"] or receipt.get("url_tar_bytes") != int(s["tar_bytes"]):
            fail(f"{d}: receipt object identity differs from sessions.tsv")
        total = member_bytes // REC
        start = total // 2 - WINDOW // 2
        with gzip.open(prefix, "rb") as g:
            hdr = g.read(512)
            info = tarfile.TarInfo.frombuf(hdr, "utf-8", "surrogateescape")  # validates checksum
            if info.name != f"{d}/hokuyo_30m.bin" or info.size != member_bytes or not info.isreg():
                fail(f"{d}: first member {info.name!r} size {info.size}")
            remaining = start * REC
            while remaining:
                got = g.read(min(remaining, 1 << 24))
                if not got:
                    fail(f"{d}: prefix ends before window")
                    break
                remaining -= len(got)
            raw = g.read(WINDOW * REC)
        if len(raw) != WINDOW * REC:
            fail(f"{d}: window truncated ({len(raw)} bytes)")
            continue
        ut = array.array("Q")
        codes = array.array("H")
        for i in range(WINDOW):
            ut.frombytes(raw[i * REC:i * REC + 8])
            codes.frombytes(raw[i * REC + 8:(i + 1) * REC])
        if sys.byteorder != "little":
            ut.byteswap(); codes.byteswap()
        steps = [ut[i + 1] - ut[i] for i in range(WINDOW - 1)]
        if min(steps) <= 0:
            fail(f"{d}: utime not strictly increasing")
        lo, hi = min(codes), max(codes)
        if lo < 20000 or hi > 40000:
            fail(f"{d}: codes {lo}..{hi} outside 20000..40000")
        if lo == hi:
            fail(f"{d}: constant sample")
        nr = codes.count(20000)
        fill = nr / len(codes)
        fills.append(fill)
        if fill >= 0.95:
            fail(f"{d}: no-return fraction {fill:.3f} >= 0.95")
        cb = codes.tobytes()
        same = sum(1 for i in range(1, WINDOW) if cb[i * 2162:(i + 1) * 2162] == cb[(i - 1) * 2162:i * 2162])
        if same > WINDOW // 10:
            fail(f"{d}: {same} identical consecutive scans")
        gaps = sum(1 for x in steps if x > 37538)
        # primary row
        r = by.get((PRIMARY, d))
        if not r:
            fail(f"{d}: missing primary index row"); continue
        path = os.path.join(a.data_root, r["sample_path"])
        sb = open(path, "rb").read()
        if sb != cb:
            fail(f"{d}: primary sample bytes differ from re-derived window")
        if sha(sb) in digests:
            fail(f"{d}: duplicate sample content")
        digests.add(sha(sb))
        expect = {"numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                  "value_count": WINDOW * BEAMS, "sample_size_bytes": WINDOW * BEAMS * 2, "min": lo, "max": hi,
                  "no_return_count": nr, "start_scan": start, "total_scans": total, "gap_count": gaps,
                  "identical_consecutive_scans": same, "sha256": sha(cb), "sample_shape": [WINDOW, BEAMS],
                  "utime_first": ut[0], "utime_last": ut[-1], "dataset_id": a.dataset_id}
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"{d}: primary index {k}={r.get(k)!r} expected {v!r}")
        # auxiliary row
        r2 = by.get((AUX, d))
        if not r2:
            fail(f"{d}: missing utime index row"); continue
        ub = ut.tobytes()
        if open(os.path.join(a.data_root, r2["sample_path"]), "rb").read() != ub:
            fail(f"{d}: utime sample differs")
        for k, v in {"numeric_kind": "uint", "bit_width": 64, "element_size_bytes": 8, "value_count": WINDOW,
                     "sample_size_bytes": WINDOW * 8, "sha256": sha(ub), "min": ut[0], "max": ut[-1]}.items():
            if r2.get(k) != v:
                fail(f"{d}: utime index {k}={r2.get(k)!r} expected {v!r}")
        print(f"{d}: ok start={start}/{total} fill={fill:.3f} gaps={gaps} codes={lo}..{hi}")
    fills.sort()
    if fills:
        n = len(fills)
        med = fills[n // 2] if n % 2 else (fills[n // 2 - 1] + fills[n // 2]) / 2
        print(f"median no-return fraction {med:.3f} (min {fills[0]:.3f}, max {fills[-1]:.3f})")
        if med >= 0.80:
            fail(f"median no-return fraction {med:.3f} >= 0.80")
    for sid in (PRIMARY, AUX):
        srows = [r for r in rows if r["series_id"] == sid]
        size = sum(r["sample_size_bytes"] for r in srows)
        if sid not in series:
            fail(f"manifest lacks series {sid}"); continue
        if series[sid]["sample_count"] != len(srows) or series[sid]["total_size_bytes"] != size:
            fail(f"{sid}: manifest {series[sid]['sample_count']}/{series[sid]['total_size_bytes']} != realized {len(srows)}/{size}")
        files = [f for f in os.listdir(os.path.join(a.data_root, series[sid]["output_path"])) if f.endswith(".bin")]
        if len(files) != len(srows):
            fail(f"{sid}: {len(files)} files on disk vs {len(srows)} index rows")
    if len(rows) != 54:
        fail(f"expected 54 index rows, found {len(rows)}")
    if errors:
        print(f"verify FAILED with {len(errors)} errors")
        sys.exit(1)
    print("verify ok")


if __name__ == "__main__":
    main()
