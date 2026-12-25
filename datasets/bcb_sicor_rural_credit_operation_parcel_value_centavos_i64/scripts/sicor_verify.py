#!/usr/bin/env python3
"""Independent re-derivation and checks for the BCB SICOR VL_PARC_CREDITO recipe.

Deliberately does not import sicor.py: own raw-zlib multi-member inflate, own
header-name column lookup, own date slicing and own integer-centavos parser
(strip the dot, scale by the number of fractional digits). Applies the same
policy as build: empty VL_PARC_CREDITO rows dropped (fatal above 1% of a file),
rows dated 2026-12 (open month) or outside 2013-01..2026-12 excluded, every
other malformed field fatal; month sample = rows of every yearly file whose
DT_EMISSAO falls in that month, files in ascending year, file order inside.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
import zlib
from array import array
from collections import Counter

DATASET_ID = "bcb_sicor_rural_credit_operation_parcel_value_centavos_i64"
SERIES_ID = "vl_parc_credito_centavos_i64"
YEARS = range(2013, 2027)
MONTHS = [f"{y:04d}-{m:02d}" for y in YEARS for m in range(1, 13) if f"{y:04d}-{m:02d}" <= "2026-11"]
OPEN = "2026-12"
DIGITS = set(b"0123456789")
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def inflate_lines(path: str, digest, crc):
    d = zlib.decompressobj(31)
    pend = b""
    with open(path, "rb") as fh:
        while True:
            raw = fh.read(1 << 22)
            if not raw:
                break
            while raw:
                out = d.decompress(raw)
                if out:
                    digest.update(out)
                    crc[0] = zlib.crc32(out, crc[0])
                    crc[1] += len(out)
                    pend += out
                    start = 0
                    while True:
                        j = pend.find(b"\n", start)
                        if j < 0:
                            break
                        yield pend[start:j]
                        start = j + 1
                    pend = pend[start:]
                if d.eof:
                    raw = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    raw = b""
    tail = d.flush()
    if tail or pend:
        fail(f"{path}: trailing data without newline or truncated gzip")


def to_centavos(tok: bytes) -> int:
    body = tok[1:] if tok.startswith(b"-") else tok
    if not body or len(body) > 20:
        raise ValueError(tok)
    if b"." in body:
        whole, frac = body.split(b".", 1)
        if not whole or not (1 <= len(frac) <= 2):
            raise ValueError(tok)
    else:
        whole, frac = body, b""
    if not set(whole) <= DIGITS or not set(frac) <= DIGITS or len(whole) > 17:
        raise ValueError(tok)
    n = int(tok.replace(b".", b""))
    return n * (10 ** (2 - len(frac)))


def emission_month(tok: bytes) -> str:
    if len(tok) != 10 or tok[2:3] != b"/" or tok[5:6] != b"/":
        raise ValueError(tok)
    dd, mm, yyyy = tok[0:2], tok[3:5], tok[6:10]
    if not (set(dd + mm + yyyy) <= DIGITS) or not (1 <= int(mm) <= 12) or not (1 <= int(dd) <= 31):
        raise ValueError(tok)
    return f"{yyyy.decode()}-{mm.decode()}"


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ["resources", "downloads", "samples-dir", "index", "manifest", "data-root"]:
        ap.add_argument(f"--{k}", required=True)
    a = ap.parse_args()

    with open(a.resources, encoding="utf-8") as fh:
        hdr, *body = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    res = {int(r[0]): dict(zip(hdr, r)) for r in body}
    if sorted(res) != list(YEARS):
        fail("resources.tsv years")

    expected: dict[str, array] = {m: array("q") for m in MONTHS}
    tot = Counter()
    for y in YEARS:
        gz = os.path.join(a.downloads, f"SICOR_OPERACAO_BASICA_ESTADO_{y}.gz")
        if os.path.getsize(gz) != int(res[y]["size"]):
            fail(f"{y}: size differs from pin")
        h = hashlib.sha256()
        crc = [0, 0]
        it = inflate_lines(gz, h, crc)
        head = next(it).split(b";")
        if len(head) != 47 or head[0] != b"#REF_BACEN":
            fail(f"{y}: header {head[:3]}")
        i_dt, i_vl = head.index(b"DT_EMISSAO"), head.index(b"VL_PARC_CREDITO")
        rows = empty = 0
        for ln, line in enumerate(it, 2):
            f = line.split(b";")
            if len(f) != 47:
                fail(f"{y}: line {ln} has {len(f)} fields")
            try:
                mon = emission_month(f[i_dt])
            except ValueError:
                fail(f"{y}: line {ln} bad DT_EMISSAO {f[i_dt]!r}")
            rows += 1
            tok = f[i_vl]
            if not tok:
                empty += 1
                continue
            try:
                v = to_centavos(tok)
            except ValueError:
                fail(f"{y}: line {ln} bad VL_PARC_CREDITO {tok!r}")
            arr = expected.get(mon)
            if arr is None:
                tot["open_month" if mon == OPEN else "out_of_window"] += 1
                continue
            arr.append(v)
        if h.hexdigest() != res[y]["sha256_uncompressed"]:
            fail(f"{y}: decompressed sha256 differs from upstream .hash pin")
        if crc[0] != int(res[y]["gzip_crc32"]) or crc[1] % 2**32 != int(res[y]["gzip_isize_mod32"]):
            fail(f"{y}: crc32/isize differ from pin")
        if empty > 0.01 * rows:
            fail(f"{y}: empty fraction {empty}/{rows}")
        tot["rows"] += rows
        tot["empty"] += empty
        print(f"{y}: rows={rows} empty={empty} sha256 ok", flush=True)

    with open(a.index, encoding="utf-8") as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    if [r.get("emission_month") for r in idx] != MONTHS:
        fail(f"index months != 2013-01..2026-11 ({len(idx)} rows)")
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    if on_disk != [f"{m}.bin" for m in MONTHS]:
        fail("sample directory contents differ from the month window")
    total_vals = total_bytes = big = 0
    sizes = []
    for r, m in zip(idx, MONTHS):
        for k in REQUIRED:
            if k not in r:
                fail(f"{m}: index lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 64, "little", 8):
            fail(f"{m}: index type fields")
        path = os.path.join(a.data_root, r["sample_path"])
        if os.path.abspath(path) != os.path.abspath(os.path.join(sdir, f"{m}.bin")):
            fail(f"{m}: sample_path {r['sample_path']}")
        with open(path, "rb") as fh:
            data = fh.read()
        exp = expected[m]
        if sys.byteorder != "little":
            exp.byteswap()
        if data != exp.tobytes():
            fail(f"{m}: sample bytes differ from independent re-derivation")
        n = len(exp)
        if r["value_count"] != n or r["sample_size_bytes"] != len(data) or len(data) != n * 8:
            fail(f"{m}: index counts")
        if r["sha256"] != hashlib.sha256(data).hexdigest():
            fail(f"{m}: index sha256")
        c = Counter(exp)
        top = c.most_common(1)[0][1]
        if n < 1000 or len(c) < 100 or top / n >= 0.8:
            fail(f"{m}: degenerate sample n={n} distinct={len(c)} top_fraction={top / n:.3f}")
        if r["min"] != min(exp) or r["max"] != max(exp) or r["distinct"] != len(c) \
                or r["zeros"] != c.get(0, 0) or r["negatives"] != sum(1 for v in exp if v < 0):
            fail(f"{m}: index stats differ")
        b = sum(1 for v in exp if abs(v) >= 2**32)
        if r["abs_ge_2_32"] != b:
            fail(f"{m}: abs_ge_2_32")
        big += b
        total_vals += n
        total_bytes += len(data)
        sizes.append(n)
    if big == 0:
        fail("no value reaches 2^32 centavos: int64 width would be unjustified")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    s = prim[0]
    for k in ["role", "representation_class", "natural_record_kind", "source_format", "source_field"]:
        if not s.get(k):
            fail(f"manifest series lacks {k}")
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(idx)}/{total_bytes}")
    sizes.sort()
    print(f"verify ok: samples={len(idx)} values={total_vals} bytes={total_bytes} "
          f"median_values={sizes[len(sizes) // 2]} min_values={sizes[0]} abs>=2^32={big} "
          f"rows={tot['rows']} empty_dropped={tot['empty']} open_month_excluded={tot['open_month']} "
          f"out_of_window_excluded={tot['out_of_window']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
