#!/usr/bin/env python3
"""Independent verification for pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16.

Does not import xrfzip.py. Re-derives every sample by walking the ZIP local
file headers of each downloaded span sequentially (instead of following
central-directory offsets as the build does), parses the .spe text with its
own regular expressions, re-packs the spectra with struct and requires byte
equality with the built sample. Then checks the index, manifest totals and
degeneracy.

Usage: xrf_verify.py <DATA_ROOT> <RECIPE_DIR>
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib

DATASET_ID = "pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16"
SERIES_ID = "xrf10kv_channel_counts_u16"
NCH = 2048
NAME = re.compile(r"^(.+)_(\S+)\s+([0-9]+(?:[.,][0-9]+)?)mm\s+12s\s+10kV\s+(1199|1200|1201)uA\s+F1\.spe$")
HDR = {k: re.compile(r"\$" + k + r":\s*\n\s*([^\n]+)") for k in ("ACC_VOLT", "TUBE_CUR", "MEAS_TIM")}


def fail(msg: str) -> None:
    raise SystemExit("VERIFY FAIL: " + msg)


def walk_span(span: bytes):
    """Yield (name, raw_bytes) for every member stored in the span, in file order."""
    p = 0
    while p < len(span):
        if span[p:p + 4] != b"PK\x03\x04":
            fail(f"no local file header at span offset {p}")
        flags, method, _, _, crc, csz, usz, nl, el = struct.unpack("<HHHHIIIHH", span[p + 6:p + 30])
        if flags & 0x9:
            fail(f"unsupported flags {flags:#x} at span offset {p}")
        name = span[p + 30:p + 30 + nl].decode("utf-8" if flags & 0x800 else "cp437")
        q = p + 30 + nl + el
        body = span[q:q + csz]
        if method == 8:
            d = zlib.decompressobj(-15)
            raw = d.decompress(body) + d.flush()
            if not d.eof:
                fail(f"truncated deflate stream for {name}")
        elif method == 0:
            raw = body
        else:
            fail(f"method {method} for {name}")
        if len(raw) != usz or zlib.crc32(raw) & 0xFFFFFFFF != crc:
            fail(f"size/CRC mismatch for {name}")
        yield name, raw
        p = q + csz
    if p != len(span):
        fail("span does not end on a member boundary")


def spectrum(raw: bytes, name: str) -> list[int]:
    text = raw.decode("latin-1").replace("\r\n", "\n").replace("\r", "\n")
    acc = float(HDR["ACC_VOLT"].search(text).group(1))
    cur = float(HDR["TUBE_CUR"].search(text).group(1))
    live = int(HDR["MEAS_TIM"].search(text).group(1).split()[0])
    if acc != 10.0 or not (1.1985 <= cur <= 1.2015) or live != 12:
        fail(f"header outside regime ({acc} kV {cur} mA {live} s): {name}")
    toks = text.split("$DATA:", 1)[1].split()
    end = next((i for i, t in enumerate(toks) if t.startswith("$")), len(toks))
    toks = toks[:end]
    if toks[:2] != ["0", "2047"] or len(toks) != NCH + 2:
        fail(f"$DATA block malformed ({len(toks)} tokens): {name}")
    vals = [int(t) for t in toks[2:]]
    if min(vals) < 0:
        fail(f"negative count: {name}")
    return vals


def main() -> int:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(recipe_dir, "cores.tsv"), encoding="utf-8", newline="") as f:
        cores = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path, encoding="utf-8")]
    by_pid = {r["pangaea_id"]: r for r in index}
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    kept, dropped = [], []
    total_bytes, shas, all_counts = 0, set(), collections.Counter()
    worst_zero_spectra, dup_neighbours = 0.0, 0
    for row in cores:
        pid = int(row["pangaea_id"])
        r = by_pid.get(pid)
        span = open(os.path.join(dl, f"PANGAEA.{pid}", "span.bin"), "rb").read()
        prefix = row["run_folder"] + "/"
        recs = []
        for name, raw in walk_span(span):
            if not name.startswith(prefix):
                fail(f"foreign member {name} inside the span of PANGAEA.{pid}")
            base = name[len(prefix):]
            if not base.endswith(".spe"):
                continue
            m = NAME.search(base)
            if not m or "/" in base:
                fail(f"spectrum name outside regime: {name}")
            sec = m.group(2)
            lead = re.match(r"[0-9]+", sec)
            key = (m.group(1), (int(lead.group(0)) if lead else -1, sec), float(m.group(3).replace(",", ".")), base)
            recs.append((key, spectrum(raw, name)))
        if len(recs) != int(row["n_spectra"]):
            fail(f"PANGAEA.{pid}: {len(recs)} spectra, pinned {row['n_spectra']}")
        recs.sort(key=lambda t: t[0])
        if any(max(v) > 65535 for _, v in recs):
            # same policy as the build: such cores are dropped whole
            if r is not None:
                fail(f"PANGAEA.{pid} has counts > 65535 but is in the index")
            dropped.append(pid)
            print(f"dropped PANGAEA.{pid} {row['core']}: counts > 65535 (expected absent)")
            continue
        if r is None:
            fail(f"PANGAEA.{pid} missing from index")
        kept.append(pid)
        blob = b"".join(struct.pack("<%dH" % NCH, *v) for _, v in recs)
        path = os.path.join(data_root, r["sample_path"])
        got = open(path, "rb").read()
        if got != blob:
            fail(f"sample bytes differ from re-derivation: {r['sample_path']}")
        sha = hashlib.sha256(blob).hexdigest()
        if sha in shas:
            fail(f"duplicate sample {r['sample_path']}")
        shas.add(sha)
        vals = struct.unpack("<%dH" % (len(blob) // 2), blob)
        counts = collections.Counter(vals)
        mode_share = counts.most_common(1)[0][1] / len(vals)
        zero_spectra = sum(1 for _, v in recs if not any(v))
        dup_neighbours += sum(1 for a, b in zip(recs, recs[1:]) if a[1] == b[1])
        worst_zero_spectra = max(worst_zero_spectra, zero_spectra / len(recs))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
            "value_count": len(vals), "spectra": len(recs), "channels": NCH, "sha256": sha,
            "min": min(vals), "max": max(vals), "doi": f"10.1594/PANGAEA.{pid}",
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"index field {k}={r.get(k)!r} != {v!r} for PANGAEA.{pid}")
        if len(counts) < 256 or mode_share >= 0.8 or max(vals) < 1000:
            fail(f"degenerate sample PANGAEA.{pid}: {len(counts)} distinct, mode share {mode_share:.3f}, max {max(vals)}")
        if zero_spectra / len(recs) > 0.05:
            fail(f"PANGAEA.{pid}: {zero_spectra} all-zero spectra")
        all_counts.update(counts)
        total_bytes += len(blob)
        print(f"ok PANGAEA.{pid} {row['core']}: {len(recs)} spectra, {len(counts)} distinct, "
              f"mode share {mode_share:.3f}, max {max(vals)}, all-zero spectra {zero_spectra}")
    if len(index) != len(kept) or len(on_disk) != len(kept) or len(by_pid) != len(kept):
        fail(f"index {len(index)} rows / {len(on_disk)} files, expected {len(kept)} kept cores")
    if len(kept) < 0.5 * len(cores):
        fail(f"only {len(kept)} of {len(cores)} pinned cores fit uint16")
    n_total = sum(all_counts.values())
    if all_counts.most_common(1)[0][1] / n_total >= 0.8:
        fail("series dominated by one value")
    if dup_neighbours > 0.01 * (n_total // NCH):
        fail(f"{dup_neighbours} byte-identical neighbouring spectra")
    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest {s['sample_count']} samples / {s['total_size_bytes']} bytes != {len(kept)} / {total_bytes}")
    print(f"verify ok: {len(kept)} samples ({len(dropped)} of {len(cores)} pinned cores dropped, counts > 65535), {n_total // NCH} spectra, {total_bytes} bytes, "
          f"{len(all_counts)} distinct values, identical neighbour spectra {dup_neighbours}, "
          f"worst all-zero spectrum share {worst_zero_spectra:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
