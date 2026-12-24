#!/usr/bin/env python3
"""Independent verifier for cvm_inf_diario_fund_daily_net_assets_centavos_i64.

Re-derives every sample from the local zips without zipfile or Decimal: its
own ZIP end-of-central-directory / local-header parse, raw-deflate inflate
with CRC-32 and length checks, a header-name column lookup, and an integer
string cents parser. Compares bytes with the written samples and checks the
index, missing-value policy (any empty / malformed cell is fatal, exactly as
in build), degeneracy, int64 range use, and manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "cvm_inf_diario_fund_daily_net_assets_centavos_i64"
SERIES_ID = "vl_patrim_liq_centavos_i64"
MAX_ABS = 10 ** 17 - 1
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def die(msg: str) -> None:
    print(f"VERIFY FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_resources(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    out = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln]
    if len(out) != 60:
        die(f"expected 60 resources, got {len(out)}")
    return out


def inflate_member(path: str, res: dict) -> bytes:
    blob = open(path, "rb").read()
    if len(blob) != int(res["size_bytes"]):
        die(f"{path}: size {len(blob)} != {res['size_bytes']}")
    e = blob.rfind(b"PK\x05\x06")
    if e < 0:
        die(f"{path}: no EOCD")
    n_total, cd_size, cd_off = struct.unpack("<HII", blob[e + 10:e + 20])
    if n_total != 1 or blob[cd_off:cd_off + 4] != b"PK\x01\x02":
        die(f"{path}: not a single-member zip")
    method, crc, csize, usize, nlen = struct.unpack("<H4xIIIH", blob[cd_off + 10:cd_off + 30])
    name = blob[cd_off + 46:cd_off + 46 + nlen].decode("ascii")
    lh_off = struct.unpack("<I", blob[cd_off + 42:cd_off + 46])[0]
    if name != res["member"] or method != 8 or f"{crc:08x}" != res["crc32"] or usize != int(res["uncompressed_size"]):
        die(f"{path}: central directory differs from pin")
    if blob[lh_off:lh_off + 4] != b"PK\x03\x04":
        die(f"{path}: bad local header")
    ln, lx = struct.unpack("<HH", blob[lh_off + 26:lh_off + 30])
    start = lh_off + 30 + ln + lx
    d = zlib.decompressobj(-15)
    data = d.decompress(blob[start:start + csize]) + d.flush()
    if len(data) != usize or zlib.crc32(data) & 0xFFFFFFFF != crc:
        die(f"{path}: inflate length/CRC mismatch")
    return data


def to_cents(tok: str, where: str) -> int:
    neg = tok.startswith("-")
    body = tok[1:] if neg else tok
    if "." in body:
        ip, fp = body.split(".", 1)
        if not (1 <= len(fp) <= 2) or not fp.isdigit():
            die(f"{where}: bad fraction in {tok!r}")
        fp = fp.ljust(2, "0")
    else:
        ip, fp = body, "00"
    if not ip or not ip.isdigit() or not ip.isascii():
        die(f"{where}: bad integer part in {tok!r}")
    v = int(ip) * 100 + int(fp)
    v = -v if neg else v
    if abs(v) > MAX_ABS:
        die(f"{where}: outside numeric(17,2): {tok!r}")
    return v


def rederive(data: bytes, month: str) -> list[int]:
    text = data.decode("latin-1")
    if not text.endswith("\r\n"):
        die(f"{month}: member does not end with CRLF")
    lines = text[:-2].split("\r\n")
    hdr = lines[0].split(";")
    want_hdr0 = "TP_FUNDO" if month < "202312" else "TP_FUNDO_CLASSE"
    if hdr[0] != want_hdr0 or hdr.count("VL_PATRIM_LIQ") != 1:
        die(f"{month}: unexpected header {hdr}")
    k = hdr.index("VL_PATRIM_LIQ")
    n = len(hdr)
    vals = []
    for i, ln in enumerate(lines[1:], start=2):
        f = ln.split(";")
        if len(f) != n:
            die(f"{month} line {i}: {len(f)} fields")
        if f[k] == "":
            die(f"{month} line {i}: empty VL_PATRIM_LIQ")
        vals.append(to_cents(f[k], f"{month} line {i}"))
    return vals


def main() -> int:
    ap = argparse.ArgumentParser()
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    resources = load_resources(args.resources)
    rows = [json.loads(ln) for ln in open(args.index, encoding="utf-8") if ln.strip()]
    if len(rows) != len(resources):
        die(f"index has {len(rows)} rows, expected {len(resources)}")
    sdir = os.path.join(args.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(f"inf_diario_fi_{r['month']}.bin" for r in resources):
        die("sample directory content differs from expected month list")
    total_bytes = total_vals = 0
    big_total = 0
    for res, row in zip(resources, rows):
        month = res["month"]
        if not INDEX_KEYS <= set(row):
            die(f"{month}: index row missing keys {INDEX_KEYS - set(row)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("month")) != (DATASET_ID, SERIES_ID, "int", 64, "little", 8, month):
            die(f"{month}: bad index metadata {row}")
        path = os.path.join(args.data_root, row["sample_path"])
        if os.path.basename(path) != f"inf_diario_fi_{month}.bin":
            die(f"{month}: unexpected sample path {row['sample_path']}")
        sample = open(path, "rb").read()
        vals = rederive(inflate_member(os.path.join(args.downloads, f"inf_diario_fi_{month}.zip"), res), month)
        expect = struct.pack(f"<{len(vals)}q", *vals)
        if sample != expect:
            die(f"{month}: sample bytes differ from independent re-derivation")
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(sample) \
                or row["sha256"] != hashlib.sha256(sample).hexdigest():
            die(f"{month}: index counts/hash mismatch")
        if row["min"] != min(vals) or row["max"] != max(vals):
            die(f"{month}: index min/max mismatch")
        n = len(vals)
        distinct = len(set(vals))
        top = collections.Counter(vals).most_common(1)[0][1]
        zeros = vals.count(0)
        big = sum(1 for v in vals if abs(v) >= 2 ** 32)
        if n < 100_000:
            die(f"{month}: only {n} values")
        if distinct < n // 2:
            die(f"{month}: degenerate, distinct {distinct} of {n}")
        if top > n // 10:
            die(f"{month}: one value fills {top} of {n}")
        if big < n // 10:
            die(f"{month}: only {big} values use the upper 32 bits")
        big_total += big
        total_bytes += len(sample)
        total_vals += n
        print(f"{month}: ok values={n} distinct={distinct} zeros={zeros} top_fill={top} abs>=2^32={big} min={min(vals)} max={max(vals)}",
              flush=True)
    man = tomllib.load(open(args.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1 or len(man["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    s = ser[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        die(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
            f"!= realized {len(rows)} / {total_bytes}")
    print(f"verify ok samples={len(rows)} total_values={total_vals} total_bytes={total_bytes} abs_ge_2_32={big_total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
