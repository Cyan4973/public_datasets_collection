#!/usr/bin/env python3
"""Verify: independently re-derive every sample with a hand-written gzip-stream
tar walker (no tarfile module) and compare bytes, cycle order, index fields and
manifest totals. Reports the no-call (byte 0) fraction and the decoded base /
quality distribution. Usage: bcl_verify.py TAR RUNINFO INDEX_JSONL MANIFEST DATA_ROOT
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "nfcore_demultiplex_miseq_bcl_basecall_bytes_u8"
SERIES_ID = "bcl_basecall_byte_u8"
RUN_ID = "220422_M11111_0222_000000000-K9H97"
MEMBER_RE = re.compile(
    r"^(?:\./)?" + re.escape(RUN_ID)
    + r"/Data/Intensities/BaseCalls/L001/C(\d+)\.1/s_1_1101\.bcl(\.gz)?$"
)


def _octal(field: bytes) -> int:
    field = field.rstrip(b"\0 ").strip()
    if not field:
        return 0
    if field[0] & 0x80:  # GNU base-256
        v = field[0] & 0x7F
        for b in field[1:]:
            v = (v << 8) | b
        return v
    return int(field, 8)


def _pax_path(data: bytes) -> str | None:
    pos = 0
    path = None
    while pos < len(data):
        sp = data.index(b" ", pos)
        length = int(data[pos:sp])
        rec = data[sp + 1 : pos + length - 1]
        k, _, v = rec.partition(b"=")
        if k == b"path":
            path = v.decode("utf-8")
        pos += length
    return path


def iter_tar(fh):
    """Yield (name, typeflag, data) for every member of an uncompressed tar stream."""
    long_name = None
    pax_name = None
    while True:
        hdr = fh.read(512)
        if len(hdr) < 512:
            raise ValueError("truncated tar header")
        if hdr == b"\0" * 512:
            return
        chk = _octal(hdr[148:156])
        if chk != sum(hdr[:148]) + 32 * 8 + sum(hdr[156:]):
            raise ValueError("tar header checksum mismatch")
        name = hdr[0:100].split(b"\0", 1)[0].decode("utf-8")
        if hdr[257:262] == b"ustar":
            prefix = hdr[345:500].split(b"\0", 1)[0].decode("utf-8")
            if prefix:
                name = prefix + "/" + name
        size = _octal(hdr[124:136])
        typ = hdr[156:157]
        data = fh.read(size)
        if len(data) != size:
            raise ValueError("truncated tar member")
        pad = (-size) % 512
        if pad:
            fh.read(pad)
        if typ == b"L":
            long_name = data.split(b"\0", 1)[0].decode("utf-8")
            continue
        if typ == b"x":
            pax_name = _pax_path(data)
            continue
        if typ == b"g":
            continue
        if pax_name:
            name = pax_name
        elif long_name:
            name = long_name
        long_name = pax_name = None
        yield name, typ, data


def main(tar_path: Path, runinfo_path: Path, index_path: Path, manifest_path: Path, data_root: Path) -> None:
    fails: list[str] = []
    root = ET.parse(runinfo_path).getroot()
    reads = root.findall("Run/Reads/Read")
    ncycles = int(reads[0].get("NumCycles"))
    if root.find("Run").get("Id") != RUN_ID or len(reads) != 1 or ncycles != 110:
        raise SystemExit("RunInfo.xml mismatch")

    derived: dict[int, bytes] = {}
    with gzip.open(tar_path, "rb") as fh:
        for name, typ, data in iter_tar(fh):
            if typ not in (b"0", b"\0"):
                continue
            mm = MEMBER_RE.match(name)
            if not mm:
                continue
            c = int(mm.group(1))
            if c in derived:
                fails.append(f"duplicate cycle {c}")
            if mm.group(2):
                data = gzip.decompress(data)
            n = int.from_bytes(data[:4], "little")
            if n != len(data) - 4:
                fails.append(f"cycle {c}: header {n} != {len(data) - 4}")
            derived[c] = data[4:]
    if sorted(derived) != list(range(1, ncycles + 1)):
        fails.append(f"re-derived cycles {sorted(derived)[:3]}..{len(derived)} != 1..{ncycles}")
    if len({len(v) for v in derived.values()}) != 1:
        fails.append("cluster counts differ across cycles")

    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r.get("cycle") for r in rows] != list(range(1, ncycles + 1)):
        fails.append("index rows are not cycles 1..N in order")
    total_bytes = 0
    total_zero = 0
    qual = collections.Counter()
    base = collections.Counter()
    zero_fracs = []
    seen_hashes = set()
    for r in rows:
        c = r["cycle"]
        p = data_root / r["sample_path"]
        got = p.read_bytes()
        want = derived.get(c)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != v:
                fails.append(f"cycle {c}: index {k}={r.get(k)!r} != {v!r}")
        if want is None or got != want:
            fails.append(f"cycle {c}: sample bytes differ from re-derived BCL payload")
            continue
        if r["value_count"] != len(got) or r["sample_size_bytes"] != len(got) or r["cluster_count"] != len(got):
            fails.append(f"cycle {c}: index sizes mismatch")
        h = collections.Counter(got)
        if len(h) < 2:
            fails.append(f"cycle {c}: constant sample")
        if len(h) < 8:
            fails.append(f"cycle {c}: degenerate sample ({len(h)} distinct values)")
        sha = hashlib.sha256(got).hexdigest()
        if sha != r["sha256"]:
            fails.append(f"cycle {c}: sha256 mismatch")
        if sha in seen_hashes:
            fails.append(f"cycle {c}: duplicate of another cycle")
        seen_hashes.add(sha)
        if r["no_call_count"] != h.get(0, 0) or r["min"] != min(h) or r["max"] != max(h) or r["distinct_values"] != len(h):
            fails.append(f"cycle {c}: index stats mismatch")
        for v, n in h.items():
            if v:
                qual[v >> 2] += n
                base["ACGT"[v & 3]] += n
        total_bytes += len(got)
        total_zero += h.get(0, 0)
        zero_fracs.append(h.get(0, 0) / len(got))

    man = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fails.append("manifest series missing")
    else:
        s = ser[0]
        if s["sample_count"] != len(rows):
            fails.append(f"manifest sample_count {s['sample_count']} != {len(rows)}")
        if s["total_size_bytes"] != total_bytes:
            fails.append(f"manifest total_size_bytes {s['total_size_bytes']} != {total_bytes}")

    if total_bytes:
        print(f"samples={len(rows)} total_bytes={total_bytes}")
        print(f"no_call_fraction overall={total_zero / total_bytes:.6f} per_cycle_min={min(zero_fracs):.6f} per_cycle_max={max(zero_fracs):.6f}")
        called = sum(base.values())
        print("base_fraction " + " ".join(f"{b}={base[b] / called:.4f}" for b in "ACGT"))
        print(f"quality_range Q{min(qual)}..Q{max(qual)} top=" + ",".join(f"Q{q}:{n / called:.3f}" for q, n in qual.most_common(5)))
        if min(qual) < 0 or max(qual) > 63:
            fails.append("quality outside 6-bit range")
    if fails:
        for f in fails[:50]:
            print("FAIL:", f)
        raise SystemExit(f"verify failed with {len(fails)} problem(s)")
    print("verify=ok")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 5:
        raise SystemExit(__doc__)
    main(*(Path(x) for x in a))
