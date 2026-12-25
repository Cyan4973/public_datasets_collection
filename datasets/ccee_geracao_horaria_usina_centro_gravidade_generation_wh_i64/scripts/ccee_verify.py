#!/usr/bin/env python3
"""Independent verifier for ccee_geracao_horaria_usina_centro_gravidade_generation_wh_i64.

Re-derives every sample from the local .csv.gz files without the build path:
raw zlib inflate (wbits=31, multi-member aware), its own byte-level record
scanner (LF records, double-quoted fields that may contain ';' or LF), the
column located by header name, and an integer-string MWh -> Wh parser (no
Decimal, no csv module). Compares the re-derived bytes with each sample, and
checks index fields, the shared missing-value policy (blank cells dropped and
counted, > 1% blanks fatal, any other non-decimal token fatal), degeneracy,
upper-bit usage (>= 1 value with |v| >= 2^31 per sample) and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from array import array

DATASET_ID = "ccee_geracao_horaria_usina_centro_gravidade_generation_wh_i64"
SERIES_ID = "geracao_centro_gravidade_wh_i64"
FIELD = b"GERACAO_CENTRO_GRAVIDADE"
N_COLS = 36
EXPECTED_MONTHS = [f"{y}{m:02d}" for y in (2024, 2025, 2026) for m in range(1, 13)
                   if "202403" <= f"{y}{m:02d}" <= "202610"]
TOK = re.compile(rb"^(-?)([0-9]+)(?:\.([0-9]{1,6}))?$")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def inflate_lines(path: str):
    """Yield complete LF-terminated physical lines (without LF) of all gzip members."""
    buf = b""
    with open(path, "rb") as fh:
        d = zlib.decompressobj(31)
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            while chunk:
                buf += d.decompress(chunk)
                if d.eof:
                    chunk = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    chunk = b""
            parts = buf.split(b"\n")
            buf = parts.pop()
            yield from parts
    if buf:
        yield buf  # final record without trailing LF


def split_quoted(rec: bytes) -> list[bytes]:
    fields, cur, i, n, inq = [], bytearray(), 0, len(rec), False
    while i < n:
        c = rec[i]
        if inq:
            if c == 0x22:
                if i + 1 < n and rec[i + 1] == 0x22:
                    cur.append(0x22)
                    i += 1
                else:
                    inq = False
            else:
                cur.append(c)
        elif c == 0x22 and len(cur) == 0:
            inq = True
        elif c == 0x3B:
            fields.append(bytes(cur))
            cur = bytearray()
        else:
            cur.append(c)
        i += 1
    if inq:
        raise ValueError("unterminated quote")
    fields.append(bytes(cur))
    return fields


def records(path: str):
    pend = None
    for line in inflate_lines(path):
        if pend is not None:
            pend += b"\n" + line
            if pend.count(b'"') % 2 == 0:
                yield split_quoted(pend)
                pend = None
            continue
        if b'"' not in line:
            yield line.split(b";")
        elif line.count(b'"') % 2 == 0:
            yield split_quoted(line)
        else:
            pend = line
    if pend is not None:
        raise ValueError("file ends inside a quoted field")


def to_wh(tok: bytes) -> int:
    m = TOK.match(tok)
    if not m:
        raise ValueError(f"bad token {tok!r}")
    frac = (m.group(3) or b"").ljust(6, b"0")
    v = int(m.group(2)) * 1_000_000 + int(frac)
    return -v if m.group(1) else v


def rederive(path: str, month: str) -> tuple[array, int, int]:
    it = records(path)
    hdr = next(it)
    if len(hdr) != N_COLS or FIELD not in hdr:
        fail(f"{month}: bad header")
    ci = hdr.index(FIELD)
    mi = hdr.index(b"MES_REFERENCIA")
    mb = month.encode()
    out = array("q")
    rows = blanks = 0
    for f in it:
        rows += 1
        if len(f) != N_COLS:
            fail(f"{month}: record {rows} has {len(f)} fields")
        if f[mi] != mb:
            fail(f"{month}: record {rows} MES_REFERENCIA {f[mi]!r}")
        t = f[ci]
        if t == b"":
            blanks += 1
            continue
        out.append(to_wh(t))
    if blanks > 0.01 * rows:
        fail(f"{month}: {blanks} blanks of {rows} rows (> 1%)")
    return out, rows, blanks


def selftest() -> None:
    assert to_wh(b"320.33756") == 320337560 and to_wh(b"-0.000001") == -1 and to_wh(b"7") == 7_000_000
    for bad in (b"1.0000001", b"1e3", b"+1", b"1.", b""):
        try:
            to_wh(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    assert split_quoted(b'a;"b\nc;d";"e""f";') == [b"a", b"b\nc;d", b'e"f', b""]


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in ("resources", "downloads", "samples-dir", "index", "manifest", "data-root"):
        ap.add_argument(f"--{k}", required=True)
    a = ap.parse_args()
    selftest()

    months = []
    with open(a.resources, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            if line.strip():
                f = line.rstrip("\n").split("\t")
                months.append((f[0], int(f[4])))
    if [m for m, _ in months] != EXPECTED_MONTHS:
        fail("resources.tsv month list")

    idx = {}
    with open(a.index, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            for k in INDEX_KEYS:
                if k not in r:
                    fail(f"index row missing {k}")
            if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                    r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 64, "little", 8):
                fail(f"index row fields {r}")
            if r["sample_size_bytes"] != 8 * r["value_count"]:
                fail(f"index size/count mismatch {r['sample_path']}")
            idx[r["sample_path"]] = r
    if len(idx) != len(EXPECTED_MONTHS):
        fail(f"index has {len(idx)} rows, expected {len(EXPECTED_MONTHS)}")
    on_disk = sorted(os.listdir(os.path.join(a.samples_dir, SERIES_ID)))
    if on_disk != sorted(os.path.basename(p) for p in idx):
        fail("sample directory contents differ from the index")

    tot_b = tot_v = 0
    for m, size in months:
        gz = os.path.join(a.downloads, f"geracao_horaria_usina_{m}.csv.gz")
        if os.path.getsize(gz) != size:
            fail(f"{m}: download size != pin")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/geracao_horaria_usina_{m}.bin"
        if rel not in idx:
            fail(f"{m}: missing from index")
        r = idx[rel]
        vals, rows, blanks = rederive(gz, m)
        blob = vals.tobytes() if sys.byteorder == "little" else struct.pack(f"<{len(vals)}q", *vals)
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            got = fh.read()
        if hashlib.sha256(got).digest() != hashlib.sha256(blob).digest():
            fail(f"{m}: sample bytes differ from independent re-derivation")
        n = len(vals)
        if r["value_count"] != n or r["sample_size_bytes"] != len(got):
            fail(f"{m}: index counts")
        if r.get("min") != min(vals) or r.get("max") != max(vals):
            fail(f"{m}: index min/max")
        # degeneracy
        counts: dict = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top_v, top_c = max(counts.items(), key=lambda kv: kv[1])
        distinct = len(counts)
        big = sum(1 for v in vals if v >= 1 << 31 or v <= -(1 << 31))
        if n < 1_000_000:
            fail(f"{m}: only {n} values")
        if distinct < 0.05 * n or distinct < 50_000:
            fail(f"{m}: degenerate, {distinct} distinct of {n}")
        if top_c > 0.8 * n:
            fail(f"{m}: value {top_v} fills {top_c / n:.1%}")
        if big < 1:
            fail(f"{m}: no |value| >= 2^31 (int64 unjustified)")
        print(f"ok month={m} rows={rows} values={n} blanks={blanks} distinct={distinct} "
              f"top={top_v}:{top_c / n:.1%} abs>=2^31={big} min={min(vals)} max={max(vals)}")
        tot_b += len(got)
        tot_v += n

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = prim[0]
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != tot_b:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(idx)}/{tot_b}")
    print(f"verify ok samples={len(idx)} values={tot_v} bytes={tot_b}")


if __name__ == "__main__":
    main()
