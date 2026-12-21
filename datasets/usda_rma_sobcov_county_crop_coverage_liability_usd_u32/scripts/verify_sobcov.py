#!/usr/bin/env python3
"""Independently re-derive and check the RMA sobcov samples.

Independent of build_sobcov.py: the ZIP is parsed here from its end-of-central-
directory record and local header (no ``zipfile``), inflated with raw zlib and
CRC-checked. Rows are matched on bytes with one anchored regular expression
that enforces exactly 28 '|'-separated fields and captures fields 1, 21 and
22 and 27. Policy is the same (see build_sobcov.py): every row kept, zeros and
negative indemnities kept, any malformed value fatal; the only exception is
the 2011+ "Not Reported" placeholder rows (blank liability AND blank premium,
indemnity 0), which are skipped from the liability series only, <= 10/file.

Then compares sample bytes and index fields, rejects degenerate samples, and
checks manifest totals and repository floors.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "usda_rma_sobcov_county_crop_coverage_liability_usd_u32"
LIAB_SERIES = "usda_rma_sobcov_county_crop_coverage_liability_usd_u32"
INDEM_SERIES = "usda_rma_sobcov_county_crop_indemnity_usd_i32"

# 28 fields: f1 | f2..f20 (19) | f21 | f22 | f23..f26 (4) | f27 | f28 ; no '|' in f28.
ROW_RE = re.compile(
    rb"([^|]*)\|(?:[^|]*\|){19}([^|]*)\|([^|]*)\|(?:[^|]*\|){4}([^|]*)\|[^|\r\n]*\r?"
)
BLANK_RE = re.compile(rb" *")
UINT_RE = re.compile(rb" *([0-9]+) *")
SINT_RE = re.compile(rb" *(-?[0-9]+) *")


def read_zip_single(raw: bytes) -> tuple[str, bytes]:
    eocd = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if eocd < 0:
        raise SystemExit("no end-of-central-directory record")
    (_sig, _disk, _cd_disk, n_here, n_total, cd_size, cd_off, _clen) = struct.unpack(
        "<IHHHHIIH", raw[eocd:eocd + 22])
    if n_here != 1 or n_total != 1:
        raise SystemExit(f"expected one ZIP entry, found {n_total}")
    if raw[cd_off:cd_off + 4] != b"PK\x01\x02":
        raise SystemExit("bad central directory signature")
    (method, _t, _d, crc, csize, usize, nlen, xlen, clen) = struct.unpack(
        "<HHHIIIHHH", raw[cd_off + 10:cd_off + 34])
    lho = struct.unpack("<I", raw[cd_off + 42:cd_off + 46])[0]
    name = raw[cd_off + 46:cd_off + 46 + nlen].decode("cp437")
    if raw[lho:lho + 4] != b"PK\x03\x04":
        raise SystemExit("bad local header signature")
    lnlen, lxlen = struct.unpack("<HH", raw[lho + 26:lho + 30])
    start = lho + 30 + lnlen + lxlen
    comp = raw[start:start + csize]
    if method == 8:
        d = zlib.decompressobj(-15)
        data = d.decompress(comp) + d.flush()
    elif method == 0:
        data = comp
    else:
        raise SystemExit(f"unsupported compression method {method}")
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        raise SystemExit(f"{name}: size/CRC mismatch after inflate")
    return name, data


def derive(raw: bytes, year: int) -> tuple[list[int], list[int], str, int]:
    member, data = read_zip_single(raw)
    if member not in (f"sobcov{year % 100:02d}.txt", f"sobcov_{year}.txt"):
        raise SystemExit(f"{year}: unexpected member {member!r}")
    lines = data.split(b"\n")
    while lines and lines[-1].strip() == b"":
        lines.pop()
    ybytes = str(year).encode()
    liab, indem = [], []
    skipped = 0
    for i, ln in enumerate(lines, 1):
        m = ROW_RE.fullmatch(ln)
        if m is None:
            raise SystemExit(f"{member}: row {i} is not a 28-field row: {ln[:80]!r}")
        if m.group(1).strip() != ybytes:
            raise SystemExit(f"{member}: row {i} Commodity Year {m.group(1)!r}")
        b = SINT_RE.fullmatch(m.group(4))
        if b is None:
            raise SystemExit(f"{member}: row {i} bad Indemnity {m.group(4)!r}")
        w = int(b.group(1))
        if not -(1 << 31) <= w < (1 << 31):
            raise SystemExit(f"{member}: row {i} Indemnity {w} outside int32")
        indem.append(w)
        if BLANK_RE.fullmatch(m.group(2)):
            if not BLANK_RE.fullmatch(m.group(3)) or w != 0:
                raise SystemExit(f"{member}: row {i} blank Liability on a non-placeholder row")
            skipped += 1
            continue
        a = UINT_RE.fullmatch(m.group(2))
        if a is None:
            raise SystemExit(f"{member}: row {i} bad Liability {m.group(2)!r}")
        v = int(a.group(1))
        if v > 0xFFFFFFFF:
            raise SystemExit(f"{member}: row {i} Liability {v} exceeds uint32")
        liab.append(v)
    if skipped > 10:
        raise SystemExit(f"{member}: {skipped} blank-liability rows exceed cap 10")
    if year < 2011 and skipped:
        raise SystemExit(f"{member}: unexpected blank-liability rows before 2011")
    if len(liab) + skipped != len(indem):
        raise SystemExit(f"{member}: row accounting mismatch")
    return liab, indem, member, skipped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl")
             .read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["source_file"]): r for r in index}
    if len(by_key) != len(index):
        raise SystemExit("duplicate index rows")

    pins = []
    for line in Path(args.pins).read_text(encoding="ascii").splitlines():
        if line.strip() and not line.startswith("#"):
            name, size = line.split("\t")[:2]
            pins.append((name, int(size), int(re.fullmatch(r"sobcov_(\d{4})\.zip", name).group(1))))
    years = [y for _, _, y in pins]
    if years != list(range(1989, 2026)):
        raise SystemExit(f"pinned years {years[0]}..{years[-1]} ({len(years)}) != 1989..2025")

    expected = set()
    total_skipped = 0
    for name, size, year in pins:
        raw = (downloads / name).read_bytes()
        if len(raw) != size:
            raise SystemExit(f"{name}: size {len(raw)} != pinned {size}")
        liab, indem, member, skipped = derive(raw, year)
        total_skipped += skipped
        for series, values, fmt, kind in ((LIAB_SERIES, liab, "I", "uint"), (INDEM_SERIES, indem, "i", "int")):
            expected.add((series, name))
            row = by_key.get((series, name))
            if row is None:
                raise SystemExit(f"{series}/{name}: missing index row")
            blob = struct.pack(f"<{len(values)}{fmt}", *values)
            if (data_root / row["sample_path"]).read_bytes() != blob:
                raise SystemExit(f"{series}/{name}: sample bytes differ from independent re-derivation")
            want = {
                "dataset_id": DATASET_ID, "series_id": series, "numeric_kind": kind, "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(blob),
                "value_count": len(values), "source_file": name, "source_member": member,
                "commodity_year": year, "min": min(values), "max": max(values),
                "zero_count": values.count(0), "distinct": len(set(values)),
                "sha256": hashlib.sha256(blob).hexdigest(),
                "source_rows": len(indem),
                "rows_skipped_blank": skipped if series == LIAB_SERIES else 0,
            }
            for k, w in want.items():
                if row.get(k) != w:
                    raise SystemExit(f"{series}/{name}: index {k}={row.get(k)!r}, expected {w!r}")
            n = len(values)
            top = collections.Counter(values).most_common(1)[0][1] / n
            nz_distinct = len(set(values) - {0})
            big = sum(1 for x in values if abs(x) > 0xFFFF) / n
            if n < 1000:
                raise SystemExit(f"{series}/{name}: only {n} values")
            if series == LIAB_SERIES:
                # Heavy-tailed dollar amounts that genuinely use the upper bytes.
                if nz_distinct < 1000 or max(values) < (1 << 24) or big < 0.10 or top >= 0.6:
                    raise SystemExit(f"{series}/{name}: degenerate (distinct_nz={nz_distinct} max={max(values)} "
                                     f"gt65535={big:.3f} top={top:.3f})")
            else:
                # Zero-inflated but must still carry real loss amounts.
                if nz_distinct < 500 or max(abs(x) for x in values) < (1 << 20) or top >= 0.9:
                    raise SystemExit(f"{series}/{name}: degenerate (distinct_nz={nz_distinct} "
                                     f"max_abs={max(abs(x) for x in values)} top={top:.3f})")
            print(f"verify_ok series={series} year={year} values={n} min={min(values)} max={max(values)} "
                  f"zeros={values.count(0)} distinct_nz={nz_distinct} gt65535={big:.3f} top={top:.3f}")

    if set(by_key) != expected:
        raise SystemExit(f"index rows not matching pins: extra={sorted(set(by_key) - expected)[:5]}")
    for series in (LIAB_SERIES, INDEM_SERIES):
        rows = [r for r in index if r["series_id"] == series]
        on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / series).glob("*"))
        if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
            raise SystemExit(f"{series}: stray or missing sample files on disk")
        counts = sorted(r["value_count"] for r in rows)
        total_values = sum(counts)
        total_bytes = sum(r["sample_size_bytes"] for r in rows)
        median = counts[len(counts) // 2]
        if total_values < 10_000 and total_bytes < 100_000:
            raise SystemExit(f"{series}: below aggregate floor")
        if median < 1000:
            raise SystemExit(f"{series}: median sample {median} values below 1,000")
        decl = [s for s in manifest["series"] if s["id"] == series]
        if len(decl) != 1:
            raise SystemExit(f"manifest must declare {series} exactly once")
        s = decl[0]
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
            raise SystemExit(f"{series}: manifest sample_count/total_size_bytes {s['sample_count']}/"
                             f"{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
        print(f"verify_summary series={series} samples={len(rows)} values={total_values} "
              f"bytes={total_bytes} median_values={median}")
    print(f"verify_policy blank_liability_rows_skipped_total={total_skipped}")
    if total_skipped > 100:
        raise SystemExit(f"{total_skipped} blank-liability rows skipped overall (cap 100)")
    if len(manifest["series"]) != 2:
        raise SystemExit("manifest declares unexpected series")


if __name__ == "__main__":
    sys.exit(main())
