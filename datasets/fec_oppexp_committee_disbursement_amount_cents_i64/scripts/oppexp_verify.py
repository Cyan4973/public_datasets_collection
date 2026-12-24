#!/usr/bin/env python3
"""Independent verifier for fec_oppexp_committee_disbursement_amount_cents_i64.

Does not import scripts/oppexp.py. It re-derives every sample with its own
ZIP central-directory parse, raw-deflate inflation with CRC-32 and length
checks, its own pipe-counting row splitter and a non-Decimal cents parser,
then compares bytes, index fields, missing / malformed counts, degeneracy and
manifest totals. Same missing-value policy as build: malformed lines (field
count != 26 or non-empty trailing field) dropped and counted (fatal above
0.01%), empty TRANSACTION_AMT dropped and counted (fatal above 1%), blank
lines skipped, any other non-cent token fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "fec_oppexp_committee_disbursement_amount_cents_i64"
SERIES_ID = "oppexp_transaction_amount_cents_i64"
PIPES = 25
CYCLES = list(range(2004, 2025, 2))
CHUNK = 1 << 22
DIGITS = frozenset(b"0123456789")


def die(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def load_resources(path: str) -> dict:
    out = {}
    lines = open(path, encoding="utf-8").read().splitlines()
    cols = lines[0].split("\t")
    for ln in lines[1:]:
        if ln.strip():
            r = dict(zip(cols, ln.split("\t")))
            out[int(r["cycle"])] = r
    if sorted(out) != CYCLES:
        die(f"resources.tsv cycles {sorted(out)} != {CYCLES}")
    return out


def central_directory(path: str) -> tuple[int, int, int, int, str]:
    """Return (local_header_offset, csize, usize, crc, name) of the single member."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - 65558))
        tail = fh.read()
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            die(f"{path}: no end-of-central-directory record")
        _, _, _, n_total, cd_size, cd_off, _ = struct.unpack("<HHHHIIH", tail[i + 4:i + 22])
        if n_total != 1:
            die(f"{path}: {n_total} central directory entries, expected 1")
        fh.seek(cd_off)
        cd = fh.read(cd_size)
    if cd[:4] != b"PK\x01\x02":
        die(f"{path}: bad central directory signature")
    method, = struct.unpack("<H", cd[10:12])
    crc, csize, usize, fnl = struct.unpack("<IIIH", cd[16:30])
    lho, = struct.unpack("<I", cd[42:46])
    name = cd[46:46 + fnl].decode("latin-1")
    if method != 8:
        die(f"{path}: method {method} != 8")
    return lho, csize, usize, crc, name


def iter_member_lines(path: str):
    lho, csize, usize, crc_want, name = central_directory(path)
    if name != "oppexp.txt":
        die(f"{path}: member {name!r} != oppexp.txt")
    with open(path, "rb") as fh:
        fh.seek(lho)
        lh = fh.read(30)
        if lh[:4] != b"PK\x03\x04":
            die(f"{path}: bad local header")
        fnl, exl = struct.unpack("<HH", lh[26:30])
        fh.seek(lho + 30 + fnl + exl)
        dec = zlib.decompressobj(-15)
        left = csize
        crc = 0
        total = 0
        pending = b""
        while left > 0:
            buf = fh.read(min(CHUNK, left))
            if not buf:
                die(f"{path}: truncated deflate stream")
            left -= len(buf)
            out = dec.decompress(buf)
            if left == 0:
                out += dec.flush()
            crc = zlib.crc32(out, crc)
            total += len(out)
            pending += out
            cut = pending.rfind(b"\n")
            if cut >= 0:
                block, pending = pending[:cut], pending[cut + 1:]
                for ln in block.split(b"\n"):
                    yield ln
        if not dec.eof:
            die(f"{path}: deflate stream not terminated")
    if pending:
        yield pending
    if crc != crc_want or total != usize:
        die(f"{path}: inflated crc/size {crc:08x}/{total} != central directory {crc_want:08x}/{usize}")


def cents(tok: bytes, where: str) -> int:
    neg = False
    if tok[:1] in (b"-", b"+"):
        neg = tok[:1] == b"-"
        tok = tok[1:]
    ip, dot, fp = tok.partition(b".")
    if (not ip and not fp) or not set(ip) <= DIGITS or not set(fp) <= DIGITS or (not dot and fp):
        die(f"{where}: non-numeric TRANSACTION_AMT {tok!r}")
    if fp[2:].strip(b"0"):
        die(f"{where}: TRANSACTION_AMT {tok!r} has sub-cent digits")
    v = int(ip or b"0") * 100 + int((fp + b"00")[:2])
    return -v if neg else v


def derive(path: str, cycle: int) -> tuple[bytearray, dict]:
    out = bytearray()
    st = {"lines": 0, "blank": 0, "malformed": 0, "empty": 0, "memo_x": 0}
    pack = struct.Struct("<q").pack
    for ln in iter_member_lines(path):
        st["lines"] += 1
        if ln[-1:] == b"\r":
            ln = ln[:-1]
        if not ln.strip():
            st["blank"] += 1
            continue
        if ln.count(b"|") != PIPES or not ln.endswith(b"|"):
            st["malformed"] += 1
            continue
        pos = -1
        for _ in range(13):
            pos = ln.index(b"|", pos + 1)
        end = ln.index(b"|", pos + 1)
        tok = ln[pos + 1:end].strip(b" \t")
        p = end
        for _ in range(4):           # skip fields 14..17; MEMO_CD (18) follows
            p = ln.index(b"|", p + 1)
        memo = ln[p + 1:ln.index(b"|", p + 1)]
        if memo == b"X":
            st["memo_x"] += 1
        if not tok:
            st["empty"] += 1
            continue
        out += pack(cents(tok, f"cycle {cycle} line {st['lines']}"))
    data = st["lines"] - st["blank"]
    if data < 100_000:
        die(f"cycle {cycle}: only {data} data lines")
    if st["malformed"] > 1e-4 * data:
        die(f"cycle {cycle}: {st['malformed']} malformed lines above 0.01%")
    if st["empty"] > 0.01 * data:
        die(f"cycle {cycle}: {st['empty']} empty amounts above 1%")
    return out, st


def main() -> int:
    ap = argparse.ArgumentParser()
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    res = load_resources(args.resources)
    rows = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    if [r.get("cycle") for r in rows] != CYCLES:
        die(f"index cycles {[r.get('cycle') for r in rows]} != {CYCLES}")
    sdir = os.path.join(args.samples_dir, SERIES_ID)
    listed = sorted(os.listdir(sdir))
    if listed != sorted(f"oppexp_{c}.bin" for c in CYCLES):
        die(f"unexpected sample files {listed}")
    total_vals = total_bytes = big = 0
    for row in rows:
        c = row["cycle"]
        r = res[c]
        zpath = os.path.join(args.downloads, r["url"].rsplit("/", 1)[1])
        prov = json.load(open(os.path.join(args.downloads, "provenance", f"{c}.json"), encoding="utf-8"))
        h = hashlib.sha256()
        with open(zpath, "rb") as fh:
            for buf in iter(lambda: fh.read(CHUNK), b""):
                h.update(buf)
        if h.hexdigest() != prov["sha256"] or h.hexdigest() != row["source_sha256"]:
            die(f"cycle {c}: zip sha256 differs from provenance/index")
        if r["drift"] == "pinned" and (prov["etag"] != r["etag"] or int(r["size_bytes"]) != os.path.getsize(zpath)):
            die(f"cycle {c}: pinned etag/size mismatch")
        if row["source_etag"] != prov["etag"]:
            die(f"cycle {c}: index source_etag != provenance")
        data, st = derive(zpath, c)
        spath = os.path.join(args.data_root, row["sample_path"])
        if os.path.dirname(os.path.abspath(spath)) != os.path.abspath(sdir):
            die(f"cycle {c}: sample_path outside series dir")
        with open(spath, "rb") as fh:
            stored = fh.read()
        if stored != bytes(data):
            die(f"cycle {c}: stored sample differs from independent re-derivation")
        n = len(data) // 8
        vals = struct.unpack(f"<{n}q", data)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 64,
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
            "value_count": n, "data_lines": st["lines"] - st["blank"], "malformed": st["malformed"],
            "empty_amount": st["empty"], "memo_x_rows": st["memo_x"],
            "sha256": hashlib.sha256(data).hexdigest(), "min": min(vals), "max": max(vals),
            "negatives": sum(1 for v in vals if v < 0),
            "abs_ge_2_31": sum(1 for v in vals if not -(2**31) <= v < 2**31),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                die(f"cycle {c}: index {k}={row.get(k)!r} != re-derived {v!r}")
        counts: dict[int, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values())
        if n < 1000 or len(counts) < 500 or top > 0.5 * n:
            die(f"cycle {c}: degenerate sample n={n} distinct={len(counts)} top={top}")
        if checks["negatives"] == 0:
            die(f"cycle {c}: no negative amounts (refunds/corrections expected)")
        total_vals += n
        total_bytes += len(data)
        big += checks["abs_ge_2_31"]
        print(f"cycle {c}: ok values={n} distinct={len(counts)} top_share={top / n:.4f} min={checks['min']} "
              f"max={checks['max']} neg={checks['negatives']} abs>=2^31={checks['abs_ge_2_31']} "
              f"empty={st['empty']} malformed={st['malformed']} etag={prov['etag']}", flush=True)
    if big == 0:
        die("no |value| >= 2^31 anywhere: int64 width would not be justified")
    doc = tomllib.loads(open(args.manifest, encoding="utf-8").read())
    ser = [s for s in doc["series"] if s.get("id") == SERIES_ID]
    if len(ser) != 1:
        die("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized "
            f"{len(rows)}/{total_bytes} (2022/2024 are regenerated weekly upstream; refresh the manifest after a re-download)")
    print(f"verify ok samples={len(rows)} values={total_vals} bytes={total_bytes} abs_ge_2_31={big}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
